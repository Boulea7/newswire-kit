"""Realistic edge cases for the local two-date comparison."""
from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import files
from newswire.ledger import fingerprint
from newswire.retail_pairs import compare, main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
CUT = "2026-01-03T08:00:00+08:00"


def verified(watches, amounts, day="02", minute="10"):
    captures, reviews = [], []
    ref = files.lines(EXAMPLES / "witnesses.ndjson")[0]
    check = files.lines(EXAMPLES / "reviews.ndjson")[0]
    for w, amount in zip(watches, amounts, strict=True):
        start = f"2026-01-{day}T09:{minute}"
        evidence = f"demo-{day}-{minute}-" + w["watch"]
        cap = dict(deepcopy(ref), v=2, product=deepcopy(w), platform=w["platform"], evidence=evidence,
                   observed_at=start + ":01+08:00")
        for idx, sample in enumerate(cap["samples"]):
            sample.update(at=start + f":0{idx}+08:00", selection=w["selection"], button_fen=amount,
                          top_fen=amount)
        captures.append(cap)
        reviews.append(dict(check, evidence=evidence, watch=w["watch"], product=deepcopy(w),
                            confirmed_total_fen=amount, list_fen=amount, confirmed_selection=w["selection"],
                            checked_at=start + ":31+08:00"))
    return captures, reviews


