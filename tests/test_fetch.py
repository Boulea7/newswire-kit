import gzip
import io
import socket
import threading
import unittest
from unittest.mock import patch

from newswire.fetch import FetchError, fetch

URL = "https://news.example.org/feed"
TRUST = frozenset({"news.example.org"})
PUBLIC = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))


def response(body=b"", code=200, headers=""):
    return io.BytesIO(f"HTTP/1.1 {code} Test\r\n{headers}\r\n".encode() + body)


class FetchTests(unittest.TestCase):
    def setUp(self):
        def fake(name):
            return self.enterContext(patch("newswire.fetch." + name))
        self.system = self.enterContext(patch("newswire.fetch.urllib.request.getproxies_macosx_sysconf",
                                              create=True, return_value={}))
        self.proxies = fake("urllib.request.getproxies")
        self.proxies.return_value = {}
        self.resolve = fake("socket.getaddrinfo")
        self.resolve.return_value = [PUBLIC]
        self.raw = fake("socket.socket").return_value.__enter__.return_value
        self.tls = fake("ssl.create_default_context").return_value.wrap_socket
        self.secure = self.tls.return_value
        self.secure.makefile.return_value = response(b"sample")

    def test_direct(self):
        self.resolve.return_value = [(*PUBLIC[:-1], ("93.184.216.34", 9443))]
        body, meta = fetch("https://news.example.org:9443/feed?page=2", etag='"abc"', modified="sample")
        self.assertEqual(body, b"sample")
        self.assertEqual(meta["status"], 200)
        self.resolve.assert_called_once_with("news.example.org.", 9443, type=socket.SOCK_STREAM)
        self.raw.connect.assert_called_once_with(("93.184.216.34", 9443))
        self.assertEqual(self.tls.call_args.kwargs["server_hostname"], "news.example.org")
        self.secure.do_handshake.assert_called_once()
        sent = self.secure.sendall.call_args.args[0]
        for field in (b"GET /feed?page=2 ", b'If-None-Match: "abc"', b"If-Modified-Since: sample"):
            self.assertIn(field, sent)
        self.assertNotIn(b"Authorization", sent)

    def test_invalid_urls(self):
        for url in ("http://news.example.org", "https://localhost", "https://foo.local",
                    "https://x@news.example.org", "https://news.example.org:444",
                    "https://127.0.0.1", "https://[::1]", "https://0x7f000001",
                    "file:///tmp/example", URL + "?token=private", URL + "\n", URL + "#secret"):
            with self.subTest(url=url), self.assertRaises(FetchError):
                fetch(url)
        self.resolve.assert_not_called()
        self.raw.connect.assert_not_called()

    def test_dns(self):
        for ip in ("127.0.0.1", "10.0.0.1", "100.64.0.1", "169.254.169.254", "224.0.0.1",
                   "198.18.0.1", "::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "ff02::1", "fc00::1"):
            self.resolve.return_value = [PUBLIC, (*PUBLIC[:-1], (ip, 443, 0, 0))]
            with self.subTest(ip=ip), self.assertRaises(FetchError):
                fetch(URL)
        self.raw.connect.assert_not_called()

    def test_proxy(self):
        self.proxies.return_value = {"https": "http://127.0.0.1:8080"}
        self.raw.makefile.return_value = response()
        with self.assertRaises(FetchError):
            fetch(URL)
        with self.assertRaises(FetchError):
            fetch("https://else.example.org", trusted_hosts=TRUST)
        self.assertEqual(fetch(URL, trusted_hosts=TRUST)[0], b"sample")
        self.resolve.assert_not_called()
        self.raw.connect.assert_called_once_with(("127.0.0.1", 8080))
        self.assertIn(b"CONNECT news.example.org:443 ", self.raw.sendall.call_args.args[0])
        self.assertEqual(self.tls.call_args.kwargs["server_hostname"], "news.example.org")

    def test_proxy_fallback(self):
        self.proxies.return_value = {"no": "localhost"}
        self.system.return_value = {"https": "http://[::1]:8080"}
        self.raw.makefile.return_value = response(code=403)
        with self.assertRaises(FetchError):
            fetch(URL, trusted_hosts=TRUST)
        self.resolve.assert_not_called()
        self.raw.connect.assert_called_once_with(("::1", 8080))
        self.tls.assert_not_called()

    def test_proxy_rejected(self):
        for endpoint in ("http://proxy.example.org:8080", "http://user:private@127.0.0.1:8080",
                         "socks5://127.0.0.1:8080"):
            self.proxies.return_value = {"https": endpoint}
            with self.assertRaises(FetchError) as caught:
                fetch(URL, trusted_hosts=TRUST)
            self.assertNotIn("private", str(caught.exception))
        self.raw.connect.assert_not_called()

    def test_redirects(self):
        for location in ("//else.example.org/path", "http://news.example.org",
                         "https://news.example.org:9443/", "https://127.0.0.1", "/?key=private"):
            self.secure.makefile.return_value = response(code=302, headers=f"Location: {location}\r\n")
            with self.assertRaises(FetchError) as caught:
                fetch(URL)
            self.assertEqual(caught.exception.status, 302)
        self.secure.makefile.side_effect = [response(code=301, headers="Location: /new\r\n"), response(b"ok")]
        self.assertEqual(fetch(URL)[0], b"ok")
        self.secure.makefile.side_effect = [response(code=307, headers="Location: /new\r\n") for _ in range(4)]
        with self.assertRaises(FetchError) as caught:
            fetch(URL)
        self.assertEqual(caught.exception.status, 307)

    def test_status(self):
        self.secure.makefile.return_value = response(code=304, headers='ETag: "new"\r\n')
        self.assertEqual(fetch(URL, modified="sample"), (b"", dict(status=304, modified="sample",
                                                                  etag='"new"', cursor=None)))
        for status in (403, 429, 503):
            self.secure.makefile.return_value = response(b"private", status, "Retry-After: 42\r\n")
            with self.assertRaises(FetchError) as caught:
                fetch(URL)
            self.assertEqual(caught.exception.status, status)
            self.assertEqual(caught.exception.retry_after, 42)
            self.assertNotIn("private", str(caught.exception))

    def test_limits(self):
        zipped = gzip.compress(b"x" * 128)
        gzip_header = "Content-Encoding: gzip\r\n"
        self.secure.makefile.return_value = response(zipped, headers=gzip_header)
        self.assertEqual(fetch(URL, max_bytes=128)[0], b"x" * 128)
        for body, headers in [(zipped, gzip_header), (zipped[:-1], gzip_header),
                              (b"x", "Content-Length: 3\r\n"), (b"x" * 101, ""),
                              (b"x", "Content-Encoding: br\r\n")]:
            self.secure.makefile.return_value = response(body, headers=headers)
            with self.assertRaises(FetchError):
                fetch(URL, max_bytes=100)

    def test_events(self):
        complete = b": hello\r\n\r\nid: 1\r\ndata: {}\r\n\r\n"
        for prefix, expected in ((complete, "1"), (b"", "0")):
            self.secure.makefile.return_value = response(prefix + b"id: 2\ndata: incomplete\n",
                                                        headers="Content-Type: text/event-stream\r\n")
            body, meta = fetch(URL, stream=True, cursor="0")
            self.assertEqual(body, prefix)
            self.assertEqual(meta["cursor"], expected)
            self.assertIn(b"Last-Event-ID: 0", self.secure.sendall.call_args.args[0])

    def test_timeout(self):
        done = threading.Event()
        self.resolve.side_effect = lambda *a, **kw: done.wait(3) and [PUBLIC]
        try:
            with self.assertRaisesRegex(FetchError, "timeout"):
                fetch(URL, timeout=0.05)
        finally:
            done.set()
        self.raw.connect.assert_not_called()

    def test_error_redaction(self):
        self.resolve.side_effect = OSError("private")
        for options in ({}, {"etag": "private\r\nX: invalid"}, {"stream": True, "cursor": "private\n"}):
            with self.assertRaises(FetchError) as caught:
                fetch(URL, **options)
            self.assertNotIn("private", str(caught.exception))
