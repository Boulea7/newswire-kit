import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import part_queue as pq
from newswire import public_prices as pp
from newswire import display_cards as dc

STOP = "2026-12-28T22:00:00+08:00"
SEEN = "2026-12-28T04:28:00+08:00"


def card(title, cents=10000, platform="tb", key="a", flags=()):
    return dict(title=title, spec="", shop=key, price_fen=cents, observed=SEEN,
                platform=platform, link_fingerprint=key, hold=list(flags))


def page(rows, q="kw=RTX+5060"):
    return dict(cards=rows, url=dc.BASE + "/deals?" + q, cutoff=STOP)


class Queue(unittest.TestCase):
    def test_moved_beats_recency_without_waiving_holds(self):
        seen = "2026-12-26T03:00:00+08:00"
        now = [card("RTX5060 显卡 8G", 10800, key="a"),
               card("RTX5060 独立显卡 8GB", 11500, key="b"),
               card("RTX5060 8GB 显卡", 1, key="c", flags=["stale"])]
        old = [dict(row, observed=seen, price_fen=10800, hold=[]) for row in now]
        old.append(card("显卡 RTX5060 8GB 全新", key="d"))
        old[-1]["observed"] = seen
        prior = dc.report([dict(page(old), received=seen, available=seen)])
        pages = [dict(page(now), received=SEEN)]
        self.assertEqual(pq.shortlist(pages, 1)["picks"]["RTX5060"][0]["refs"], [[0, 0]])
        q = pq.shortlist(pages, 1, prior)
        self.assertEqual(q["watch_counts"], dict(held=1, changed=1, same=1, absent=1))
        self.assertEqual(q["picks"]["RTX5060"][0]["refs"], [[0, 1]])
        self.assertTrue(q["watch"][1]["picked"])
        self.assertFalse(q["watch"][2]["picked"])
        prior["pages"][0]["available"] = SEEN
        with self.assertRaisesRegex(ValueError, "baseline must precede"):
            pq.shortlist(pages, 1, prior)

    def test_out_of_catalogue_watch_stays_visible_but_separate(self):
        seen = "2026-12-26T03:00:00+08:00"
        old = dict(card("DDR5 16Gx2 C36"), observed=seen)
        prior = dc.report([dict(page([old]), available=seen)])
        new = [dict(page([dict(old, observed=SEEN, price_fen=15000)], "category=memory"), received=SEEN)]
        q = pq.shortlist(new, 1, prior)
        self.assertEqual(q["picks"], {})
        self.assertEqual(q["watch_counts"], {"changed": 1})
        self.assertFalse(q["watch"][0]["picked"])
        prior["rows"][0]["observed"] = SEEN
        with self.assertRaisesRegex(ValueError, "price or time"):
            pq.shortlist(new, 1, prior)

    def test_planned_component_queries(self):
        for kind in ("cpu", "gpu", "ssd"):
            for query in pp.plan(kind, "all"):
                with self.subTest(query=query):
                    item = pq.target(dc.BASE + "/deals?" + query)
                    self.assertIsNotNone(item)
                    self.assertEqual(item[0], kind)
            self.assertEqual(len(set(map(pq.model, pp.SETS[kind]))), len(pp.SETS[kind]))
        for query, title in [
            ("RTX 5090D V2", "华硕显卡 RTX5090 D V2 24GB"),
            ("RX 9070 GRE", "蓝宝石 RX9070GRE 12G 显卡"),
            ("Arc B580", "英特尔 ARC-B580 12GB 显卡"),
            ("250KF Plus", "酷睿 Ultra 5 250KF PLUS 处理器"),
            ("265K", "Intel CPU 265K 盒装"),
        ]:
            with self.subTest(query=query):
                self.assertFalse(pq.checks(pq.model(query), card(title)))

    def test_model_boundaries(self):
        self.assertFalse(pq.checks(pq.model("990 PRO"), card("三星９９０ＰＲＯ固态硬盘 2TB")))
        for query, title in (
            ("RTX 5090", "RTX 5090 D V2 显卡 24G"),
            ("RTX 5090D", "RTX5090D V2 显卡 24G"),
            ("RTX 5090D V2", "RTX5090D 显卡 32G"),
            ("RX 9070", "RX 9070 GRE 显卡 12GB"),
            ("Arc B580", "ARC B570 显卡 10GB"),
            ("265K", "CPU 265KF"),
            ("245K", "CPU 245K Plus"),
            ("250K Plus", "CPU 250KF Plus"),
            ("270K Plus", "CPU 270K"),
            ("980 PRO", "电热水瓶WP980PRO 5L"),
            ("RTX 5060", "显卡 RTX 5060Ti 16GB"),
            ("RTX 5060", "RTX 5060 SUPER 显卡 8GB"),
            ("RTX 5070 Ti", "显卡 RTX 5070 12G"),
            ("SN850", "SSD SN850X 1T"),
            ("RX 7900 XT", "RX7900XTX 显卡 24G"),
            ("14600K", "英特尔 CPU i5-14600KF"),
            ("990 EVO", "三星990 EVO Plus固态硬盘2TB"),
        ):
            with self.subTest(title=title):
                self.assertIn("missing_exact_model", pq.checks(pq.model(query), card(title)))

    def test_component_traps(self):
        for title in ["RTX5060 显卡 8GB 装机整机", "适用 RTX5060 显卡 8G", "RTX5060 8G 显卡挡片",
                      "RTX5060 8G 显卡档板", "魔刃圣刃 RTX5060 8G 显卡", "补贴RTX5060显卡8GB",
                      "RTX5060 8G/16GB 显卡", "RTX5060/RTX5070 显卡8GB", "RTX5060 显卡预约定金8GB"]:
            with self.subTest(title=title):
                self.assertTrue(pq.checks(pq.model("RTX5060"), card(title)))
        self.assertIn("multiple_capacities", pq.checks(pq.model("SN7100"), card("SN7100 1TB 固态 2tbSSD")))
        self.assertFalse(pq.checks(pq.model("SN7100"), card("SN7100 固态 2tbSSD 7000MB/s")))
        self.assertFalse(pq.checks(pq.model("i5-14600KF"), card("盒装 CPU i5-14600KF")))

    def test_platform_filter_applies_to_every_appearance(self):
        for query, title in (("gpu&kw=RTX+5060", "RTX5060 显卡 8GB"),
                             ("cpu&kw=265K", "CPU 265K"),
                             ("ssd&kw=990+PRO", "990 PRO SSD 2TB")):
            with self.subTest(query=query):
                base = "category=" + query
                rows = [card(title)]
                pages = [page(rows, base), page(rows, base + "&platform=tb")]
                self.assertEqual(pq.shortlist(pages)["candidates"], 1)
                pages.append(page(rows, base + "&platform=pdd"))
                result = pq.shortlist(pages)
                self.assertEqual(result["candidates"], 0)
                self.assertEqual(result["held"][0]["reasons"], ["platform_mismatch"])

    def test_multiple_gpu_makers(self):
        item = pq.model("RTX 5070")
        for brands in ("七彩虹华硕技嘉微星", "ASUS MSI", "影驰ZOTAC"):
            self.assertIn("assortment", pq.checks(item, card(brands + " RTX5070 显卡12G")))
        self.assertFalse(pq.checks(item, card("华硕 ASUS NVIDIA GeForce RTX 5070 12G 显卡")))

    def test_multiple_gpu_series_one_brand(self):
        item = pq.model("RX 9070 GRE")
        for names in ("红魔暗黑犬游荡者", "暗黑犬 游荡者", "红魔游荡者"):
            row = card("撼讯RX9070GRE" + names + "12G游戏显卡")
            self.assertIn("assortment", pq.checks(item, row))
        self.assertFalse(pq.checks(item, card("撼讯RX9070GRE游荡者12G游戏显卡")))

    def test_rotate_shops_within_platform_capacity(self):
        rows = [card("RTX5060 显卡 8G", key="a"),
                dict(card("RTX5060 显卡 8G OC", key="b"), shop="a"),
                card("RTX5060 显卡 8G", key="c"),
                card("RTX5060 显卡 8G", key="d", platform="jd")]
        picked = pq.shortlist([page(rows)], 4)["picks"]["RTX5060"]
        self.assertEqual([row["refs"][0][1] for row in picked], [0, 3, 2, 1])
        self.assertTrue(all("shop" not in row for row in picked))
        seen = "2026-12-26T03:00:00+08:00"
        old = dict(rows[1], observed=seen, price_fen=9000)
        prior = dc.report([dict(page([old]), available=seen)])
        changed = pq.shortlist([dict(page(rows), received=SEEN)], 1, prior)
        self.assertEqual(changed["picks"]["RTX5060"][0]["refs"], [[0, 1]])

    def test_quarantine_and_collapse(self):
        a = card("显卡RTX5060 8G")
        b = card("显卡RTX5060 8G", key="b", flags=["store_missing"])
        v = pq.shortlist([page([a, b]), page([a])])
        self.assertEqual((v["cards"], v["distinct"], v["candidates"], v["verified_checkout"]), (3, 2, 1, 0))
        self.assertEqual(v["picks"]["RTX5060"][0]["refs"], [[0, 0], [1, 0]])
        self.assertNotIn("title", json.dumps(v["picks"]))
        self.assertEqual(pq.shortlist([page([a]), page([dict(a, price_fen=99)])])["candidates"], 0)
        self.assertEqual(pq.shortlist([page([a]), page([a], "kw=RTX+5070")])["candidates"], 0)

    def test_spread_is_a_flag_not_a_cheapest_price(self):
        rows = [card("显卡RTX5060 8G", key="a"), card("显卡RTX5060 8G", 12500, key="b")]
        data = pq.shortlist([page(rows)])
        self.assertEqual(data["candidates"], 0)
        self.assertEqual(data["exclusions_among_same_day"]["description_spread"], 2)
        rows[1]["price_fen"] -= 1
        self.assertEqual(pq.shortlist([page(rows)])["candidates"], 2)

    def test_budget_and_category(self):
        a = card("显卡 RTX5060Ti 8GB")
        b = card("显卡 RTX5060Ti 8GB", 9990, key="b")
        c = card("显卡 RTX5060Ti 16GB", 14990, key="c")
        accepted = page([a,b,c], "category=gpu&kw=RTX+5060+Ti")
        q = pq.shortlist([accepted], 2)
        self.assertEqual([r["capacity_hint"] for r in q["picks"]["RTX5060TI"]], ["8G","16G"])
        self.assertEqual(q["omitted_by_limit"], {"RTX5060TI": 1})
        self.assertEqual(pq.shortlist([page([a], "category=ssd&kw=RTX+5060+Ti")])["candidates"], 0)
        self.assertIsNone(pq.model("plus"))
        with self.assertRaises(ValueError):
            pq.target("?kw=RTX+5060&kw=RTX+5070")
        with self.assertRaises(ValueError):
            pq.shortlist([accepted], 0)

    def test_bind_url_to_original_query(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "manifest.json"
            entries = []
            keys = [None,"980 PRO","category=ssd&kw=980+PRO"]
            for i, (url, body) in enumerate([("/robots.txt", "User-agent: *\nAllow: /"),
                                             ("/deals?kw=980+PRO", "<span>请先选择产品类型</span>"),
                                             ("/deals?category=ssd&kw=980+PRO", "<b>0 条报价线索</b>")]):
                blob = body.encode()
                file = f"{i:02d}.gz"
                (path.parent / file).write_bytes(gzip.compress(blob))
                entries.append(dict(url=dc.BASE + url, query=keys[i], sha256=sha256(blob).hexdigest(),
                                    file=file, cards=0, status=200, start_utc=SEEN, received_utc=SEEN, available=SEEN))
            data = dict(state="complete", entries=entries, queries=keys)
            path.write_text(json.dumps(data))
            pages = dc.read_manifest(path, STOP)
            self.assertEqual(pq.shortlist(pages)["gated"], [0])
            self.assertEqual(pages[1]["reported_hits"], 0)
            entries[1]["url"] = dc.BASE + "/deals?kw=990+PRO"
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "wrong query"):
                dc.read_manifest(path, STOP)