class DailyPairs(unittest.TestCase):
    def setUp(self):
        self.w = files.lines(EXAMPLES / "watchlist.ndjson")[:3]
        self.a, self.b = verified(self.w, [10000, 11000, 14000])
        self.c, self.d = verified(self.w, [10500, 9900, 14000], day="03")

    def report(self, cut=CUT):
        return compare(self.w, self.a, self.b, self.c, self.d, boundary=cut)

    def panel(self):
        return self.report()["panels"][0]

    def test_switch_distinct_from_both_shops(self):
        p = self.panel()
        self.assertEqual(p["floor"], dict(previous_fen=10000, current_fen=9900, delta_fen=-100,
                                         previous_watches=["demo-1"], current_watches=["demo-2"], switched=True))
        self.assertEqual(p["directions"], {"up": 1, "down": 1, "flat": 1})
        self.assertEqual([r["delta_fen"] for r in p["samples"]], [500, -1100, 0])

    def test_tie_continuity(self):
        self.c, self.d = verified(self.w, [11000, 11000, 11000], "03")
        self.assertFalse(self.panel()["floor"]["switched"])

    def test_missing_winner_never_report_group(self):
        self.c.pop(0)
        self.d.pop(0)
        p = self.panel()
        self.assertIsNone(p["floor"])
        self.assertEqual(p["paired"], 2)
        self.assertNotIn("delta_fen", p["samples"][0])
        self.assertEqual(p["samples"][0]["after"], "not_seen")

    def test_recovery_missing_on_previous_side(self):
        self.a.pop()
        self.b.pop()
        self.assertEqual(self.report()["held"], {"previous_unconfirmed": 1})
        self.assertIsNone(self.panel()["floor"])

    def test_no_data(self):
        self.c, self.d = [], []
        self.assertEqual(self.panel()["directions"], {})
        self.assertEqual(self.report()["counts"]["current"], 0)

    def test_authorization_or_member_gap(self):
        self.d[0]["permission"] = "unknown"
        self.d[1]["member"] = "club"
        self.assertEqual(self.panel()["paired"], 1)
        self.assertEqual(self.panel()["samples"][1]["after"], "conditional")

    def test_stock_conflict_not_zero(self):
        self.c[0]["samples"][0]["stock"] = "out_of_stock"
        p = self.panel()
        self.assertEqual(p["samples"][0]["after"], "stock_not_confirmed")
        self.assertIsNone(p["floor"])

    def test_changed_shipping(self):
        self.d[0]["shipping_fen"] = 1000
        self.assertEqual(self.panel()["samples"][0]["held"], ["terms_changed"])

    def test_changed_terms_source(self):
        self.d[0]["condition_source"] = "terms"
        self.assertIn("terms_changed", self.panel()["samples"][0]["held"])

    def test_source_mix_no_floor(self):
        self.b[0]["condition_source"] = self.d[0]["condition_source"] = "checkout"
        self.assertEqual(self.panel()["paired"], 3)
        self.assertEqual(self.panel()["hold"], "mixed_conditions_source")

    def test_intervening_dispute(self):
        gap, review = verified(self.w[:1], [9000], "03", "03")
        review[0]["approved"] = False
        self.c.extend(gap)
        self.d.extend(review)
        self.assertEqual(self.panel()["samples"][0]["held"], ["interrupted"])

    def test_intervening_change_in_shipping(self):
        gap, review = verified(self.w[:1], [9000], "03", "03")
        review[0]["shipping_fen"] = 300
        self.c.extend(gap)
        self.d.extend(review)
        self.assertEqual(self.report()["held"], {"interrupted": 1})

    def test_latest_only_order_invariant(self):
        c, d = verified(self.w[:1], [18000], "03", "02")
        self.c.extend(c)
        self.d.extend(d)
        result = self.report()
        self.c.reverse()
        self.d.reverse()
        self.assertEqual(result, self.report())
        self.assertEqual(self.panel()["samples"][0]["current_fen"], 10500)

    def test_pending_later_observation(self):
        later, _ = verified(self.w[:1], [100], "03", "13")
        self.c.extend(later)
        self.assertEqual(self.panel()["paired"], 2)
        self.assertEqual(self.panel()["samples"][0]["after"], "pending_review")

    def test_attempted_late_approval(self):
        self.b[0]["checked_at"] = CUT
        with self.assertRaises(ValueError):
            self.report()

    def test_shop_substitution(self):
        self.d[0]["product"]["shop"] = "其他商家"
        with self.assertRaises(ValueError):
            self.report()

    def test_no_reused_evidence(self):
        self.c[0]["evidence"] = self.d[0]["evidence"] = self.a[0]["evidence"]
        with self.assertRaises(ValueError):
            self.report()

    def test_equivalent_timezones(self):
        self.assertEqual(self.report("2026-01-03T00:00:00Z"), self.report())

    def test_overseas_out_of_scope(self):
        self.w[0]["edition"] = "overseas"
        self.a, self.b = verified(self.w, [12000] * 3)
        self.c, self.d = verified(self.w, [15000] * 3, "03")
        result = self.report()
        self.assertEqual(result["counts"]["options"], 2)
        self.assertEqual(result["counts"]["paired"], 2)
        self.assertIn("outside_scope", result["held"])

    def test_cli_private_fields_and_no_overwrite(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "pairs"
            args = ["--boundary", CUT, "--out", str(out)]
            for key, content in [("watchlist", self.w), ("previous", self.a), ("previous-reviews", self.b),
                                 ("current", self.c), ("current-reviews", self.d)]:
                fn = Path(temp) / (key + ".ndjson")
                files.save_lines(fn, content)
                args.extend(["--" + key, str(fn)])
            text = io.StringIO()
            with redirect_stdout(text):
                main(args)
            self.assertEqual(files.read(out / "pairs.json"), self.report())
            self.assertNotIn("demo-1", text.getvalue())
            self.assertNotIn("10500", text.getvalue())
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(args)

    def gap(self, **kwargs):
        event = dict(v=2, practice=True, platform="jd", watch="demo-1", channel="web",
                     observed_at="2026-01-03T11:00:00+08:00", reason="login_required")
        event["product_sha256"] = fingerprint(dict(sorted(self.w[0].items()))) if kwargs.get("watch", "demo-1") else None
        return dict(event, **kwargs)

    def with_gaps(self, *events, previous=()):
        return compare(self.w, self.a, self.b, self.c, self.d, boundary=CUT,
                       previous_gaps=previous, current_gaps=events)["panels"][0]

    def test_later_failure_removes_latest_quote(self):
        result = self.with_gaps(self.gap())
        self.assertEqual(result["samples"][0]["after"], "login_required")
        self.assertIsNone(result["floor"])
        self.assertEqual(result["paired"], 2)

    def test_exact_boundary_and_tie(self):
        gap = self.gap(observed_at=self.c[0]["observed_at"])
        self.assertEqual(self.with_gaps(gap)["paired"], 2)
        self.assertEqual(self.with_gaps(self.gap(observed_at=CUT))["samples"][0]["held"], ["interrupted"])
        with self.assertRaises(ValueError):
            self.with_gaps(previous=[self.gap(observed_at=CUT)])

    def test_current_gap_then_recovery(self):
        gap = self.gap(reason="needs_verification", observed_at="2026-01-03T08:10:00+08:00")
        r = self.with_gaps(gap)["samples"][0]
        self.assertEqual((r["after"], r["held"]), ("included", ["interrupted"]))

    def test_previous_gap_then_fresh_endpoint(self):
        gap = self.gap(observed_at="2026-01-02T08:10:00+08:00")
        self.assertEqual(self.with_gaps(previous=[gap])["paired"], 3)

    def test_previous_failure_hold(self):
        gap = self.gap(reason="out_of_stock", observed_at="2026-01-02T14:10:00+08:00")
        p = self.with_gaps(previous=[gap])
        self.assertEqual(p["samples"][0]["before"], "out_of_stock")
        self.assertIsNone(p["floor"])

    def test_bad_gap_fields(self):
        for change in (dict(v=True), dict(v=1), dict(v=2.0), dict(practice=1), dict(practice=False),
                       dict(product_sha256="0"*64), dict(watch="wrong"), dict(watch="demo-2"),
                       dict(channel="app"), dict(note="example"), dict(reason="probably_ok"),
                       dict(watch=None, reason="price_hidden"), dict(watch=None, reason="out_of_stock"),
                       dict(watch=None, reason="not_found"), dict(reason="unknown_status"),
                       dict(observed_at="2026-01-04T08:00:00+08:00")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.with_gaps(self.gap(**change))

    def test_pause_one_channel_not_entire_platform(self):
        self.w.append(dict(self.w[0], watch="d1-extra", item_id="x1", channel="app"))
        self.w.append(dict(self.w[0], watch="d2-extra", item_id="x2", channel="web"))
        self.a, self.b = verified(self.w, [12000] * 5)
        self.c, self.d = verified(self.w, [13000] * 5, "03")
        gap = self.gap(watch=None, reason="blocked")
        p = self.with_gaps(gap)
        self.assertEqual([r["watch"] for r in p["samples"] if r["held"]], ["d2-extra", "demo-1"])
        self.assertIsNone(p["floor"])

    def test_queue_separates_blocked_and_deferred(self):
        from newswire.price_rounds import plan
        result, queue = plan(self.w, self.a, self.b, boundary=CUT, current=self.c[:1],
                             current_reviews=self.d[:1], current_gaps=[self.gap()],
                             as_of="2026-01-03T12:00:00+08:00")
        self.assertEqual(result["paused"], {"demo-1": "login_required"})
        self.assertEqual(result["counts"]["current"], 0)
        self.assertEqual(result["counts"]["paused"], 1)
        self.assertEqual(result["counts"]["expanded"], 1)
        self.assertEqual([i["watch"] for i in queue], ["demo-2", "demo-3"])

    def test_rollover_history_gap(self):
        from newswire.price_rounds import plan
        events = [self.gap(observed_at="2026-01-02T21:00:00+08:00", reason="blocked")]
        result, first = plan(self.w, self.a, self.b, boundary=CUT, previous_gaps=events)
        self.assertEqual(result["previous_gaps"], {"demo-1": "blocked"})
        self.assertIn("demo-1", [r["watch"] for r in first])
        with self.assertRaises(ValueError):
            plan(self.w, self.a, self.b, boundary=CUT, current_gaps=[self.gap()])

    def test_mixed_v1_duplicate_unbound_receipt(self):
        self.w[1]["platform"] = "jd"
        self.a, self.b = verified(self.w, [10000, 20000, 22000])
        self.c, self.d = verified(self.w, [11000, 11000, 22000], "03")
        for idx, (via, permission) in enumerate([("manual", "manual"), ("visible", "page_authorized")]):
            self.c[idx].pop("product")
            self.c[idx].update(v=1, via=via)
            self.d[idx]["permission"] = permission
        self.assertEqual(self.panel()["paired"], 1)
        self.assertEqual(self.panel()["samples"][0]["after"], "unbound_pair_collision")
        self.assertIsNone(self.panel()["floor"])

    def test_altered_ids_no_order_effect(self):
        bad = dict(self.a[0], samples=[], evidence="")
        self.a.append(bad)
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.report()
            self.a.reverse()

    def test_same_instant_disagrees_even_if_end_times_differ(self):
        extra, reviews = verified(self.w[:1], [30000], "03")
        extra[0]["evidence"] = reviews[0]["evidence"] = "demo-error-time"
        extra[0]["observed_at"] = extra[0]["samples"][1]["at"] = "2026-01-03T01:10:02Z"
        self.c.extend(extra)
        self.d.extend(reviews)
        self.assertEqual(self.panel()["samples"][0]["after"], "sample_time_conflict")
        self.assertIsNone(self.panel()["floor"])

    def test_gap_inside_double_read(self):
        gap = self.gap(observed_at="2026-01-02T09:10:00.500+08:00", reason="out_of_stock")
        p = self.with_gaps(previous=[gap])
        self.assertEqual(p["samples"][0]["before"], "out_of_stock")
        self.assertIsNone(p["floor"])
        from newswire.price_rounds import plan
        for sec in ("00", "00.500", "01"):
            gap = self.gap(observed_at=f"2026-01-03T09:10:{sec}+08:00")
            result, queue = plan(self.w, self.a, self.b, boundary=CUT, current=self.c,
                                 current_reviews=self.d, current_gaps=[gap],
                                 as_of="2026-01-03T12:00:00+08:00")
            self.assertEqual(result["paused"], {"demo-1": "login_required"})
            self.assertEqual(result["counts"]["current"], 2)
            self.assertFalse(queue)

    def test_gap_product_changed_keep_watch(self):
        event = self.gap()
        self.w[0]["sku_id"] = "different"
        self.a, self.b = verified(self.w, [10000, 11000, 12000])
        self.c, self.d = verified(self.w, [16000, 18000, 19000], "03")
        with self.assertRaises(ValueError):
            self.with_gaps(event)

    def test_practice_channel_cannot_suspend_own_checks(self):
        with self.assertRaises(ValueError):
            self.with_gaps(self.gap(watch=None, practice=False))
        with self.assertRaises(ValueError):
            self.with_gaps(self.gap(watch=None, product_sha256="1"*64))

    def test_broad_and_narrow_latest_event_order(self):
        a = self.gap(observed_at="2026-01-03T10:00:00+08:00", watch=None)
        b = self.gap(reason="out_of_stock")
        self.assertEqual(self.with_gaps(a, b), self.with_gaps(b, a))
        self.assertEqual(self.with_gaps(a, b)["samples"][0]["after"], "out_of_stock")

    def test_long_overlapping_pairs_even_with_duplicate_early_disagreement(self):
        for duplicates in (1, 2):
            self.c, self.d = verified(self.w, [17500, 18000, 20000], "03")
            outer = self.c[0]
            outer["observed_at"] = outer["samples"][1]["at"] = "2026-01-03T09:10:10+08:00"
            for j in range(duplicates):
                extra, reviews = verified(self.w[:1], [9100], "03")
                extra[0]["samples"][0]["at"] = f"2026-01-03T09:10:0{j+1}+08:00"
                extra[0]["observed_at"] = extra[0]["samples"][1]["at"] = "2026-01-03T09:10:08+08:00"
                extra[0]["evidence"] = reviews[0]["evidence"] = f"demo-second-{j}"
                self.c.extend(extra)
                self.d.extend(reviews)
            self.assertEqual(self.panel()["samples"][0]["after"], "sample_time_conflict")
            self.assertIsNone(self.panel()["floor"])

    def test_no_promo_as_ordinary_quote(self):
        self.d[0].update(starts_at="2026-01-03T09:00:00+08:00",
                         ends_at="2026-01-05T09:00:00+08:00")
        self.assertEqual(self.panel()["samples"][0]["after"], "campaign")
        self.assertIsNone(self.panel()["floor"])

    def test_mixed_board_retains_shops_only(self):
        from newswire import witness
        self.d[0]["condition_source"] = "checkout"
        group = witness.board(self.c, self.d, self.w, cutoff="2026-01-04T08:00:00+08:00")["groups"][0]
        self.assertEqual(group["covered"], 3)
        self.assertIsNone(group["minimum_fen"])
        self.assertEqual(group["variants"][0]["hold"], "mixed_conditions_source")
        self.assertEqual(group["minima_fen"], {})

    def test_pin_full_watchlist(self):
        from newswire.price_rounds import plan
        from newswire.retail_pairs import check_plan
        p, _ = plan(self.w, self.a, self.b, boundary=CUT)
        check_plan(self.report(), p)
        for wrong in (None, dict(p, watchlist_sha256="old"), dict(p, practice=False),
                      dict(p, boundary="yesterday")):
            with self.assertRaises(ValueError):
                check_plan(self.report(), wrong)
        self.w.pop()
        for items in (self.a, self.b, self.c, self.d):
            items.pop()
        with self.assertRaises(ValueError):
            check_plan(self.report(), p)
