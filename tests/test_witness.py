from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from newswire.files import lines
from newswire.witness import board, catalog, reconcile

FILES = Path(__file__).resolve().parents[1] / "examples"
STOP = "2026-01-02T10:00:00+08:00"


class WitnessTest(unittest.TestCase):
    def setUp(self):
        self.raw, self.checked, self.catalog = [
            lines(FILES / (k + ".ndjson")) for k in ("witnesses","reviews","watchlist")
        ]

    def result(self, **kw):
        return board(self.raw,self.checked,self.catalog,cutoff=STOP,**kw)

    def rejected(self):
        r = reconcile(self.raw,self.checked,self.catalog, cutoff=STOP)
        return {x["line"]:x["reason"] for x in r["rejected"]}

    def test_coverage_and_ties(self):
        r = self.result()
        self.assertEqual(r["status"], dict(included=3,conditional=1,price_conflict=1,
                                           not_seen=1,watch_mismatch=1))
        self.assertEqual(r["groups"][0]["tied"], ["demo-2","demo-3"])
        self.assertEqual(r["groups"][0]["minimum_fen"], 169900)
        self.assertIsNone(r["groups"][1]["minimum_fen"])
        self.assertEqual(r["intake"]["eligible"],4)

    def test_pending_and_mismatch(self):
        self.checked[0]["approved"] = 1
        self.checked[1]["confirmed_selection"] += "!"
        self.checked[2]["permission"] = "media_authorized"
        faults = self.rejected()
        self.assertEqual(faults[1],"pending_review")
        self.assertEqual(faults[2],"watch_mismatch")
        self.assertEqual(faults[3],"permission_not_confirmed")
        self.assertIsNone(self.result()["groups"][0]["minimum_fen"])

    def test_read_times_and_unstable_values(self):
        self.raw[0]["samples"][0]["at"] = self.raw[0]["samples"][1]["at"]
        self.raw[1]["samples"][1]["selection"] += "x"
        self.raw[2]["samples"][1]["stock"] = "sold_out"
        self.raw[3]["samples"][1]["button_fen"] = True
        errors = self.rejected()
        self.assertEqual([errors[i] for i in range(1,5)], [
            "wrong_interval","unstable_selection","stock_not_confirmed","missing_price"])

    def test_later_failure_interrupts_old_reading(self):
        w = deepcopy(self.raw[1])
        w.update(observed_at="2026-01-02T09:18:01+08:00", evidence="newer-demo")
        for n, r in enumerate(w["samples"]):
            r.update(at=f"2026-01-02T09:18:0{n}+08:00",stock="sold_out")
        self.raw.insert(0,w)
        self.checked.append(dict(self.checked[1], evidence=w["evidence"]))
        self.assertEqual(self.result()["groups"][0]["tied"],["demo-3"])

    def test_ties_on_identity_or_evidence_block(self):
        with self.assertRaises(ValueError):
            catalog(self.catalog+[dict(self.catalog[0],watch="renamed")])
        self.raw.append(self.raw[0])
        with self.assertRaises(ValueError):
            self.result()

    def test_overseas_different_area_and_expired(self):
        self.catalog[0]["region"] = "CN-11"
        self.catalog[1]["edition"] = "overseas"
        for i in range(2):
            self.checked[i]["product"] = deepcopy(self.catalog[i])
        self.checked[2].update(coupon="limited", starts_at="2026-01-02T08:00:00+08:00",
                               ends_at=STOP)
        r = self.result()
        self.assertEqual(len(r["groups"]),3)
        self.assertEqual(r["status"]["expired"],1)
        self.assertEqual(r["status"]["edition_out_of_scope"],1)

    def test_late_confirmation_is_exclusively_retrospective(self):
        at = "2026-01-02T09:12:01+08:00"
        self.checked[1]["origin"] = "backfill"
        with self.assertRaisesRegex(ValueError, "historical only"):
            self.result(observed_before=at)
        with self.assertRaisesRegex(ValueError, "cannot end"):
            self.result(live=False,observed_before="2026-01-03T01:00:00Z")
        replay = self.result(live=False,observed_before=at)
        self.assertEqual(replay["mode"],"retrospective")
        self.assertEqual(replay["included_later"],2)
        self.assertEqual(replay["status"],{"included":2,"not_seen":5})
        self.assertEqual(replay["groups"][0]["tied"],["demo-2"])
        self.assertEqual(replay["groups"][0]["samples"][1]["origin"],"backfill")
        self.checked[0].update(starts_at="2026-01-02T08:00:00+08:00", ends_at=at)
        self.checked[1]["checked_at"] = STOP
        review = self.result(live=False,observed_before=at)
        self.assertEqual(review["included_later"],0)
        self.assertEqual(review["status"]["expired"],1)
        self.assertEqual(review["status"]["not_seen"],6)
        self.assertEqual(self.rejected()[2],"outside_review_window")
        self.assertIsNone(review["groups"][0]["minimum_fen"])

    def test_backfill_and_clock(self):
        self.checked[0]["origin"] = "backfill"
        self.checked[1]["checked_at"] = STOP
        self.checked[2]["checked_at"] = "2026-01-02T09:23:00-00:00"
        errors = self.rejected()
        self.assertEqual(errors[1],"backfill_excluded")
        self.assertEqual(errors[2],"outside_review_window")
        self.assertEqual(errors[3],"invalid_review_time")
        self.assertEqual(self.result(live=False)["status"]["included"],1)


    def test_catalog_edits_cannot_transfer_reviews(self):
        for field, value in (("item_id", "P88"), ("shop", "B"), ("sku_id", "S99"),
                             ("model", "Z（虚构）"), ("region", "CN-11"), ("edition", "overseas")):
            with self.subTest(field=field):
                old = self.catalog[0][field]
                self.catalog[0][field] = value
                self.assertEqual(self.rejected()[1],"watch_mismatch")
                self.catalog[0][field] = old
        self.checked[0]["product"]["pack"] = True
        self.assertEqual(self.rejected()[1],"watch_mismatch")

    def test_late_check_does_not_retroactively_suppress_old_price(self):
        older = self.result()
        w = deepcopy(self.raw[1])
        w.update(observed_at="2026-01-02T09:18:01+08:00", evidence="late-demo")
        for n, sample in enumerate(w["samples"]):
            sample.update(at=f"2026-01-02T09:18:0{n}+08:00")
        self.raw.append(w)
        self.checked.append(dict(self.checked[1], evidence=w["evidence"], checked_at=STOP))
        self.assertEqual(self.result()["groups"], older["groups"])
        self.checked[-1] = dict(evidence=w["evidence"], watch=self.catalog[1]["watch"],
                                approved=False, product=deepcopy(self.catalog[1]),
                                checked_at="2026-01-02T09:20:00+08:00")
        self.assertEqual(self.result()["groups"][0]["tied"], ["demo-3"])
        self.assertEqual(self.result()["status"]["pending_review"],1)

    def test_both_reads_must_fall_within_the_campaign(self):
        self.checked[0].update(starts_at=self.raw[0]["observed_at"], ends_at=STOP)
        self.assertEqual(self.rejected()[1], "campaign_not_active")


    def test_manual_binding_survives_the_queue(self):
        w = self.raw[0]
        w.update(v=2, via="manual", product=deepcopy(self.catalog[0]))
        self.assertEqual(self.result()["intake"]["eligible"],4)
        for key in ("shop", "sku_id", "item_id", "selection", "region", "watch"):
            with self.subTest(key=key):
                w["product"] = {**self.catalog[0], key: "another"}
                self.assertEqual(self.rejected()[1], "watch_mismatch")
        w.pop("product")
        self.assertNotEqual(self.result()["intake"]["eligible"],4)


    def test_practice_is_not_a_personal_price(self):
        self.assertTrue(self.result()["practice"])
        self.assertEqual(self.result()["scope"],"practice_only")
        self.catalog[0]["model"]="Z"
        with self.assertRaisesRegex(ValueError,"separate practice"):
            self.result()
        for item in self.catalog:
            item["model"]="Z"
        with self.assertRaisesRegex(ValueError,"practice evidence"):
            self.result()

    def add_manual(self, minute, amount=10000, stock="in_stock", approve=True, suffix=""):
        w=deepcopy(self.raw[0])
        w.update(v=2,via="manual",product=deepcopy(self.catalog[0]),
                 evidence=f"test-reading-{minute}-{suffix}")
        for n,s in enumerate(w["samples"]):
            s.update(at=f"2026-01-02T09:{minute}:0{n}+08:00",stock=stock,
                     top_fen=amount,button_fen=amount)
        w["observed_at"]=w["samples"][1]["at"]
        self.raw.append(w)
        if approve:
            self.checked.append(dict(self.checked[0],evidence=w["evidence"],confirmed_total_fen=amount,
                                     checked_at="2026-01-02T09:55:00+08:00",list_fen=amount))

    def test_bound_manual_unreviewed_suspends_price(self):
        self.add_manual(31,stock="sold_out",approve=False)
        self.assertEqual(self.result()["status"]["stock_not_confirmed"],1)
        self.add_manual(32,approve=False)
        self.assertEqual(self.result()["status"]["pending_review"],1)
        self.add_manual(32,suffix="alt",approve=False)
        self.assertEqual(self.result()["status"]["conflicting_observations"],1)

    def test_reconcile_preserves_interrupted_comparisons(self):
        self.add_manual(31, stock="sold_out", approve=False)
        self.add_manual(33, amount=9000)
        def run():
            return reconcile(self.raw,self.checked,self.catalog,cutoff=STOP)
        r=run()
        self.assertFalse(r["changes"])
        self.assertEqual(r["skipped_changes"][0]["reasons"],["verification_gap"])
        self.add_manual(36, amount=8000)
        self.assertEqual(run()["changes"][0]["delta_fen"],-1000)
        self.add_manual(36, amount=7000, suffix="other")
        self.assertEqual(run()["skipped_changes"][0]["reasons"],["conflicting_time"])

    def test_group_floor_and_exact_options(self):
        self.catalog[0]["variant"]="无线版"
        self.checked[0]["product"]["variant"]="无线版"
        group=self.result()["groups"][0]
        self.assertTrue(group["mixed_options"])
        self.assertIsNone(group["minimum_fen"])
        self.assertEqual((group["minima_fen"],group["tied"]), ({},[]))
        self.assertEqual(group["covered"], 3)
        prices={r["variant"]:r["minimum_fen"] for r in group["variants"]}
        self.assertEqual(prices["无线版"],189000)
        self.assertEqual(prices["标准装"],169900)
        self.assertEqual(next(v["minima_fen"] for v in group["variants"]
                              if v["variant"]=="无线版"), {"jd":189000})
        self.assertEqual(group["samples"][0]["variant"],"无线版")

    def test_window_requires_both_readings(self):
        result = self.result(start_at="2026-01-02T09:10:01+08:00")
        self.assertEqual(result["status"]["crosses_window_start"], 1)
        self.assertNotIn("jd", result["groups"][0]["minima_fen"])
        self.assertEqual(self.result(start_at="2026-01-02T01:10:00Z")["status"]["included"], 3)
        self.assertEqual(self.result(start_at="2026-01-02T09:59:00+08:00")["status"], {"not_seen":7})
        with self.assertRaises(ValueError):
            self.result(start_at=STOP)

    def test_shared_ocr_pair_distinct_shops(self):
        first = self.raw[0]
        first["via"] = "ocr"
        review = self.checked[0]
        review["permission"] = "media_authorized"
        other = dict(self.catalog[0], watch="other", shop="另一店", sku_id="OtherS",item_id="OtherP")
        self.catalog.append(other)
        self.raw.append(dict(deepcopy(first), evidence="another-ocr"))
        second = dict(review, product=other, watch="other", evidence="another-ocr")
        self.checked.append(second)
        self.assertEqual(self.result()["status"]["ocr_pair_collision"], 2)
        self.assertNotIn("jd", self.result()["groups"][0]["minima_fen"])
        second["checked_at"] = STOP
        self.assertEqual(self.result()["status"]["included"], 3)
        second["checked_at"] = review["checked_at"]
        self.raw[-1]["samples"][0]["at"] = "2026-01-02T09:09:59+08:00"
        self.assertEqual(self.result()["status"]["included"], 4)

    def test_pending_export_suspends_old_price_and_change(self):
        self.add_manual(31, amount=10000)
        self.add_manual(32, stock="sold_out", approve=False)
        pending = self.raw[-1]
        pending.update(via="file", evidence="file-out-of-stock")
        self.assertEqual(self.result()["status"]["stock_not_confirmed"], 1)
        self.checked.append(dict(evidence=pending["evidence"], watch=self.catalog[0]["watch"],
                                 approved=False))
        sample = self.result()["groups"][0]["samples"][0]
        self.assertEqual(sample["status"], "stock_not_confirmed")
        self.assertIsNone(sample["price_fen"])
        self.add_manual(33, amount=6000)
        result = reconcile(self.raw, self.checked, self.catalog, cutoff=STOP)
        self.assertFalse(result["changes"])
        self.assertEqual(result["skipped_changes"][0]["reasons"], ["verification_gap"])

    def test_export_does_not_block_another_sku_or_an_earlier_cut(self):
        self.add_manual(31, amount=10000)
        before = self.result()["groups"]
        self.add_manual(32, stock="sold_out", approve=False)
        w = self.raw[-1]
        w["via"] = "file"
        with patch.dict(w["product"], sku_id="changed"):
            self.assertEqual(self.result()["groups"], before)
        self.checked.append(dict(evidence=w["evidence"], watch=w["product"]["watch"], approved=False,
                                 product=w["product"], checked_at=STOP))
        self.assertEqual(self.result()["groups"], before)
        self.checked[-1]["checked_at"] = "2026-01-02T09:59:59+08:00"
        self.assertEqual(self.result()["status"]["stock_not_confirmed"], 1)
        replay = self.result(live=False, observed_before=w["observed_at"])
        self.assertEqual(replay["groups"][0]["minimum_fen"], 10000)
        self.assertEqual(replay["included_later"], 1)

    def test_late_backfill_does_not_erase_earlier_manual_price(self):
        self.add_manual(31, amount=10000)
        self.add_manual(32, stock="sold_out")
        self.checked[-1].update(origin="backfill", checked_at=STOP)
        self.assertEqual(self.result()["groups"][0]["minimum_fen"], 10000)

    def test_placeholder_product_not_included(self):
        self.catalog[0]["shop"] = "待确认"
        self.checked[0]["product"]["shop"] = "待确认"
        self.assertEqual(self.rejected()[1], "unknown_product")
