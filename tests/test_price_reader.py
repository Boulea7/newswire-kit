import unittest
from newswire import price_reader as reader

URL = "https://rmperday.com/deals?category=gpu&kw=RTX+5070&sort=updated"
STAMP = "2026-12-30T02:30:00+08:00"
PREV = "2026-12-29T19:17:00+08:00"


def record(key, stamp=STAMP, price=150000, link=None, hold=(), shop=None):
    return dict(shop=shop or f"Test {key}", title="示例 RTX 5070 显卡 12GB", spec="",
                platform="tb", observed=stamp, price_fen=price, hold=list(hold),
                link_fingerprint=link or f"a{key}")


def pages(*rows, stamp=STAMP):
    return [dict(url=URL, cutoff=stamp[:10]+"T22:00:00+08:00", received=stamp,
                 available=stamp, cards=list(rows))]


class Reader(unittest.TestCase):
    def test_channels_skip_unrelated_product_and_other_date(self):
        kettle = dict(record(1), platform="pdd", title="WP980PRO 即热电热水瓶")
        mixed = dict(record(2, hold=["price_type"]), platform="pdd", title="1T/2T 固态硬盘")
        old = dict(record(3, PREV, hold=["different_day"]), platform="jd")
        data = pages(kettle, mixed, old, record(4), record(4))
        report, refs = reader.channels(data)
        pdd, jd, tb, dy = (report["platforms"][k] for k in ("pdd", "jd", "tb", "dy"))
        self.assertEqual((pdd["same_date"], pdd["page_ok"], pdd["part_match"]), (2, 1, 0))
        self.assertEqual(jd["by_state"], {"other_date": 1})
        self.assertTrue(jd["entry_supported"])
        self.assertFalse(dy["entry_supported"])
        self.assertEqual((tb["distinct"], tb["selected"]), (1, 1))
        self.assertEqual(refs["pdd"]["part_blocked"], [(0, 0)])
        self.assertEqual(reader.build(data, reason="pdd/part_blocked")["refs"], [(0, 0)])
        self.assertEqual(reader.build(data, reason="dy/selected")["total"], 0)
        for query in ("pdd/", "pdd/part_blocked/x", "bogus/selected"):
            with self.assertRaises(ValueError):
                reader.build(data, reason=query)

    def test_channels_count_whole_paused_group_without_using_quote(self):
        data = pages(record(1, price=8888800),
                     dict(record(2, price=130000), title="示例白色款 RTX 5070 12GB 独立显卡"))
        info, groups = reader.channels(data)
        rows = info["platforms"]["tb"]
        self.assertEqual((rows["part_match"], rows["ordinary"], rows["selected"]), (2, 0, 0))
        self.assertEqual(groups["tb"]["paused"], [(0, 0), (0, 1)])
        self.assertEqual(info["verified_checkout"], 0)

    def test_skip_previous_or_current_abnormal_display(self):
        for old_price, price, side in ((8888800, 150000, "previous"), (150000, 8888800, "current")):
            prior = pages(record(1, PREV, price=old_price), stamp=PREV)
            data = pages(record(1, price=price))
            out = reader.build(data, [(0, 0)], prior)
            self.assertEqual(out["repeat"]["counts"], dict(description_repeated=1,
                             same_link=1, amount_withheld=1))
            match = out["observations"][0]["repeat_description"]
            self.assertIn("repeated_digits", match["withheld"][side])
            self.assertNotIn("display_fen", match)
            self.assertNotIn("same_amount", match)
            self.assertEqual(reader.build(data, previous=prior, reason="repeat_description")["total"], 1)

    def test_compare_requires_model_check_and_ordinary_terms(self):
        row = dict(record(1), title="百补 RTX 5070 12GB 显卡")
        old = pages(dict(row, observed=PREV), stamp=PREV)
        data = pages(row)
        for case in (old, data):
            out = reader.build(data, [(0, 0)], old)
            match = out["observations"][0]["repeat_description"]
            self.assertNotIn("display_fen", match)
            self.assertNotIn("same_amount", match)
            self.assertIn("promotion_terms", match["withheld"]["current"])
            self.assertIn("promotion_terms", match["withheld"]["previous"])
            case[0]["url"] = case[0]["url"].replace("5070", "5090")
            mismatch = reader.build(data, [(0, 0)], old)["observations"][0]["repeat_description"]
            self.assertNotIn("display_fen", mismatch)
            self.assertNotIn("same_amount", mismatch)
            side = "previous" if case is old else "current"
            self.assertNotIn("promotion_terms", mismatch["withheld"][side])
            self.assertTrue(mismatch["withheld"][side])
            case[0]["url"] = URL

    def test_ordinary_cautions_follow_copies_and_limit(self):
        records = [record(0), record(1)] + [dict(record(n), title=f"甲{n} RTX 5070 显卡 12GB")
                                            for n in range(2, 5)]
        group = pages(*records)
        first = reader.build(group)
        self.assertEqual(first["filters"]["candidate"], 5)
        self.assertEqual(first["filters"]["syndicated_description"], 2)
        self.assertEqual(len(first["first"]), 2)
        repeated = reader.build(group + group, [(0, 0), (1, 1)])
        for item in repeated["observations"]:
            self.assertEqual(item["warnings"], ["syndicated_description"])
            self.assertFalse(item["issues"])
        cpu = pages(*[dict(record(n), title=f"锐龙 9600X 演示{n} CPU 处理器") for n in range(4)])
        cpu[0]["url"] = URL.replace("gpu", "cpu").replace("RTX+5070", "9600X")
        self.assertEqual(reader.build(cpu, reason="package_missing")["total"], 4)
        obs = reader.build(cpu, [(0, 3)])["observations"][0]
        self.assertEqual(obs["warnings"], ["package_missing"])
        self.assertFalse(obs["issues"])

    def test_single_store_cautions_on_both_sides(self):
        prior = pages(record(1, PREV), stamp=PREV)
        out = reader.build(pages(record(1)), [(0, 0)], prior)["observations"][0]
        self.assertEqual(out["warnings"], ["single_seller"])
        self.assertEqual(out["repeat_description"]["previous_warnings"], ["single_seller"])
        self.assertTrue(out["repeat_description"]["same_amount"])

    def test_minimal_and_continuation(self):
        data = pages(*(record(i) for i in range(12)))
        out = reader.build(data)
        self.assertEqual(out["filters"]["candidate"], 12)
        self.assertEqual(len(out["first"]), 1)  # All twelve stores share the same wording.
        self.assertEqual(out["verified_checkout"], 0)
        self.assertNotIn("Test ", str(out))
        first = reader.build(data, reason="tb")
        second = reader.build(data, reason="tb", skip=8)
        self.assertEqual(first["total"], 12)
        self.assertEqual(first["refs"]+second["refs"], [(0, i) for i in range(12)])
        self.assertEqual(reader.build(data, reason="pdd")["total"], 0)

    def test_initial_refs_and_drilldown_keep_risk_decisions(self):
        bad = record(1, price=8888800)
        offer = dict(record(2), title="百补 RTX 5070 12GB 显卡")
        other = dict(record(3), title="示例 RTX 5070 显卡 16GB")
        more = dict(record(4), title="索泰 RTX 5070 12GB 游戏卡")
        data = pages(bad, offer, other, more)
        self.assertEqual(reader.build(data)["first"], [[0, 2]])
        for key, expected in (("paused", 0), ("conditional", 1), ("candidate", 2), ("second_look", 3)):
            self.assertEqual(reader.build(data, reason=key)["refs"], [(0, expected)])
        out = reader.build(data, [(0, 0), (0, 1), (0, 3)])
        self.assertEqual([x["review"] for x in out["observations"]], ["paused", "conditional", "second_look"])
        self.assertIn("repeated_digits", out["observations"][0]["issues"])
        self.assertIn("promotion_terms", out["observations"][1]["issues"])
        self.assertIn("no_type_cue", out["observations"][2]["issues"])
        self.assertEqual(out["publishable_prices"], 0)

    def test_every_occurrence_is_marked(self):
        data = pages(record(1, price=8888800))
        out = reader.build(data + data, [(1, 0)])
        self.assertEqual(out["observations"][0]["review"], "paused")
        self.assertEqual(reader.build(data + data, reason="paused")["refs"], [(0, 0)])

    def test_adjacent_hours_stay_held(self):
        rows = pages(record(1, "2026-12-29T22:00:00+08:00", hold=["different_day"]),
                     record(2, "2026-12-29T21:59:00+08:00", hold=["different_day"]),
                     record(3, "2026-12-30T00:00:00+08:00"), record(4, hold=["future"]))
        out = reader.build(rows)
        self.assertEqual(out["bands"], {"today": 1, "previous_day_22_24": 1, "earlier": 1,
                                        "time_or_identity_conflict": 1})
        self.assertEqual(out["filters"]["candidate"], 1)
        self.assertEqual(reader.build(rows, reason="previous_day_22_24")["refs"], [(0, 0)])
        self.assertIn("different_day", reader.build(rows, [(0,0)])["observations"][0]["issues"])

    def test_same_title_new_link_not_same_sku(self):
        prior = pages(*(record(k, PREV) for k in range(4)), stamp=PREV)
        current = pages(record(0, link="new"), record(1, price=125000), record(2, hold=["stale"]))
        out = reader.build(current, [(0, 0), (0, 2)], prior)
        self.assertEqual(out["repeat"]["counts"], dict(not_seen=1, now_held=1, description_repeated=2,
                         same_amount=1, different_amount=1, same_link=1, different_link=1))
        first, second = out["observations"]
        self.assertTrue(first["repeat_description"]["same_amount"])
        self.assertFalse(first["repeat_description"]["same_link"])
        self.assertNotIn("repeat_description", second)
        self.assertNotIn("sku", first)
        self.assertNotIn("fingerprint", str(out))
        self.assertEqual(out["verified_checkout"], 0)

    def test_no_forward_or_skipped_date(self):
        current = pages(record(0))
        for other in (STAMP, "2026-12-28T02:01:00+08:00", "2026-12-31T02:01:00+08:00"):
            with self.assertRaises(ValueError):
                reader.build(current, previous=pages(record(0, other), stamp=other))

    def test_individual_conflict_amount_never_chosen(self):
        rows = pages(record(1), record(1, price=139900))
        out = reader.build(rows, [(0, 1), (0, 0)])
        self.assertEqual([q["display_fen"] for q in out["observations"]], [139900, 150000])
        for item in out["observations"]:
            self.assertIn("conflict", item["issues"])
            self.assertEqual(item["occurrences"], 2)
        self.assertFalse(reader.build(rows)["first"])

    def test_literal_field_boundaries(self):
        for value in ("store@invalid.example", "<code>", "https://example.org", "store\u202e"):
            item = reader.build(pages(record(0,shop=value)), [(0,0)])["observations"][0]
            self.assertIsNone(item["literal_fields"])
            self.assertIn("literal_withheld", item["issues"])
        item = reader.build(pages(record(0, shop="演示旗舰店")), [(0,0)])["observations"][0]
        self.assertEqual(item["literal_fields"]["shop"], "演示旗舰店")
        self.assertEqual(item["source"], URL)

    def test_hidden_variant_and_nonstandard_price(self):
        row = record(0, hold=["variant_not_visible", "price_type", "store_missing"])
        row["spec"] = "hidden value"
        item = reader.build(pages(row), [(0,0)])["observations"][0]
        self.assertEqual(set(item["literal_fields"]), {"title"})
        self.assertEqual(item["other_price_fen"], 150000)
        self.assertNotIn("display_fen", item)
        self.assertNotIn("hidden value", str(item))
        self.assertIn("variant_not_visible", item["issues"])

    def test_two_date_capture_rejected_for_comparison(self):
        p = pages(record(0))
        p[0]["cutoff"] = "2026-12-31T00:05:00+08:00"
        with self.assertRaises(ValueError):
            reader.build(p, previous=pages(record(0, PREV), stamp=PREV))

    def test_malformed_selection(self):
        self.assertEqual(reader.parse_ref("10:2"), (10,2))
        for value in ("-1:0", "01:0", "1:1:1", "A", "00", "1.2", " 1:2"):
            with self.assertRaises(ValueError):
                reader.parse_ref(value)
        for refs in ([(-1,0)], [(0,0)]*2, [(0, i) for i in range(9)], [(0, 1)]):
            with self.assertRaises(ValueError):
                reader.build(pages(record(0)), refs)
        with self.assertRaises(ValueError):
            reader.build(pages(record(0)), reason="unknown_filter")
        with self.assertRaises(ValueError):
            reader.build(pages(record(0)), skip=2)
