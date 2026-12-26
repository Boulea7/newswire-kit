import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from newswire import collect, ledger, model, source_manifest
from newswire.__main__ import pack
from newswire.files import read

ROOT = Path(__file__).resolve().parents[1]


class SourceManifestTests(unittest.TestCase):
    def setUp(self):
        self.sources = collect.registry([ROOT / "sources/ai.ndjson"])

    def test_pending_clock_is_deterministic_except_generation_time(self):
        result = source_manifest.build(self.sources, cutoff="2026-12-27T08:00:00+08:00",
                                       observed_at="2026-12-27T07:45:00+08:00")
        self.assertEqual(result["clock"]["cutoff_relation"], "before_cutoff")
        self.assertFalse(result["clock"]["live_eligible"])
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


STOP = "2026-01-03T08:00:00+08:00"
SNAPSHOT = "2026-01-02T23:59:59.999999Z"
SEEN = "2026-01-02T23:59:30Z"
SAVED = "2026-01-02T23:59:31Z"
SOURCE = dict(id="reed", kind="rss", family="reed", origin="primary", topic="storage",
              desk="hardware", url="https://reed.example/rss")
RECEIPT = dict(source="reed", channel="fetch", status="ok", http=200, receipt=1, rows=1,
               clocks={"explicit": 1}, future=0, observed=SEEN, recorded=SAVED)


def manifest(*rows, snapshot=SNAPSHOT, sources=(SOURCE,)):
    return source_manifest.build(list(sources), cutoff=STOP, observed_at=snapshot, receipts=list(rows))


