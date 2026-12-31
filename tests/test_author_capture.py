import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from newswire import author_capture as live, fetch, quote_http, release_watch

STOP = "2027-01-01T08:00:00+08:00"
NOW = datetime(2026, 12, 31, 22, tzinfo=timezone.utc)
ROBOTS = b"User-agent: *\nAllow: /\n", "text/plain", ""
DATA = json.dumps([dict(id="lab/A", createdAt="2026-10-03T03:00:00Z",
                        lastModified="2026-12-31T21:52:11Z", sha="a"*40,
                        private=False, gated=False, disabled=False)]).encode(), "application/json", ""


class AuthorCapture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dst = Path(temp.name) / "now"
        patcher = patch.object(live, "now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = patch.object(live.time, "sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def test_plan_does_not_contact_hub_or_accept_urls(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer), patch.object(quote_http, "_get_checked") as get:
            live.main(["lab", "Open-Group"])
            get.assert_not_called()
        plan = json.loads(buffer.getvalue())
        self.assertEqual(plan["mode"], "plan")
        self.assertEqual(live.plan(["lab","Open-Group"]), plan["targets"])
        for owners in ([], ["lab","LAB"], ["a&limit=10"], ["org/repo"], ["x..y"], ["https://x.io/"],
                       [f"a{i}" for i in range(41)], [None]):
            with self.subTest(owners=owners), self.assertRaises(ValueError):
                live.plan(owners)
        with self.assertRaises(ValueError):
            quote_http._get_checked("https://example.com/", model_author="lab")
        with self.assertRaises(ValueError):
            quote_http._get_checked(live.ENDPOINT, result_query="id=1", model_author="lab")

    def test_capture_offline_replay_and_tamper(self):
        with patch.object(quote_http, "_get_checked", side_effect=[ROBOTS,DATA]) as get:
            result = live.capture(self.dst, ["lab"], STOP)
            self.assertTrue(result["complete"])
            self.assertEqual(get.call_count, 2)
            self.assertEqual(get.call_args.kwargs["model_author"], "lab")
            self.sleep.assert_called_once_with(5)
            with self.assertRaises(FileExistsError):
                live.capture(self.dst, ["lab"], STOP)
        self.assertEqual(result["observed"], 1)
        record = release_watch.inspect([self.dst], STOP, show="lab/A")
        self.assertTrue(record["discovery_only"])
        self.assertIn("no_baseline", record["detail"]["flags"])
        (self.dst/"0.html").write_bytes(b"[]")
        self.assertEqual(release_watch.inspect([self.dst], STOP)["observed"], 0)

    def test_policy_or_challenge_stops_immediately(self):
        block = (b"User-agent: *\nDisallow: /api/\n", "text/plain", "")
        for i, steps in enumerate([[block], [ROBOTS,(b"log in", "text/html", "")],
                                   [ROBOTS,(b"{}", "application/json", "")],
                                   [ROBOTS,fetch.FetchError("stop", 429, 60)]]):
            with self.subTest(steps=i), patch.object(quote_http, "_get_checked", side_effect=steps) as get:
                p = self.dst / str(i)
                result = live.capture(p, ["lab","team"], STOP)
                self.assertFalse(result["complete"])
                self.assertEqual(get.call_count, len(steps))
                self.assertFalse((p/"0.html").exists())
                self.assertEqual(result["failed_http"], 429 if i == 3 else None)

    def test_deadline_partial_and_no_redirect(self):
        with self.assertRaises(ValueError):
            live.capture(self.dst, ["lab"], NOW.isoformat())
        self.assertFalse(self.dst.exists())
        with patch.object(quote_http, "_get_checked", side_effect=[ROBOTS, DATA, TimeoutError]):
            result = live.capture(self.dst, ["lab","second"], STOP)
        self.assertFalse(result["complete"])
        self.assertEqual(result["validated"], 1)
        self.assertEqual(result["observed"], 1)
        self.assertTrue(release_watch.inspect([self.dst], STOP)["issues"])
        with patch.object(quote_http.fetch, "_Connection") as factory, patch.object(quote_http.fetch, "_proxy",return_value=None):
            response = factory.return_value.getresponse.return_value.__enter__.return_value
            response.status = 301
            response.getheader.return_value = None
            with self.assertRaises(fetch.FetchError):
                quote_http._get_checked(live.ENDPOINT,model_author="lab")
            conn = factory.return_value
            self.assertEqual(conn.request.call_count, 1)
            self.assertEqual(conn.request.call_args.args[1], live.plan(["lab"])[0].removeprefix(live.ROOT))
            self.assertEqual(set(conn.request.call_args.kwargs["headers"]), {"User-Agent", "Connection", "Accept-Encoding"})
            conn.close.assert_called_once()
