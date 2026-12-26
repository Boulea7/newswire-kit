import unittest
from newswire import collect, source_manifest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SourceManifestTests(unittest.TestCase):
    def setUp(self):
        self.sources = collect.registry([ROOT / "sources/ai.ndjson"])

    def test_pending_clock_is_deterministic_except_generation_time(self):
        result = source_manifest.build(self.sources, cutoff="2026-12-27T08:00:00+08:00",
                                       observed_at="2026-12-27T07:45:00+08:00")
        self.assertEqual(result["clock"]["cutoff_relation"], "before_cutoff")
        self.assertTrue(result["clock"]["live_eligible"])
        self.assertEqual(result["counts"], {"pending": len(self.sources)})
        self.assertEqual(result["failures"], [])
        self.assertEqual([s["id"] for s in result["sources"]], sorted(s["id"] for s in self.sources))

    def test_failed_receipt_is_preserved_without_content(self):
        sid = self.sources[0]["id"]
        result = source_manifest.build(self.sources, cutoff="2026-12-27T08:00:00+08:00",
                                       observed_at="2026-12-27T08:01:00+08:00",
                                       receipts=[{"source": sid, "status": "unavailable", "http": 403,
                                                  "reason": "access denied"}])
        row = next(x for x in result["sources"] if x["id"] == sid)
        self.assertEqual(row["failure"], {"http": 403, "reason": "access denied"})
        self.assertEqual(result["clock"]["cutoff_relation"], "after_cutoff")
        self.assertFalse(result["clock"]["live_eligible"])
        self.assertIn(sid, result["failures"])

    def test_unknown_and_duplicate_receipts_rejected(self):
        with self.assertRaises(ValueError):
            source_manifest.build(self.sources, cutoff="2026-12-27T08:00:00+08:00",
                                  observed_at="2026-12-27T07:00:00+08:00",
                                  receipts=[{"source": "unknown", "status": "ok"}])
        sid = self.sources[0]["id"]
        with self.assertRaises(ValueError):
            source_manifest.build(self.sources, cutoff="2026-12-27T08:00:00+08:00",
                                  observed_at="2026-12-27T07:00:00+08:00",
                                  receipts=[{"source": sid}, {"source": sid}])
