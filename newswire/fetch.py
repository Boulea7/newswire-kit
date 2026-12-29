"""Small, bounded transport for anonymous public feeds."""
from __future__ import annotations

import http.client
import ipaddress
import math
import re
import socket
import ssl
import threading
import time
import urllib.request
import zlib
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

_slots = threading.BoundedSemaphore(8)
_label = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_query = re.compile(r"(?:page|per_page|limit|id|p|offset|format|feed|lang|type|posts_per_page|max-results)=[A-Za-z0-9._-]{1,48}|company_id=[0-9]{1,10}")
_id = re.compile(r"[A-Za-z0-9._:-]{1,256}")
_excluded = tuple(map(ipaddress.ip_network, (
    "192.0.0.0/24", "192.88.99.0/24", "2001::/23", "2002::/16", "3fff::/20",
)))
_v6_public = ipaddress.ip_network("2000::/3")


class FetchError(Exception):
    def __init__(self, message: str, status: int | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _target(url):
    if not isinstance(url, str) or not re.fullmatch(r"[!-~]{1,4096}", url) or "\\" in url or "#" in url:
        raise FetchError("invalid feed URL")
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = parts.port if parts.port is not None else 443
    labels = host.split(".")
    # Two public computer-hardware categories on the publisher's advertised RSS endpoint.
    category_feed = (host == "rss.mydrivers.com" and port == 443 and parts.path == "/Rss.aspx"
                     and parts.query in ("cid=2", "cid=10"))
    if (parts.scheme != "https" or port not in (443, 9443)
            or parts.netloc.lower() not in (host, f"{host}:{port}")
            or len(host) > 253 or len(labels) < 2 or not labels[-1].isalpha()
            or labels[-1] in {"localhost", "local", "internal", "lan", "home", "onion", "arpa", "corp", "test", "invalid", "localdomain"}
            or not all(_label.fullmatch(label) for label in labels)
            or not re.fullmatch(r"[/A-Za-z0-9._~-]*", parts.path)
            or (parts.query and not category_feed
                and not all(_query.fullmatch(q) for q in parts.query.split("&")))):
        raise FetchError("unsupported public feed URL")
    return host, port, (parts.path or "/") + ("?" + parts.query if parts.query else "")


def _address(host, port):
    # Absolute DNS name avoids resolver search suffixes. Reject mixed results.
    results = socket.getaddrinfo(host + ".", port, type=socket.SOCK_STREAM)
    if not results:
        raise FetchError("no feed address")
    for family, _, _, _, address in results:
        ip = ipaddress.ip_address(address[0])
        if (family not in (socket.AF_INET, socket.AF_INET6)
                or not ip.is_global or ip.is_multicast or ip.is_reserved
                or (ip.version == 6 and (ip not in _v6_public or address[3]))
                or any(ip in net for net in _excluded)):
            raise FetchError("non-public feed address")
    return results[0][0], results[0][4]


class _Budget:
    sock = None

    def __init__(self, timeout):
        self.end = time.monotonic() + timeout

    def remaining(self):
        left = self.end - time.monotonic()
        if left <= 0:
            raise FetchError("fetch timeout")
        return left


def _configured_proxies():
    proxies = urllib.request.getproxies()
    # On macOS even a lone NO_PROXY environment value can shadow System Settings.
    system = getattr(urllib.request, "getproxies_macosx_sysconf", None)
    if system and not ({"https", "all"} & proxies.keys()):
        proxies = {**system(), **proxies}
    return proxies


def _proxy(host, trusted_hosts):
    proxies = _configured_proxies()
    if not isinstance(trusted_hosts, frozenset) or (trusted_hosts and host not in trusted_hosts):
        raise FetchError("unapproved feed host")
    if "https" not in proxies and "all" not in proxies:
        if "socks" in proxies:
            raise FetchError("unsupported proxy")
        return None
    if not trusted_hosts:
        raise FetchError("proxy requires explicit feed host approval")
    endpoint = proxies.get("https", proxies.get("all", ""))
    if not re.fullmatch(r"http://(127\.0\.0\.1|\[::1\]):[1-9][0-9]{0,4}/?", endpoint):
        raise FetchError("unsupported proxy")
    parts = urlsplit(endpoint)
    family = socket.AF_INET if parts.hostname == "127.0.0.1" else socket.AF_INET6
    return family, (parts.hostname, parts.port)


class _Connection(http.client.HTTPSConnection):
    def connect(self):
        family, address = self.proxy or _address(self.host, self.port)
        self.budget.remaining()
        with socket.socket(family, socket.SOCK_STREAM) as raw:
            self.budget.sock = raw
            raw.settimeout(self.budget.remaining())
            raw.connect(address)
            if self.proxy:
                self.sock = raw
                self._tunnel()
            self.sock = self.budget.sock = self._context.wrap_socket(
                raw, server_hostname=self.host, do_handshake_on_connect=False)
            self.sock.settimeout(self.budget.remaining())
            self.sock.do_handshake()


def _retry(value):
    if not value or len(value) > 100:
        return None
    if re.fullmatch("[0-9]{1,10}", value):
        return int(value)
    try:
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo:
            return max(0, math.ceil(stamp.timestamp() - time.time()))
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def _header(value):
    if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[ -~]{1,512}", value)):
        raise FetchError("invalid feed validator")
    return value


def _events(response, limit, cursor, budget):
    if response.getheader("Content-Type", "").split(";")[0].strip().lower() != "text/event-stream":
        raise FetchError("expected event stream")
    data = bytearray()
    line = block = 0
    pending = cursor
    has_data = False
    while len(data) < limit:
        budget.remaining()
        part = response.read1(min(16384, limit - len(data)))
        if not part:
            return b"", cursor
        search = len(data)
        data.extend(part)
        start = line
        while (end := data.find(b"\n", search)) >= 0:
            field = bytes(data[start:end]).removesuffix(b"\r")
            if start == 0:
                field = field.removeprefix(b"\xef\xbb\xbf")
            if b"\r" in field:
                raise FetchError("unsupported event line ending")
            start = search = end + 1
            if not field:
                if has_data:
                    block = start
                    cursor = pending
                has_data = False
            elif field == b"data" or field.startswith(b"data:"):
                has_data = True
            elif field == b"id" or field.startswith(b"id:"):
                pending = field[3:].removeprefix(b" ").decode("ascii") or None
                if pending and not _id.fullmatch(pending):
                    raise FetchError("unsupported event ID")
        line = start
        if block:
            return bytes(data[:block]), cursor
    raise FetchError("event exceeds limit")


def _body(response, limit, stream, cursor, budget):
    encoding = response.getheader("Content-Encoding", "identity").lower()
    if encoding != "identity" and (stream or encoding != "gzip"):
        raise FetchError("unsupported feed encoding")
    transfer = response.getheader("Transfer-Encoding", "").lower()
    size = response.getheader("Content-Length")
    if transfer and (transfer != "chunked" or size is not None):
        raise FetchError("unsupported transfer encoding")
    if stream:
        return _events(response, limit, cursor, budget)
    if size is not None and (not re.fullmatch("[0-9]{1,12}", size) or int(size) > limit):
        raise FetchError("invalid feed size")
    body = bytearray()
    while len(body) <= limit:
        budget.remaining()
        chunk = response.read1(min(65536, limit + 1 - len(body)))
        if not chunk:
            break
        body.extend(chunk)
    if len(body) > limit or (size is not None and len(body) != int(size)):
        raise FetchError("oversized or truncated feed")
    if encoding == "gzip":
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        decoded = decoder.decompress(body, limit + 1)
        if not decoder.eof or decoder.unused_data or len(decoded) > limit:
            raise FetchError("invalid or oversized gzip")
        return decoded, cursor
    return bytes(body), cursor


def _request(url, etag, modified, cursor, stream, limit, budget, trusted_hosts):
    host, port, path = _target(url)
    proxy = _proxy(host, trusted_hosts)
    headers = {"User-Agent": "newswire-kit/1.0", "Connection": "close",
               "Accept-Encoding": "identity" if stream else "gzip"}
    if stream:
        headers["Accept"] = "text/event-stream"
        if cursor is not None:
            if not _id.fullmatch(cursor):
                raise FetchError("invalid event ID")
            headers["Last-Event-ID"] = cursor
    else:
        if etag is not None:
            headers["If-None-Match"] = _header(etag)
        if modified is not None:
            headers["If-Modified-Since"] = _header(modified)
    context = ssl.create_default_context()
    for hop in range(4):
        conn = _Connection(host, port, timeout=budget.remaining(), context=context)
        conn.budget = budget
        conn.proxy = proxy
        if proxy:
            conn.set_tunnel(host, port, headers={"Host": f"{host}:{port}"})
        try:
            conn.request("GET", path, headers=headers)
            with conn.getresponse() as response:
                status = response.status
                if status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location or hop == 3 or not re.fullmatch(r"[!-~]{1,4096}", location):
                        raise FetchError("invalid or excessive redirects", status)
                    try:
                        url = urljoin(url, location)
                        new_host, new_port, path = _target(url)
                    except (ValueError, FetchError):
                        raise FetchError("invalid redirect", status) from None
                    if (host, port) != (new_host, new_port):
                        raise FetchError("cross-origin redirect", status)
                    continue
                if status not in (200, 304):
                    raise FetchError(f"HTTP {status}", status, _retry(response.getheader("Retry-After")))
                meta = {"status": status, "etag": _header(response.getheader("ETag")),
                        "modified": _header(response.getheader("Last-Modified")), "cursor": cursor}
                if status == 304:
                    meta["etag"] = meta["etag"] or _header(etag)
                    meta["modified"] = meta["modified"] or _header(modified)
                    return b"", meta
                body, meta["cursor"] = _body(response, limit, stream, cursor, budget)
                return body, meta
        finally:
            conn.close()


def fetch(url: str, *, etag: str | None = None, modified: str | None = None,
          cursor: str | None = None, stream: bool = False, timeout: float = 12.0,
          max_bytes: int = 4_000_000, trusted_hosts: frozenset[str] = frozenset()) -> tuple[bytes, dict]:
    """Fetch a feed or one bounded batch of complete SSE records."""
    if (type(timeout) not in (int, float) or not 0 < timeout <= 300
            or type(max_bytes) is not int or not 0 < max_bytes <= 64_000_000):
        raise FetchError("invalid fetch limits")
    budget = _Budget(timeout)
    results = []

    def work():
        try:
            results.append(_request(url, etag, modified, cursor, stream, max_bytes, budget, trusted_hosts))
        except FetchError as exc:
            results.append(FetchError(str(exc), exc.status, exc.retry_after))
        except ssl.SSLCertVerificationError:
            results.append(FetchError("TLS certificate verification failed"))
        except Exception as exc:
            results.append(FetchError("transport failure: " + type(exc).__name__))
        finally:
            _slots.release()

    # Socket timeouts alone do not bound DNS, slow headers or trickled chunks.
    if not _slots.acquire(blocking=False):
        raise FetchError("too many pending fetches")
    worker = threading.Thread(target=work, daemon=True)
    try:
        worker.start()
    except RuntimeError:
        _slots.release()
        raise FetchError("fetch worker unavailable") from None
    worker.join(max(0, budget.end - time.monotonic()))
    if worker.is_alive():
        if budget.sock is not None:
            try:
                budget.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        raise FetchError("fetch timeout")
    if isinstance(results[0], FetchError):
        raise results[0]
    return results[0]
