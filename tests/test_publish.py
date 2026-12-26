import json
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from newswire import publish


def entry(**updates):
    return {
        "id": "demo-1", "title": "发布 & 说明", "summary": "Text <b>only</b>",
        "published": "2026-01-01T09:30:00+08:00", "desk": "ai",
        "url": "https://example.com/news?id=1", "approved": True, **updates,
    }


class PublicArchive(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / "events.ndjson"

    def test_only_explicit_approval_and_public_fields(self):
        rejected = [entry(approved=v, title="DRAFT") for v in (1, False, None, "true")]
        result = publish.export([{}, *rejected, entry(private="SECRET")], self.root)
        self.assertEqual(result, {"added": 1, "total": 1, "skipped": 5})
        for path in self.root.iterdir():
            self.assertNotIn("DRAFT", path.read_text())
            self.assertNotIn("SECRET", path.read_text())
        rss = ET.parse(self.root / "rss.xml").find("channel/item")
        self.assertEqual(rss.findtext("title"), entry()["title"])
        self.assertEqual(rss.findtext("description"), "Text &lt;b&gt;only&lt;/b&gt;")
        self.assertEqual(rss.findtext("pubDate"), "Thu, 01 Jan 2026 01:30:00 GMT")
        self.assertEqual(rss.find("guid").get("isPermaLink"), "false")
        feed = json.loads((self.root / "feed.json").read_bytes())
        self.assertEqual(feed["version"], "https://jsonfeed.org/version/1.1")
        self.assertEqual(feed["items"][0]["content_text"], entry()["summary"])
        self.assertEqual(feed["items"][0]["date_published"], "2026-01-01T01:30:00+00:00")

    def test_idempotence_order_and_repair(self):
        second = entry(id="2", published="2025-01-01T08:00Z", desk="hardware")
        publish.export([entry(), entry()], self.root)
        result = publish.export([second, entry()], self.root)
        self.assertEqual(result, {"added": 1, "total": 2, "skipped": 1})
        self.assertEqual([json.loads(i)["id"] for i in self.log.read_bytes().splitlines()],
                         ["demo-1", "2"])
        files = {p: p.stat().st_ino for p in self.root.iterdir()}
        publish.export([second, entry(published="2026-01-01T01:30Z")], self.root)
        self.assertEqual(files, {p: p.stat().st_ino for p in self.root.iterdir()})
        feed = self.root / "feed.json"
        feed.write_text("incomplete")
        publish.export([], self.root)
        self.assertEqual([i["id"] for i in json.loads(feed.read_bytes())["items"]], ["demo-1", "2"])

    def test_reject_invalid_batch_without_writing_or_echoing_input(self):
        publish.export([entry()], self.root)
        files = {p: p.read_bytes() for p in self.root.iterdir()}
        urls = [
            "http://example.org/", "https://127.0.0.1/a", "https://localhost/",
            "https://bad..example.org/", "https://example.org:secret/",
            "https://x:PRIVATE@example.org", "https://example.org/?token=PRIVATE",
            "https://example.org/a#PRIVATE", "https://example.org/%0d%0aPRIVATE",
            "https://example.org/token/PRIVATE", "https://example.org/%250A", "https://example.org/\\PRIVATE", "https://[bad",
        ]
        for updates in [
            *({"url": url} for url in urls), {"id": "a\nid: b"}, {"title": "a\rb"},
            {"summary": "Authorization: PRIVATE"}, {"desk": "internal"},
            {"published": "2026-01-01T00:00:00"}, {"published": "2026-02-30T00:00:00Z"},
            {"published": "2026-01-01T00:00:00+03:99"}, {"title": "reused id"},
        ]:
            with self.subTest(updates=updates), self.assertRaises(ValueError) as err:
                publish.export([entry(id="extra"), entry(**updates)], self.root)
            self.assertNotIn("PRIVATE", str(err.exception))
            self.assertEqual(files, {p: p.read_bytes() for p in self.root.iterdir()})

    def test_unsafe_snapshot_path_does_not_commit(self):
        publish.export([entry()], self.root)
        before = self.log.read_bytes()
        feed = self.root / "feed.json"
        feed.rename(self.root / "saved")
        feed.symlink_to(self.root / "saved")
        with self.assertRaises(ValueError):
            publish.export([entry(id="next")], self.root)
        self.assertEqual(self.log.read_bytes(), before)
        self.assertTrue(feed.is_symlink())

    def test_capacity_and_corrupt_archive(self):
        with patch.object(publish, "_MAX_ITEMS", 1), self.assertRaises(ValueError):
            publish.export([entry(), entry(id="b")], self.root)
        self.assertFalse(self.log.exists())
        self.log.write_text('{"approved":false}\n')
        with self.assertRaises(ValueError):
            publish.export([], self.root)
        self.assertEqual(self.log.read_text(), '{"approved":false}\n')


class SubscriptionHTTP(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        publish.export([entry(private="HIDDEN")], self.root)
        self.enterContext(patch.multiple(publish, _POLL=0.01, _HEARTBEAT=0.05))
        self.server = self.enterContext(publish._Server(self.root, "127.0.0.1", 0))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def get(self, path, cursor=None):
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(conn.close)
        headers = {} if cursor is None else {"Last-Event-ID": cursor}
        conn.request("GET", path, headers=headers)
        return self.enterContext(conn.getresponse())

    def event(self, response):
        for _ in range(100):
            line = response.readline()
            if line.startswith(b"id: "):
                raw = response.readline()
                self.assertTrue(raw.startswith(b"data: "))
                item = json.loads(raw[6:])
                self.assertEqual(line.decode().strip(), "id: " + item["id"])
                self.assertEqual(response.readline(), b"\n")
                self.assertNotIn("private", item)
                self.assertNotIn("approved", item)
                return item["id"]
        self.fail("no event received")

    def test_stream_heartbeat_incremental_replay(self):
        stream = self.get("/events")
        self.assertEqual(stream.getheader("Content-Type"), "text/event-stream")
        self.assertEqual(stream.readline(), b"retry: 3000\n")
        self.assertEqual(self.event(stream), "demo-1")
        self.assertEqual(stream.readline(), b": heartbeat\n")
        publish.export([entry(), entry(id="2"), entry(id="3", approved=False)], self.root)
        self.assertEqual(self.event(stream), "2")
        stream.close()
        self.assertEqual(self.event(self.get("/events", "demo-1")), "2")
        self.assertEqual(self.event(self.get("/events", "unknown")), "demo-1")
        self.assertEqual(self.get("/events", "invalid cursor").status, 400)

    def test_bounded_streams_and_rotation(self):
        self.server.streams = threading.BoundedSemaphore(1)
        with patch.object(publish, "_LIFETIME", 0.3):
            stream = self.get("/events")
            self.assertEqual(self.get("/events").status, 503)
            self.assertEqual(self.get("/healthz").status, 200)
            self.assertIn(b"id: demo-1", stream.read())
        self.assertEqual(self.get("/events").status, 200)

    def test_http_routes_and_corruption(self):
        for path in ("/events.ndjson", "/../feed.json", "/feed.json?token=test", "/"):
            self.assertEqual(self.get(path).status, 404)
        for name in ("feed.json", "rss.xml"):
            path = self.root / name
            original = path.read_bytes()
            path.write_text("HIDDEN")
            self.assertEqual(self.get("/" + name).read(), original)
        (self.root / "events.ndjson").write_text('{"approved":false,"title":"HIDDEN"}\n')
        for path in ("/events", "/healthz", "/rss.xml", "/feed.json"):
            response = self.get(path)
            self.assertEqual(response.status, 503)
            self.assertNotIn(b"HIDDEN", response.read())

    def test_reject_non_loopback(self):
        with self.assertRaises(ValueError):
            publish.serve(self.root, "0.0.0.0", 0)
