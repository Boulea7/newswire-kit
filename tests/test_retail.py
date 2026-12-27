import copy
import json
from pathlib import Path
import unittest

from newswire.retail import audit


CUT = "2026-03-02T00:00:00+08:00"


def sample(hour=10, price=9900, **updates):
    read = dict(sku_id="s1", variant="K1 黑", capacity="1TB", pack=1)
    row = dict(
        platform="pdd", channel="app", region="CN-31", item_id="p1", **read,
        observed_at=f"2026-03-01T{hour:02d}:00:00+08:00", origin="captured",
        stock="in_stock", member="none", subsidy="none", coupon="none",
        shipping_fen=0, personal=False, condition_source="detail",
        starts_at=None, ends_at=None, list_fen=10800, evidence=f"obs-{hour}",
        missing={}, reads=[dict(read, top_fen=price, button_fen=price) for _ in range(2)],
    )
    return row | updates


def report(*rows, **options):
    return audit(list(rows), cutoff=CUT, **options)


class RetailTests(unittest.TestCase):
    def test_sorted_by_instant_and_uses_total_not_listing(self):
        rows = [sample(11, 9000, shipping_fen=500, list_fen=11000),
                sample(10, shipping_fen=500, observed_at="2026-03-01T02:00:00Z")]
        original = copy.deepcopy(rows)
        result = report(*rows)
        self.assertEqual(rows, original)
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["counts"]["eligible"], 2)
        change, = result["changes"]
        self.assertEqual(change["delta_fen"], -900)
        self.assertEqual(change["previous_evidence"], "obs-10")
        self.assertEqual(change["evidence"], "obs-11")
        json.dumps(result, allow_nan=False)

    def test_latest_pair_including_rise_and_flat(self):
        self.assertEqual(report(sample(), sample(11, 9000), sample(12, 9000))["changes"], [])
        change, = report(sample(), sample(11, 9000), sample(12, 9010))["changes"]
        self.assertEqual(change["delta_fen"], 10)

    def test_isolate_channels_variants_and_terms(self):
        for key, value in dict(platform="jd", channel="web", region="CN-11",
                               item_id="p2", sku_id="s2", capacity="2TB", variant="K1 白",
                               member="plus", shipping_fen=1, condition_source="terms",
                               starts_at=sample()["observed_at"], ends_at="2026-03-03T00:00:00Z",
                               coupon="spring", subsidy="local").items():
            with self.subTest(key=key):
                terms = dict(starts_at="2026-02-28T00:00:00Z", ends_at="2026-04-01T00:00:00Z")
                row = sample(11, 9000, **(terms | {key: value}))
                if key in row["reads"][0]:
                    for read in row["reads"]:
                        read[key] = value
                result = report(sample(**terms), row)
                self.assertEqual(result["counts"]["eligible"], 2)
                self.assertEqual(result["changes"], [])

    def test_identical_restrictions_do_not_create_ordinary_price_changes(self):
        window = dict(starts_at=sample(9)["observed_at"], ends_at="2026-03-03T00:00:00Z")
        for terms, reasons in [
            (dict(member="PLUS"), ["conditional"]),
            (window, ["campaign"]),
            (dict(window, coupon="满90减10"), ["conditional", "campaign"]),
            (dict(window, subsidy="local"), ["conditional", "campaign"]),
        ]:
            for live in (True, False):
                with self.subTest(terms=terms, live=live):
                    result = report(sample(11, 9000, **terms), sample(**terms), live=live)
                    self.assertEqual(result["counts"]["eligible"], 2)
                    self.assertEqual(result["changes"], [])
                    self.assertEqual(result["skipped_changes"], [
                        dict(previous_line=2, line=1, reasons=reasons)])

    def test_changed_terms_and_intervening_conditions(self):
        for terms in (dict(member="PLUS"), dict(shipping_fen=500), dict(condition_source="terms")):
            result = report(sample(), sample(11, 9500, **terms), sample(12, 9000))
            self.assertEqual(result["changes"], [])
            self.assertIn("terms_changed", result["skipped_changes"][0]["reasons"])
        result = report(sample(), sample(11, 9500, variant="新版", reads=[
            dict(r, variant="新版") for r in sample(11, 9500)["reads"]]))
        self.assertEqual(result["skipped_changes"][0]["reasons"], ["selection_changed"])

    def test_ineligible_observations_break_continuity(self):
        for update in (dict(stock="sold_out"), dict(personal=True), dict(condition_source=""),
                       dict(coupon="unknown"), dict(subsidy=None), dict(pack=2),
                       dict(shipping_fen=-1), dict(shipping_fen=True), dict(reads=[]),
                       dict(coupon="spring"), dict(missing={"coupon":"not recorded"})):
            with self.subTest(update=update):
                row = sample(11, **update)
                if "pack" in update:
                    for read in row["reads"]:
                        read["pack"] = 2
                result = report(sample(), row, sample(12, 8900))
                self.assertEqual(result["counts"]["eligible"], 2)
                self.assertEqual(result["changes"], [])
                self.assertEqual(result["issues"][0]["line"], 2)
                self.assertEqual(report(sample(), sample(12, 8900), sample(13, **update))["changes"], [])

    def test_two_matching_selections_and_integer_prices(self):
        for key, value in (("sku_id","s2"), ("variant","K1 白"), ("capacity","2TB"),
                           ("pack", True), ("top_fen",9000), ("button_fen",9000)):
            row = sample()
            row["reads"][1][key] = value
            self.assertFalse(report(row)["eligible"], key)
        for value in (True, 99.0, "99", -1, 0, None):
            self.assertFalse(report(sample(price=value))["eligible"])
        row = sample()
        for read in row["reads"]:
            read["top_fen"] = 9000
        self.assertFalse(report(row)["eligible"])
        row["reads"][0]["button_fen"] = 9000
        row["reads"][1]["top_fen"] = 9900
        self.assertFalse(report(row)["eligible"])

    def test_missing_listing_requires_reason(self):
        self.assertFalse(report(sample(list_fen=None))["eligible"])
        row = sample(list_fen=None, missing={"list_fen": "direct detail"})
        self.assertEqual(len(report(row)["eligible"]), 1)

    def test_strict_cutoff_and_campaign_boundaries(self):
        with self.assertRaises(ValueError):
            audit([], cutoff="2026-03-02")
        for instant in (CUT, "2026-03-01T16:00:00Z", "2026-03-01T15:00:00", "bad", None):
            self.assertFalse(report(sample(observed_at=instant))["eligible"])
        now = sample()["observed_at"]
        for update in (dict(ends_at=now), dict(starts_at=sample(11)["observed_at"])):
            row = sample(**(dict(starts_at=sample(9)["observed_at"], ends_at=CUT) | update))
            self.assertFalse(report(row, live=False)["eligible"])
        row = sample(starts_at=now, ends_at=CUT, subsidy="sale")
        self.assertFalse(report(row)["eligible"])
        self.assertEqual(len(report(row, live=False)["eligible"]), 1)

    def test_backfill_requires_known_recording_time_and_explicit_replay(self):
        row = sample(11, 9000, origin="backfill")
        self.assertFalse(report(row, live=False)["eligible"])
        for recorded in (CUT, sample()["observed_at"]):
            self.assertFalse(report(row | {"recorded_at": recorded}, live=False)["eligible"])
        row["recorded_at"] = sample(12)["observed_at"]
        self.assertFalse(report(row)["eligible"])
        result = report(sample(), row, live=False)
        self.assertEqual(result["eligible"][1]["origin"], "backfill")
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["skipped_changes"][0]["reasons"], ["backfill"])
        for live in (True, False):
            self.assertFalse(report(sample(), row, sample(12, 8500), live=live)["changes"])
        same_time = sample(11, evidence="other")
        for pair in ((row, same_time), (same_time, row)):
            self.assertFalse(report(*pair, sample(12, 8500))["changes"])

    def test_capture_after_24_hours_requires_backfill(self):
        row = sample(recorded_at="2026-03-02T10:00:00+08:00")
        cutoff = "2026-03-02T12:00:00+08:00"
        self.assertEqual(audit([row], cutoff=cutoff)["counts"]["eligible"], 1)
        row["recorded_at"] = "2026-03-02T10:00:01+08:00"
        for live in (True, False):
            result = audit([row, sample(11, 9000)], cutoff=cutoff, live=live)
            self.assertEqual(result["issues"], [dict(line=1, reasons=["requires_backfill"])])
            self.assertFalse(result["changes"])

    def test_unusable_evidence_does_not_create_or_hide_an_offer(self):
        for update in (dict(recorded_at="bad"), dict(recorded_at=sample()["observed_at"]),
                       dict(evidence="none"), dict(evidence="broken/file")):
            with self.subTest(update=update):
                row = sample(11, **update)
                self.assertFalse(report(sample(), row, sample(12, 9000))["changes"])
        for sku in ("unknown", "none", "NA", "null"):
            row = sample(sku_id=sku)
            for read in row["reads"]:
                read["sku_id"] = sku
            self.assertFalse(report(row)["eligible"])
        future = sample(13, recorded_at=CUT, evidence="obs-12")
        self.assertEqual(len(report(sample(), sample(12, 9000), future)["changes"]), 1)

    def test_conflicting_duplicates_fail_closed(self):
        for update in (dict(observed_at="2026-03-01T02:00:00Z"), dict(evidence="obs-10")):
            result = report(sample(), sample(11, 9000, **update))
            self.assertFalse(result["eligible"])
            self.assertFalse(result["changes"])
            self.assertEqual(len(result["issues"]), 2)

    def test_reject_malformed_fields_and_never_echo_payload(self):
        for row in (None, [], {}, sample(platform=[]), sample(evidence="../private"),
                    sample(evidence="https://invalid/private"), sample(cookie="private"),
                    sample(reads=[{}, []]), sample(missing=[]), sample(sku_id=""),
                    sample(reads=[r | {"account":"private"} for r in sample()["reads"]])):
            result = report(row)
            self.assertFalse(result["eligible"])
            self.assertNotIn("private", json.dumps(result))

    def test_example_covers_four_markets(self):
        path = Path(__file__).resolve().parents[1] / "examples/offers.ndjson"
        rows = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
        result = audit(rows, cutoff="2027-01-01T00:00:00Z")
        self.assertTrue({"taobao","jd","pdd","douyin"} <= {r["platform"] for r in result["eligible"]})
        self.assertTrue(result["changes"])
        self.assertTrue(result["issues"])

    def test_practice_prefixes_are_isolated_without_a_catalog(self):
        for prefix in ("practice-", "W-Example-", "demo-"):
            demo = sample(evidence=prefix + "only")
            self.assertEqual(report(demo)["scope"], "practice_only")
            with self.assertRaisesRegex(ValueError, "separate practice"):
                report(demo, sample(11))
            self.assertTrue(report(demo, sample(11), practice=True)["practice"])
        self.assertFalse(report(sample())["practice"])

    def test_placeholder_is_not_a_specification(self):
        for value in ("待确认", "请选择", "unsure", "none", "？"):
            row = sample(capacity=value)
            for read in row["reads"]:
                read["capacity"] = value
            self.assertFalse(report(row)["eligible"])
