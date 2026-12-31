import unittest

from newswire import part_queue, price_screen

TIME = "2026-11-02T03:16:00+08:00"


def card(n, price, *, title=None, shop=None, market="tb", held=False):
    return dict(shop=shop or f"store{n}", title=title or f"测试卡{n}款 RTX 5070 12GB 独立显卡",
                spec="", platform=market, price_fen=price, observed=TIME,
                hold=["stale"] if held else [], link_fingerprint=f"f{n}")


def batch(*items, category="gpu", query="RTX+5070"):
    return [dict(url=f"https://rmperday.com/deals?category={category}&kw={query}&sort=updated",
                 cutoff="2026-11-02T22:00:00+08:00", received=TIME, available=TIME, cards=list(items))]


class Screen(unittest.TestCase):
    def test_negative_words_do_not_identify_pack_or_drive_length(self):
        for text in ("非盒装", "不是原盒", "无原包", "非散片", "散装除外", "盒装 非散片", "NOT TRAY",
                     "非原厂盒装", "非原厂 盒装", "UNBOXED"):
            self.assertEqual(price_screen.details("cpu", "9600X " + text), ("", {"package_ambiguous"}), text)
        for text in ("非2280", "2230 除外", "不支持 2242", "2280 非2230", "不支持 M.2 2280", "非M2-2280"):
            self.assertEqual(price_screen.details("ssd", "SN7100 " + text), ("", {"form_ambiguous"}), text)
        self.assertEqual(price_screen.details("cpu", "无核显 盒装"), ("box", set()))
        self.assertEqual(price_screen.details("cpu", "散片"), ("tray", set()))
        self.assertEqual(price_screen.details("ssd", "2280"), ("2280", set()))
        items = batch(card(1, 65000, title="锐龙 9600X 非盒装处理器"), category="cpu", query="9600X")
        self.assertEqual(price_screen.screen(items, "package_ambiguous")["pause"], 1)

    def test_round_number_and_seller_not_three_votes(self):
        items = batch(*(card(i, 8888800, shop="One") for i in range(3)))
        r = price_screen.screen(items, "pause")
        self.assertEqual(r["signals"], {"flat_seller": 3, "repeated_digits": 3, "single_seller": 3})
        self.assertEqual(r["pause"], 3)
        self.assertEqual(r["one_seller_groups"], 1)
        self.assertEqual(r["total"], 3)
        self.assertNotIn("88888", str(r))
        self.assertNotIn("One", str(r))
        self.assertEqual(r["publishable_prices"], 0)
        self.assertEqual(r["verified_checkout"], 0)

    def test_entire_stratum_not_just_cheapest(self):
        r = price_screen.screen(batch(card(1, 100000), card(2, 150000), card(3, 200000)), "wide_spread")
        self.assertEqual(r["total"], 3)
        self.assertEqual({v["ref"] for v in r["rows"]}, {"0:0", "0:1", "0:2"})
        self.assertEqual(r["signals"], {"wide_spread": 3})

    def test_platform_and_capacity_do_not_leak(self):
        r = price_screen.screen(batch(
            card(1, 98000), card(2, 399800, market="jd"),
            card(3, 399800, title="示例 RTX 5070 16GB 游戏显卡")))
        self.assertEqual(r["groups"], 3)
        self.assertEqual(r["pause"], 0)
        self.assertEqual(r["by_platform"], {"jd": 1, "tb": 2, "pdd": 0, "dy": 0})

    def test_cpu_and_packaging(self):
        items = batch(card(1, 65000, title="锐龙 9600X 散片处理器"),
                      card(2, 172000, title="锐龙 9600X 盒装处理器", shop="天猫国际"),
                      card(3, 183000, title="锐龙 9600X 处理器", shop="散片盒装直营"),
                      category="cpu", query="9600X")
        r = price_screen.screen(items, "import_terms")
        self.assertEqual(r["groups"], 3)
        self.assertEqual(r["signals"]["package_missing"], 1)
        self.assertEqual(r["rows"][0]["ref"], "0:1")
        self.assertEqual(r["pause"], 0)

    def test_drive_length_is_not_a_capacity(self):
        items = batch(card(1, 32000, title="甲 SN7100 2230 2TB 固态硬盘"),
                      card(2, 89000, title="乙 SN7100 2280 2TB 固态硬盘"),
                      card(3, 96000, title="丙 SN7100 2TB 固态硬盘", shop="2280 专营"),
                      category="ssd", query="SN7100")
        r = price_screen.screen(items, "form_missing")
        self.assertEqual((r["pause"], r["groups"], r["total"]), (0, 3, 1))
        self.assertEqual(r["rows"][0]["ref"], "0:2")
        self.assertEqual(price_screen.details("ssd", "2230 2280 适用")[1], {"format_conflict"})

    def test_holds_and_link_conflicts_are_preserved(self):
        c = card(0, 192000)
        d = card(0, 232000)
        r = price_screen.screen(batch(c, d, card(1, 20000, held=True)))
        self.assertEqual(r["candidates"], 0)
        self.assertEqual(r["groups"], 0)
        self.assertEqual(r["verified_checkout"], 0)

    def test_no_reader_limit_leakage_and_pagination(self):
        items = batch(*(card(i, 126000 if i < 21 else 400000) for i in range(22)))
        self.assertEqual(len(part_queue.shortlist(items, limit=2)["picks"]["RTX5070"]), 2)
        with self.assertRaises(ValueError):
            part_queue.shortlist(items, limit=None)
        report = price_screen.screen(items, "pause", offset=16)
        self.assertEqual(report["total"], 22)
        self.assertEqual(len(report["rows"]), 6)
        self.assertEqual(report["rows"][-1]["ref"], "0:21")
        with self.assertRaises(ValueError):
            price_screen.screen(items, offset=8)
        with self.assertRaises(ValueError):
            price_screen.screen(items, "bad")

    def test_repeat_description_does_not_claim_common_sku(self):
        title = "示例 RTX 5070 12GB 游戏显卡"
        r = price_screen.screen(batch(card(1, 162500, title=title), card(2, 162500, title=title)))
        self.assertEqual(r["signals"], {"syndicated_description": 2})
        self.assertEqual(r["pause"], 0)
        self.assertNotIn("rows", r)
        self.assertEqual(r["other_review"], 2)

    def test_routing_separates_conditional_prices_before_spread(self):
        items = batch(card(1, 40000), card(2, 10000, shop="跨境直营"),
                      card(3, 8000, title="百补 RTX 5070 12G 显卡"),
                      card(4, 6000, title="RTX 5070 12G 雪狼黑狼显卡"),
                      card(5, 140000, title="RTX 5070 12G 显卡+主板"))
        result = price_screen.screen(items, "all")
        self.assertEqual((result["pause"], result["groups"]), (0, 5))
        for reason in price_screen.CONDITIONS:
            self.assertEqual(result["signals"][reason], 1)

    def test_alias_is_not_a_license_to_remove_other_separators(self):
        items = batch(card(0, 41000, title="Intel/英特尔 265K 盒装CPU"),
                      card(1, 41000, title="英特尔/Intel 265K 盒装/散片 CPU"),
                      card(2, 41000, title="Intel/英特尔 265K 盒装CPU", held=True),
                      card(3, 41000, title="Intel/AMD 265K 盒装CPU"),
                      category="cpu", query="265K")
        pool = part_queue.review_pool(items)
        self.assertEqual(price_screen.second_look(items, pool["held"]),
                         [dict(ref=[0, 0], reason="brand_alias")])
        self.assertEqual(pool["candidates"], 0)

    def test_manual_board_cues_do_not_clear_accessories_or_ambiguous_cards(self):
        items = batch(*(card(i, 50000, title=t) for i, t in enumerate([
            "华硕 RTX 5070 12G 三风扇", "微星 RTX 5070 12GB 游戏卡",
            "微星 RTX 5070 12G 游戏卡挡板", "微星 RTX 5070 12G/16G 游戏卡",
            "RTX 5070 12GB 三风扇", "微星 RTX 5070 12G 百补游戏卡",
            "微星 RTX 5070 12G 三风扇散热器"])))
        pool = part_queue.review_pool(items)
        self.assertEqual(price_screen.second_look(items, pool["held"]),
                         [dict(ref=[0, j], reason="board_cue") for j in [0, 1]])
        self.assertEqual(pool["candidates"], 0)