class ReceiptClockTests(unittest.TestCase):
    def test_half_open_and_mixed_offsets(self):
        self.assertTrue(manifest(dict(RECEIPT, recorded=SNAPSHOT))["clock"]["live_eligible"])
        for at in (STOP, "2026-01-03T00:00:00Z", "2026-01-03T00:00:00.000001Z"):
            self.assertFalse(manifest(RECEIPT, snapshot=at)["clock"]["live_eligible"])
            for field in ("observed", "recorded", "available", "available_at", "published"):
                with self.subTest(field=field, at=at):
                    result = manifest(dict(RECEIPT, **{field: at}))
                    self.assertFalse(result["clock"]["live_eligible"])
                    self.assertEqual(result["sources"][0]["timing"], field + "_at_or_after_cutoff")

    def test_missing_reversed_and_non_fetch_clocks(self):
        cases = [
            (dict(recorded=None), "invalid_recorded"),
            (dict(observed="2026-01-02"), "invalid_observed"),
            (dict(published="2026-01-02T23:59:30-00:00"), "invalid_published"),
            (dict(published=SAVED), "published_after_observed"),
            (dict(recorded="2026-01-02T23:59:29Z"), "recorded_before_observed"),
            (dict(available=SEEN), "available_before_recorded"),
            (dict(channel="archive"), "not_live_fetch"),
            (dict(mode="backfill"), "not_live_fetch"),
            (dict(status="manual"), "manual"),
            (dict(status="unchanged"), "no_new_rows"),
            (dict(status="empty"), "no_new_rows"),
            (dict(http=403), "unexpected_http"),
            (dict(receipt=0), "missing_receipt_id"),
            (dict(future=1), "unconfirmed_or_future_publication"),
            (dict(clocks={"date": 1}), "unconfirmed_publication"),
            (dict(clocks={"explicit": 1, "unknown": 1}, rows=2), "unconfirmed_publication"),
            (dict(basis="assumed"), "unconfirmed_publication"),
        ]
        for patch_, reason in cases:
            with self.subTest(fields=patch_):
                result = manifest(dict(RECEIPT, **patch_))
                self.assertFalse(result["clock"]["live_eligible"])
                self.assertEqual(result["sources"][0]["timing"], reason)
        self.assertEqual(manifest(RECEIPT, snapshot=SEEN)["sources"][0]["timing"], "recorded_after_snapshot")
        bare = {k: v for k, v in RECEIPT.items() if k not in ("future", "clocks")}
        self.assertFalse(manifest(bare)["clock"]["live_eligible"])
        self.assertTrue(manifest(dict(bare, published=SEEN))["clock"]["live_eligible"])

    def test_concurrent_sources_do_not_share_a_clock(self):
        sources = (SOURCE, dict(SOURCE, id="echo"))
        late = dict(RECEIPT, source="echo", recorded=STOP, receipt=2)
        result = manifest(late, RECEIPT, sources=sources)
        self.assertFalse(result["clock"]["live_eligible"])
        self.assertEqual(result["counts"], {"ok": 2})
        self.assertEqual(result["handoff"]["review_sources"], ["reed"])
        self.assertEqual(result["handoff"]["held_sources"], ["echo"])
        self.assertEqual(result["failures"], [])

    def test_ambiguous_inputs_do_not_silently_choose_one_clock(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path = folder / "receipts.json"
        for body in ('[{"recorded":"a","recorded":"b"}]', '{"receipts":[],"results":[]}', '[NaN]'):
            path.write_text(body)
            with self.assertRaises(ValueError):
                source_manifest.load_receipts(path)
        for fields in (dict(rows=[{"title": "content"}]), dict(status=[]), dict(receipt=True),
                       dict(clocks={"explicit": True})):
            with self.assertRaises(ValueError):
                manifest(dict(RECEIPT, **fields))

    def test_offline_feed_receipts_and_ledger_replay(self):
        # Exercise actual feed parsing, receipt commit, selection and deduplication.
        folder = Path(self.enterContext(TemporaryDirectory()))
        db = self.enterContext(ledger.connect(folder / "ledger.db", create=True))
        sources = [SOURCE, dict(SOURCE, id="echo", family="echo", origin="aggregator"),
                   dict(SOURCE, id="late"), dict(SOURCE, id="advance"), dict(SOURCE, id="old")]
        receipts = []
        for src, title, published, recorded in (
            (sources[0], "芦湾发布星砂固态硬盘", "Fri, 02 Jan 2026 00:00:00 GMT", SAVED),
            (sources[1], "快讯：芦湾正式发布星砂固态硬盘", "Fri, 02 Jan 2026 00:05:00 GMT", SAVED),
            (sources[2], "截稿后才落库", "Fri, 02 Jan 2026 23:59:00 GMT", "2026-01-03T00:01:00Z"),
            (sources[3], "先观察后发布", "Fri, 02 Jan 2026 23:59:45 GMT", SAVED),
            (sources[4], "昨天已发布今天新看到", "Thu, 01 Jan 2026 23:59:59 GMT", SAVED),
        ):
            body = (f'<rss><channel><item><title>{title}</title><link>https://reed.example/{src["id"]}</link>'
                    f'<pubDate>{published}</pubDate><description>容量 512 GB。</description>'
                    '</item></channel></rss>').encode()
            with patch.object(collect, "fetch", return_value=(body, {"status": 200})), \
                    patch.object(collect, "now", return_value=SEEN), \
                    patch.object(ledger, "now", return_value=ledger.stamp(model.parse_time(recorded))):
                receipts.append(collect.collect_one(db, src, hosts=frozenset()))
        path = folder / "receipts.json"
        path.write_text(json.dumps(receipts))
        report = manifest(*source_manifest.load_receipts(path), sources=sources)
        self.assertEqual(report["handoff"]["held_sources"], ["advance", "late"])
        self.assertEqual(report["handoff"]["review_sources"], ["echo", "old", "reed"])
        self.assertNotIn("星砂", json.dumps(report, ensure_ascii=False))
        out = folder / "packet"
        run = pack(db, desk="hardware", cutoff=STOP, hours=24, view="live", limit=18, byte_budget=8200, out=out)
        self.assertEqual((run["observed_pool"], run["kept"]), (2, 1))
        card, = read(out / "cards.json")
        self.assertEqual(card["source"], "reed")
        self.assertEqual(len(card["related"]), 1)

    def test_late_correction_does_not_replace_the_observed_version(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        db = self.enterContext(ledger.connect(folder / "ledger.db", create=True))
        history = [json.loads(line) for line in (ROOT / "examples/history.ndjson").read_text().splitlines()]
        early, correction = history[0], history[2]
        self.assertEqual(early["url"], correction["url"])
        for row in (early, correction):
            # Match the fixture's real publication and observation order in a temporary ledger.
            with patch.object(ledger, "now", return_value=ledger.stamp(model.parse_time(row["observed"]))):
                receipt = ledger.append(db, [row], source=row["source"], observed=row["observed"],
                                        channel="fetch", report={"status": "ok", "future": 0})
            report = manifest(receipt, sources=[dict(SOURCE, id=row["source"])])
            self.assertEqual(report["clock"]["live_eligible"], row is early)
        observed, = ledger.window(db, "hardware", STOP, hours=24, view="live")
        self.assertIn("512 GB", observed["text"])
        self.assertEqual(len(ledger.window(db, "hardware", STOP, hours=24, view="history")), 2)
