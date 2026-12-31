"""Offline publisher capture tests, including failure receipts and byte-for-byte replay."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from newswire import bulletin_capture as capture, zol_promos


ZOL = "https://diy.zol.com.cn/10/1314.html"
POLICY = (b"User-agent: *\nAllow: /\nCrawl-delay: 9", "text/plain", "")
PAGE = (('<html><title>中关村在线</title><h1>国产芯片</h1>'
         '<span id="pubtime_baidu">2024-01-02 13:30:12</span>'
         '<div id="article-content"><div class="article-cont"><p>演示</p></div></div>'
         '</html>').encode("gbk"), "text/html", "")
NOW = datetime(2025, 1, 5, tzinfo=timezone.utc)
STOP = (NOW + timedelta(hours=2)).isoformat()


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "fresh"
        clock = patch.object(capture, "now", return_value=NOW)
        self.now = clock.start()
        self.addCleanup(clock.stop)
        no_network = patch("socket.socket", side_effect=AssertionError)
        no_network.start()
        self.addCleanup(no_network.stop)
        fake = patch.object(capture.http, "_get_checked")
        self.fetch = fake.start()
        self.addCleanup(fake.stop)
        wait = patch.object(capture.time, "sleep")
        self.wait = wait.start()
        self.addCleanup(wait.stop)

    def test_plan_is_offline_and_fixed(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            capture.main(["dram", "flash", "reports"])
        self.assertFalse(json.loads(buf.getvalue())["online"])
        self.assertEqual(json.loads(buf.getvalue())["max_requests"], 4)
        self.fetch.assert_not_called()
        for bad in ([], ["flash", ZOL], [ZOL, ZOL], [ZOL+"?"], [ZOL.replace("diy", "other")],
                    [ZOL.replace("https:", "http:")], [ZOL.replace("diy", "u@diy")],
                    [ZOL.replace(".html", f"{n}.html") for n in range(13)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                capture.plan(bad)

    def test_seal_can_be_read_by_zol_cli(self):
        self.fetch.side_effect = [POLICY, PAGE]
        answer = capture.capture(self.root, [ZOL], STOP)
        self.assertEqual(sha256((self.root/"integrity.json").read_bytes()).hexdigest(),
                         answer["sha256"])
        self.assertFalse(answer["verified_retail"])
        row, = zol_promos.replay(self.root)
        self.assertEqual(row["title"], "国产芯片")
        self.assertEqual(row["source"], ZOL)
        self.assertGreater(self.wait.call_args.args[0], 8)
        with self.assertRaises(FileExistsError):
            capture.capture(self.root, [ZOL], STOP)
        self.assertEqual(self.fetch.call_count, 2)

    def test_market_reuses_policy(self):
        page = (b"<!DOCTYPE html><title>TrendForce</title>", "text/html", "")
        self.fetch.side_effect = [POLICY, page, page]
        buf = io.StringIO()
        with redirect_stdout(buf):
            capture.main(["dram", "reports", "--live", str(self.root), "--cutoff", STOP])
        self.assertEqual(json.loads(buf.getvalue())["catalog"], "market")
        self.assertEqual(self.fetch.call_count, 3)

    def test_disallow_fails_closed(self):
        self.fetch.return_value = b"User-agent: *\nDisallow: /", "text/plain", ""
        with self.assertRaisesRegex(ValueError, "disallow"):
            capture.capture(self.root, [ZOL], STOP)
        self.fetch.assert_called_once()
        self.assertTrue((self.root/"requests.json").exists())
        self.assertFalse((self.root/"integrity.json").exists())

    def test_no_credentials_or_curl_config(self):
        def curl(args, **kwargs):
            self.assertEqual(args[1], "-q")
            self.assertNotIn("--location", args)
            self.assertNotIn("--insecure", args)
            self.assertNotIn("--netrc", args)
            self.assertEqual(args[-1], ZOL)
            Path(args[args.index("--output")+1]).write_bytes(PAGE[0])
            return subprocess.CompletedProcess(args, 0, b"200\n0\ntext/html; charset=gbk\n")

        with patch.object(capture.shutil, "which", return_value="curl"), \
                patch.object(capture.subprocess, "run", side_effect=curl):
            self.assertEqual(capture.system_get(ZOL), PAGE)

    def test_native_transport_rejects_redirect_tls_and_failed_exits(self):
        for result in (b"302\n0\ntext/html\n", b"200\n60\ntext/html\n", b"000\n0\n\n"):
            with self.subTest(result=result), patch.object(capture.shutil, "which", return_value="curl"), \
                    patch.object(capture.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, result)), \
                    self.assertRaises((ValueError, capture.wire.FetchError)):
                capture.system_get(ZOL)

    def test_stop_on_first_429_and_keep_the_code(self):
        self.fetch.side_effect = [POLICY, capture.wire.FetchError("stopped", 429, 33)]
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ex:
            capture.main(["dram", "flash", "--live", str(self.root), "--cutoff", STOP])
        self.assertEqual(ex.exception.code, 2)
        self.assertEqual(self.fetch.call_count, 2)
        record = json.loads((self.root/"requests.json").read_text())[-1]
        self.assertEqual((record["status"], record["http"], record["retry_after"]), ("failed", 429, 33))
        self.assertFalse((self.root/"integrity.json").exists())

    def test_wrong_type_content_or_auth_gate(self):
        for i, page in enumerate([(b"<html>TrendForce", "text/plain", ""),
                                  (b"<html>other", "text/html", ""),
                                  (b"<html><title>Access denied | TrendForce</title>", "text/html", ""),
                                  (b"\xff", "text/html", "")]):
            root = self.root/str(i)
            self.fetch.side_effect = [POLICY, page]
            with self.assertRaises(ValueError):
                capture.capture(root, ["dram"], STOP)
            self.assertFalse((root/"integrity.json").exists())
            self.assertFalse((root/"0.html").exists())

    def test_deadline_and_delay(self):
        for stop in ("2025-01-05", NOW.isoformat(), (NOW + timedelta(days=2)).isoformat()):
            with self.assertRaises(ValueError):
                capture.capture(self.root, [ZOL], stop)
            self.assertFalse(self.root.exists())
        self.fetch.return_value = POLICY
        with self.assertRaisesRegex(ValueError, "insufficient"):
            capture.capture(self.root, [ZOL], (NOW + timedelta(seconds=25)).isoformat())
        self.fetch.assert_called_once()
        self.wait.assert_not_called()
        self.assertFalse((self.root/"integrity.json").exists())

    def test_response_at_cutoff_is_late(self):
        self.fetch.side_effect = [POLICY, PAGE]
        self.now.side_effect = [NOW]*10 + [datetime.fromisoformat(STOP)]*10
        # A late seal or final page must never become an accepted batch.
        with self.assertRaises(ValueError):
            capture.capture(self.root, [ZOL], STOP)
        self.assertFalse((self.root/"integrity.json").exists())
