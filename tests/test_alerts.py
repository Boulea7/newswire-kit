from pathlib import Path
import unittest

from newswire.alerts import plan
from newswire.files import lines

FILES = Path(__file__).resolve().parents[1] / "examples"
STOP = "2026-01-02T00:00:00+08:00"


class AlertTest(unittest.TestCase):
    def setUp(self):
        self.rows = lines(FILES / "alerts.ndjson")
        self.watches = lines(FILES / "watchlist.ndjson")
        self.first = self.rows[0]

    def result(self, rows, **kw):
        return plan(rows, self.watches, cutoff=STOP, **kw)

    def reject(self, reason, **changes):
        report = self.result([dict(self.first, **changes)])
        self.assertEqual(report["queue"], [])
        self.assertEqual(report["issues"], [{"line": 1, "reason": reason}])

    def test_sample(self):
        report = self.result(self.rows[::-1], limit=2)
        self.assertEqual(report["queue"], self.watches[:2])
        self.assertNotIn("159900", str(report))
        self.assertEqual(report["counts"], dict(notices=3, watches=7, matched=3, queued=2,
                                                deferred=1, unmatched=4, rejected=0, duplicates=0))
        self.assertEqual(report["coverage"]["queued"], {"jd": 1, "taobao": 1})
        self.assertEqual(report["routes"][-1]["action"], "deferred_limit")
        self.assertEqual(self.result([])["queue"], [])

    def test_full_identity(self):
        for key, value in self.first["product"].items():
            with self.subTest(key=key):
                for other in ([True, 1.0, 2] if key == "pack" else [value + "2", [], None]):
                    self.reject("watch_mismatch", product={**self.first["product"], key: other})
        for key, value in [("capacity", "未知"), ("sku_id", "UNKNOWN"), ("edition", "unsure")]:
            self.watches[0][key] = value
            self.reject("unknown_product", product=self.watches[0])
            self.watches[0][key] = self.first["product"][key]
        with self.assertRaises(ValueError):
            plan([], self.watches * 2, cutoff=STOP)

    def test_redaction_and_amounts(self):
        for key in ("url", "token", "coupon_code", "address", "approved", "text", "currency"):
            report = self.result([dict(self.first, **{key: "PRIVATE"})])
            self.assertNotIn("PRIVATE", str(report))
            self.assertEqual(report["counts"]["rejected"], 1)
        for amount in (True, None, -1, 0, 100_000_001, 1.5, "100起"):
            self.reject("invalid_amount", advertised_fen=amount, currency="CNY")
        self.reject("invalid_amount", advertised_fen=100, currency="USD")
        for perm in ("login", [], None):
            self.reject("invalid_permission", permission=perm)
        for tags in ([], [[]], ["member", "member"], "coupon", ["CODE"]):
            self.reject("invalid_conditions", conditions=tags)

    def test_window(self):
        self.reject("outside_cutoff", recorded_at=STOP)
        self.reject("outside_cutoff", notified_at=STOP, recorded_at=STOP)
        self.reject("invalid_time", recorded_at="2026-01-01T19:00:00+08:00")
        self.reject("invalid_time", notified_at="2026-01-01T19:00:00")
        self.reject("invalid_time", starts_at=STOP)
        self.reject("invalid_time", conditions=["limited"])
        self.reject("expired", starts_at=self.first["notified_at"], ends_at=STOP)
        self.reject("not_started", starts_at="2026-01-01T16:00:01Z", ends_at="2026-01-01T17:00:00Z")
        self.reject("stale", notified_at="2025-12-31T15:59:59Z")
        edge = dict(self.first, notified_at="2025-12-31T16:00:00Z", starts_at=STOP,
                    ends_at="2026-01-01T17:00:00Z")
        self.assertEqual(self.result([edge])["queue"], self.watches[:1])

    def test_no_duplicate_boost_or_future_displacement(self):
        old = dict(self.first, notified_at=self.rows[2]["notified_at"])
        late = dict(self.first, notified_at="2026-01-01T15:59:00Z", recorded_at=STOP)
        report = self.result([old, *self.rows, self.first, late])
        self.assertEqual(report["queue"], self.watches[:3])
        self.assertEqual(report["counts"]["duplicates"], 2)
        self.assertEqual(report["counts"]["rejected"], 1)
        self.assertEqual(report["routes"][0]["line"], 2)

    def test_arguments(self):
        for key in ("hours", "limit"):
            for value in (True, 0, 2.5, -1):
                with self.assertRaises(ValueError):
                    self.result([], **{key: value})
        with self.assertRaises(ValueError):
            plan([], [], cutoff="2026-01-01")
