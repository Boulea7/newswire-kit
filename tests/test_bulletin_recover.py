"""A successful prefix is visible at recovery time only. Never re-fetch an error."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import bulletin_capture as cap, bulletin_recover as recovery, zol_promos

FIRST = "https://diy.zol.com.cn/2/201.html"
SECOND = "https://diy.zol.com.cn/2/202.html"
THIRD = "https://diy.zol.com.cn/2/203.html"
T = datetime(2026, 1, 2, tzinfo=timezone.utc)
POLICY = b"User-agent: *\nAllow: /", "text/plain", ""
PAGE = ("<html><title>中关村在线</title></html>".encode("gbk"), "text/html", "")


class Recover(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.raw = Path(root)/"raw"
        self.out = Path(root)/"recovered"
        self.clock = self.enterContext(patch.object(cap, "now", return_value=T))
        self.enterContext(patch.object(cap.time, "sleep"))
        self.enterContext(patch("socket.socket", side_effect=AssertionError))
        self.get = self.enterContext(patch.object(cap.http, "_get_checked",
                    side_effect=[POLICY, PAGE, (b"\xa5", "text/html", "")]))
        with self.assertRaises(UnicodeDecodeError):
            cap.capture(self.raw, [FIRST, SECOND, THIRD], (T + timedelta(hours=1)).isoformat())
        self.clock.return_value = T + timedelta(minutes=5)
        self.pins = self.pin()

    def pin(self):
        return [sha256((self.raw/f"{name}.json").read_bytes()).hexdigest() for name in ("intent", "requests")]

    def test_partial(self):
        result = recovery.recover(self.raw, self.out, *self.pins)
        self.assertEqual((result["partial"], result["pages"], result["skipped"]), (True, 1, 2))
        row, = zol_promos._pages(self.out)
        self.assertEqual(row[0]["available"], self.clock.return_value.isoformat())
        self.assertEqual(row[0]["received"], T.isoformat())
        seal = (self.out/"integrity.json").read_bytes()
        self.assertEqual(sha256(seal).hexdigest(), result["sha256"])
        self.assertEqual(json.loads(seal)["recovery"]["skipped"], [SECOND, THIRD])
        self.assertFalse((self.raw/"integrity.json").exists())
        self.assertEqual(self.pin(), self.pins)
        self.assertEqual(self.get.call_count, 3)
        with self.assertRaises(ValueError):
            recovery.recover(self.raw, self.out, *self.pins)

    def test_late_or_tampered(self):
        self.clock.return_value = T + timedelta(hours=1)
        with self.assertRaises(ValueError):
            recovery.recover(self.raw, self.out, *self.pins)
        self.clock.return_value = T + timedelta(minutes=10)
        with self.assertRaises(ValueError):
            recovery.recover(self.raw, self.out, self.pins[0], "b"*64)
        (self.raw/"0.html").write_bytes(b"other")
        with self.assertRaises(ValueError):
            recovery.recover(self.raw, self.out, *self.pins)
        self.assertFalse(self.out.exists())

    def test_rejection_is_not_a_decoding_error(self):
        log = self.raw/"requests.json"
        data = json.loads(log.read_bytes())
        for bad in [dict(http=429), dict(reason="ValueError"), dict(url=THIRD), dict(http=403)]:
            log.write_text(json.dumps(data[:-1]+[dict(data[-1], **bad)]))
            with self.assertRaises(ValueError):
                recovery.recover(self.raw, self.out, *self.pin())
        self.assertFalse(self.out.exists())
        self.assertEqual(self.get.call_count, 3)
