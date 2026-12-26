from datetime import datetime, timedelta
from pathlib import Path
import unittest

from newswire.files import lines
from newswire.panel import plan

FILES = Path(__file__).resolve().parents[1] / "examples"
STOP = "2026-01-02T00:00:00+08:00"


class PanelTest(unittest.TestCase):
    def setUp(self):
        self.watches = lines(FILES / "watchlist.ndjson")
        self.rows = lines(FILES / "alerts.ndjson")

    def test_shanghai_midnight_and_independence(self):
        def sample(cutoff, watches, rows):
            return plan(watches, rows, cutoff=cutoff, reserve=4)["queue"][:4]

        base = sample(STOP, self.watches, [])
        self.assertEqual(base, sample("2026-01-01T16:00:00Z", self.watches[::-1], self.rows))
        self.assertEqual(base, sample("2026-01-02T15:59:59Z", self.watches, self.rows[::-1]))
        self.assertNotEqual(base, sample("2026-01-01T15:59:59Z", self.watches, []))

    def test_rotation_for_uneven_markets(self):
        watches = self.watches + [dict(self.watches[0], watch=str(i), sku_id=str(i)) for i in range(9)]
        for slots in range(1, len(watches) + 2):
            seen = set()
            for day in range(44):  # Four markets, largest has eleven watches.
                cutoff = datetime.fromisoformat(STOP) + timedelta(days=day)
                result = plan(watches, [], cutoff=cutoff.isoformat(), reserve=slots)
                keys = {item["watch"] for item in result["queue"]}
                self.assertEqual(len(keys), min(slots, len(watches)))
                self.assertEqual(len(result["coverage"]["blind"]), min(slots, 4))
                seen.update(keys)
            self.assertEqual(seen, {item["watch"] for item in watches})

    def test_overlap_and_deferred_notices(self):
        blind = plan(self.watches, [], cutoff=STOP, reserve=2)["queue"]
        others = [w for w in self.watches if w not in blind]
        notices = [dict(row, product=w) for row, w in zip(self.rows, [blind[0], *others])]
        result = plan(self.watches, notices * 2, cutoff=STOP, reserve=2, limit=3)
        self.assertEqual(result["queue"], [*blind, others[0]])
        self.assertEqual([r["source"] for r in result["routes"]], ["both", "blind", "notice", "notice"])
        self.assertEqual(result["routes"][-1]["action"], "deferred_limit")
        self.assertEqual(result["coverage"]["deferred"], [others[1]["watch"]])
        self.assertEqual(result["coverage"]["gaps"], sorted(w["watch"] for w in others[1:]))
        self.assertEqual(result["counts"]["duplicates"], 3)
        self.assertEqual(result["counts"]["deferred"], 1)
        self.assertIn("promoted", result["policy"])
        self.assertNotIn("159900", str(result))

    def test_rejected_notices_cannot_fill_slots(self):
        rows = [dict(self.rows[0], recorded_at=STOP), self.rows[1], dict(self.rows[2], token="PRIVATE")]
        result = plan(self.watches, rows, cutoff=STOP, hours=4, reserve=1)
        self.assertEqual([r["reason"] for r in result["issues"]],
                         ["outside_cutoff", "stale", "invalid_fields"])
        self.assertEqual(len(result["queue"]), 1)
        self.assertEqual(result["counts"]["unmatched"], 7)
        self.assertNotIn("PRIVATE", str(result))

    def test_bounds_and_empty_catalog(self):
        self.assertEqual(plan([], [], cutoff=STOP)["queue"], [])
        for reserve, limit in [(0, 1), (True, 1), (1, True), (1.0, 2), (3, 2)]:
            with self.assertRaises(ValueError):
                plan([], [], cutoff=STOP, reserve=reserve, limit=limit)
        with self.assertRaises(ValueError):
            plan(self.watches * 2, [], cutoff=STOP)
