"""Synthetic sweeps only. No live marketplace access."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_public_prices as capture
from test_price_reader import pages, record
from newswire import price_refresh as pr, public_prices as pp


def stamp(hour, minute=0):
    return f"2026-12-30T{hour:02d}:{minute:02d}:00+08:00"


def sample(hour, price=152000, **kw):
    return dict(record(1, stamp(hour), price), title_parameters=[], **kw)


def sweep(hour, *rows, depth=2, incomplete=False):
    data = pages(*rows, stamp=stamp(hour, 7))
    meta = dict(created=stamp(hour, 6), finished=stamp(hour, 8), cutoff=data[0]["cutoff"],
                depth=depth, group="pilot", platform="all")
    return pr.index(data, {"q": [(0, incomplete)]}, meta)


def states(*rounds):
    return [p["states"] for p in pr.track(rounds)["pairs"]]


class Refresh(unittest.TestCase):
    def test_refresh_is_not_a_sale_or_price_change(self):
        r = sample(1)
        old = sweep(1, r, incomplete=True)
        new = sweep(2, dict(r, observed=stamp(2), link_fingerprint="another"))
        report = pr.track([old, new])
        self.assertEqual(report["publishable_prices"], 0)
        self.assertEqual(report["rounds"][0]["page_cap_queries"], 1)
        self.assertEqual(report["pairs"][0]["link_changes"], {"refreshed": 1})
        self.assertEqual(states(old, new, sweep(3, dict(r, observed=stamp(2)))),
                         [{"refreshed": 1}, {"repeat": 1}])
        item = pr.track([old, new], "refreshed")["rows"][0]
        self.assertTrue(item["changed_link"])
        for side in ("old", "new"):
            self.assertEqual(item[side]["warnings"], ["single_seller"])
        for word in ("152000", "Test ", "another", "5070", "http"):
            self.assertNotIn(word, str(report)+str(item))

    def test_missing_breaks_chain_and_return_needs_another_round(self):
        a, b, c = sample(1), sample(3, 150000), sample(4, 130000)
        self.assertEqual(states(sweep(1, a), sweep(2), sweep(3, b), sweep(4, c)),
                         [{"absent": 1}, {"returned": 1}, {"different": 1}])
        self.assertEqual(states(sweep(1, a), sweep(2, dict(a, platform="pdd"))),
                         [{"absent": 1, "new": 1}])
        self.assertEqual(states(sweep(1), sweep(2)), [{}])

    def test_high_watermark_and_conflict(self):
        inputs = [(2, 150000), (2, 130000), (1, 140000), (1, 141000), (2, 139000),
                  (4, 139000), (8, 137000)]
        data = [sweep(n, sample(h, f)) for n, (h, f) in enumerate(inputs, 2)]
        self.assertEqual(states(*data), [{"clock_conflict": 1}, {"clock_back": 1}, {"clock_back": 1},
                                         {"unresolved": 1}, {"unresolved": 1}, {"different": 1}])
        self.assertEqual(states(data[0], data[1], sweep(4, sample(4))), [
            {"clock_conflict": 1}, {"unresolved": 1}])

    def test_same_minute_dispute_survives_gaps_and_changed_parameters(self):
        a = sample(1)
        b = dict(sample(1, 130000), title_parameters=["changed"])
        c = dict(b, observed=stamp(4), price_fen=135000)
        self.assertEqual(states(sweep(1, a), sweep(2), sweep(3, b), sweep(4, c)),
                         [{"absent": 1}, {"returned": 1}, {"unresolved": 1}])
        self.assertEqual(states(sweep(1, a), sweep(2, b), sweep(4, c)),
                         [{"parameters_changed": 1}, {"unresolved": 1}])

    def test_future_time_never_sets_a_baseline(self):
        future = dict(sample(20), hold=["future"])
        self.assertEqual(states(sweep(1, future), sweep(2, sample(2)), sweep(3, sample(3))),
                         [{"cleared": 1}, {"refreshed": 1}])

    def test_comparison_denominator_excludes_one_sided_and_blocked(self):
        a = dict(sample(1), shop="B", hold=["price_type"], link_fingerprint="b")
        b = dict(a, shop="C", link_fingerprint="c")
        pair = pr.track([sweep(1, a, sample(1)), sweep(2, b, sample(2))])["pairs"][0]
        self.assertEqual((pair["union"], pair["compared"]), (3, 1))

    def test_forward_clock_may_still_precede_prior_fetch(self):
        new = dict(sample(1, 130000), observed=stamp(1, 1))
        result = pr.track([sweep(1, sample(1)), sweep(2, new)])
        self.assertEqual(result["pairs"][0]["not_after_prior_end"], {"different": 1})

    def test_endpoint_equality_does_not_hide_intermediate_changes(self):
        data = [sweep(h, sample(h, p)) for h, p in enumerate([140000, 135000, 140000, 280000], 1)]
        self.assertEqual(states(*data), [{"different": 1}, {"different": 1}, {"large_difference": 1}])

    def test_parameters_are_checked_for_every_appearance(self):
        a = dict(sample(1), title_parameters=["标题参数：版本一"])
        b = dict(sample(2), title_parameters=["标题参数：版本二"])
        self.assertEqual(states(sweep(1, a), sweep(2, b)), [{"parameters_changed": 1}])
        changed = sweep(2, b, dict(b, title_parameters=[]))
        self.assertEqual(states(sweep(1, a), changed), [{"became_held": 1}])
        reasons = pr.track([sweep(1, a), changed], "became_held")["rows"][0]["new"]["errors"]
        self.assertIn("conflicting_parameters", reasons)

    def test_no_change_from_held_or_promotional_rows(self):
        low = dict(sample(3), hold=["price_type"])
        promo = dict(sample(2), title="百补 RTX 5070 12GB 显卡")
        a = sweep(1, sample(1))
        b = sweep(2, sample(2, 8888800), promo)
        c = sweep(3, low)
        self.assertEqual(states(a, b, c, sweep(4, sample(4))),
                         [{"became_held": 1, "new": 1}, {"held_both": 1, "absent": 1}, {"cleared": 1}])
        self.assertEqual(b["summary"]["eligible"], 0)

    def test_filter_paging_and_unselected_shops(self):
        data = [sweep(hour, *(dict(record(k, stamp(hour)), title_parameters=[]) for k in range(11)))
                for hour in (1, 2)]
        self.assertEqual(pr.track(data, "refreshed", 8, "tb")["total"], 11)
        self.assertEqual(len(pr.track(data, "refreshed", 8, "tb")["rows"]), 3)
        self.assertEqual(pr.track(data, "refreshed", platform="jd")["total"], 0)
        for reason, offset in ((None, 1), ("wrong", 0), ("absent", -1)):
            with self.assertRaises(ValueError):
                pr.track(data, reason, offset)

    def test_require_order_scope_and_beijing_date_even_on_empty_runs(self):
        a, b = sweep(1), sweep(2)
        for data in ([a], [a, a], [b, a], [a, sweep(2, depth=1)], [a, dict(b, start=a["end"])],
                     [a, dict(b, start=b["start"]+timedelta(days=1))]):
            with self.assertRaises(ValueError):
                pr.track(data)
        meta = dict(created=stamp(1).replace("30T", "29T"), finished=stamp(2), cutoff=stamp(22))
        with self.assertRaises(ValueError):
            pr.index(pages(stamp=stamp(1)), {}, meta)

    def test_cli_pins_two_archives_and_rejects_corruption(self):
        with tempfile.TemporaryDirectory() as td:
            args = []
            for n in range(2):
                folder = Path(td) / str(n)
                fake = capture.Capture()
                try:
                    fake.setUp()
                    fake.stamp += timedelta(hours=n)
                    fake.dir = folder
                    pin = fake.take()["sha256"]
                    args += ["--run", str(folder), pin]
                finally:
                    fake.doCleanups()
            with patch.object(pp.quote_http, "_get_checked", side_effect=AssertionError("network")):
                with redirect_stdout(io.StringIO()) as out:
                    pr.main(args)
                self.assertEqual(json.loads(out.getvalue())["pairs"][0]["states"], {"repeat": 2})
                (folder / "01.gz").write_bytes(b"changed")
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    pr.main(args)
