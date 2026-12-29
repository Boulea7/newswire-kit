import unittest
from urllib.parse import parse_qs

from newswire import part_queue as queue

BOTH = "category=memory&p_ddr=5&p_capacity=32&p_count=2"
FAST = BOTH + "&p_speed=6000"
BIGGER = BOTH.replace("=32", "=48")
TITLE = "样例 DDR5 台式机内存 16G×2 6000MHz"
GROUP = "DDR5-32G-16Gx2-6000"


def page(rows, query=FAST):
    cards = [dict(title=title, spec="", shop=str(key), price_fen=150000, observed="2026-09-01T09:15:00+08:00",
                  platform="tb", link_fingerprint=str(key), hold=[]) for key, title in enumerate(rows, 1)]
    return dict(cards=cards, url="https://example.org/deals?" + query, cutoff="2026-09-01T19:00:00+08:00")


def run(title, query=FAST):
    return queue.shortlist([page([title], query)])


class TestMemoryPairs(unittest.TestCase):
    def test_pairs(self):
        for part in ("16G×2", "16Ｇｘ２", "16GBX2", "16g * 2", "32G（16*2）", "2×16GB",
                     "2*16g", "32gb 16gX2", "16gx2台式内存条32G"):
            with self.subTest(part=part):
                report = run(TITLE.replace("16G×2", part))
                self.assertEqual(report["candidates"], 1, report["held"])
                self.assertEqual(report["verified_checkout"], 0)
                item, = report["picks"][GROUP]
                self.assertEqual(item["capacity_hint"], "32G")
                self.assertNotIn("sku", item)
                self.assertNotIn("title", item)
                self.assertNotIn("checkout_fen", item)
        other = "样例DDR5台式内存条48GB (24*2) 6000 C28 RGB"
        self.assertIn("DDR5-48G-24Gx2-6000", run(other, BIGGER)["picks"])
        self.assertFalse(run(other)["picks"])

    def test_speed(self):
        for unit in ("7200", "7200MT/s32GB", "7200C32"):
            fast = TITLE.replace("6000MHz", unit)
            self.assertFalse(run(fast)["picks"])
            self.assertIn("DDR5-32G-16Gx2-7200", run(fast, BOTH)["picks"])
        for text in ("", "6000元", "¥6000", "月销6000件"):
            self.assertFalse(run(TITLE.replace("6000MHz", text), BOTH)["picks"])

    def test_reject(self):
        for part in ("16G", "16*2", "16G×1", "32G", "双通道32G", "8Gx4", "16G x 4", "48GB(16G*2)",
                     "32G (24*2)", "24GBx2", "16G 16Gx2", "16G*2+32G*2", "2x16GB 16GB",
                     "16G×2 8GB×2", "16G*2 *2", "16g*2 4条", "16gx2 2TB", "16G×2 16G×3"):
            with self.subTest(part=part):
                self.assertFalse(run(TITLE.replace("16G×2", part))["picks"])
        for text in ("散热片", "单条", "黑白", "黑色 白色", "C28 C30", "CL30 CL36", "DDR4", "5200",
                     "笔记本", "SO-DIMM", "LPDDR5", "GDDR5", "RDIMM", "Intel/AMD", "ECC", "主板",
                     "二手", "订金", "散热器", "整机", "配件适用", "拆机", "领券", "包邮补贴",
                     "拆套", "多款", "搭配 CPU", "替换风扇", "灯罩", "无货可选", "三条", "单卖", "GB 故障", "样品", "3600MHz", "配件"):
            with self.subTest(text=text):
                self.assertFalse(run(TITLE + " " + text)["picks"])
        for text in ("台式机", "内存", "DDR5"):
            self.assertFalse(run(TITLE.replace(text, ""))["picks"])
        r = page([TITLE])
        r["cards"][0].update(spec="可选 8G×2", hold=["different_day"])
        result = queue.shortlist([r])
        self.assertIn("different_day", result["held"][0]["reasons"])
        self.assertFalse(result["picks"])

    def test_untrusted_search(self):
        for query in ("category=memory", BOTH + "&kw=DDR5", BOTH + "&p_speed=6", BOTH + "&wrong=1",
                      BOTH.replace("=5", "=4"), BOTH.replace("=2", "=1"), BOTH.replace("=32", "=64")):
            with self.subTest(query=query):
                self.assertFalse(run(TITLE, query)["picks"])
        for query in ("kw=RTX5070", BIGGER, "category=memory", FAST.replace("6000", "6400")):
            self.assertFalse(queue.shortlist([page([TITLE]), page([TITLE], query)])["picks"])
        with self.assertRaises(ValueError):
            run(TITLE, FAST + "&p_count=1")

    def test_dedup_bound_and_hold(self):
        rows = [TITLE, TITLE.replace("样例", "另一个")]
        a, b = page(rows), page(rows, BOTH)
        data = queue.shortlist([a, b], 1)
        self.assertEqual((data["cards"], data["distinct"], data["candidates"]), (4, 2, 2))
        self.assertEqual(data["picks"][GROUP][0]["refs"], [[0, 0], [1, 0]])
        self.assertEqual(data["omitted_by_limit"], {GROUP: 1})
        b["cards"][0]["hold"].append("different_day")
        b["cards"][1]["price_fen"] += 1
        self.assertFalse(queue.shortlist([a, b])["picks"])

    def test_public_ram_plan(self):
        from newswire.public_prices import plan

        for platform in ("all", "tb", "jd", "pdd"):
            for query in plan("ram", platform):
                with self.subTest(query=query):
                    fields = parse_qs(query)
                    gen = int(fields["p_ddr"][0])
                    total = int(fields["p_capacity"][0])
                    rate = 3200 if gen == 4 else 6000
                    title = f"样例台式内存 DDR{gen} {total // 2}GB×2 {rate}MT/s"
                    name = f"DDR{gen}-{total}G-{total // 2}Gx2-{rate}"
                    pages = [page([title], query + suffix)
                             for suffix in ("", "&page=1", "&page=2", "&page=3")]
                    if platform != "all":
                        for p in pages:
                            p["cards"][0]["platform"] = platform
                    result = queue.shortlist(pages)
                    self.assertEqual(result["picks"][name][0]["refs"], [[i, 0] for i in range(4)])
                    self.assertEqual(result["verified_checkout"], 0)

    def test_ddr4_speed_and_capacity(self):
        broad = "category=memory&p_ddr=4&p_capacity=16&p_count=2"
        for rate in (2133, 2400, 2666, 2933, 3000, 3200, 3600):
            title = f"样例 DDR4 台式内存 16G (8*2) {rate}MHz"
            pages = [page([title], broad), page([title], broad + f"&p_speed={rate}")]
            self.assertIn(f"DDR4-16G-8Gx2-{rate}", queue.shortlist(pages)["picks"])
        title = "样例 DDR4 桌面内存 2×8GB 3200"
        for text in ("DDR5", "16GB×2", "32GB", "8GB", "2666", "6000", "3300MHz", "单条", "ECC"):
            with self.subTest(text=text):
                self.assertFalse(run(title + " " + text, broad)["picks"])
        for speed in ("", "¥3200", "3200元", "6000", "4600MHz"):
            self.assertFalse(run(title.replace("3200", speed), broad)["picks"])
        self.assertFalse(run(TITLE + " 3200")["picks"])
        for query in (broad + "&p_speed=3600", broad.replace("=16", "=32"),
                      broad.replace("=16", "=64"), broad + "&p_speed=6000"):
            self.assertFalse(queue.shortlist([page([title], broad), page([title], query)])["picks"])
        shared = TITLE.replace("6000", "4000")
        self.assertFalse(queue.shortlist([page([shared], BOTH), page([shared], BOTH.replace("=5", "=4"))])["picks"])

    def test_navigation_restrictions(self):
        for suffix in ("sort=", "sort=price", "page=0", "page=4", "page=01", "page=", "platform=",
                       "platform=dy", "platform=all", "platform=jd", "platform=pdd", "extra=updated"):
            with self.subTest(suffix=suffix):
                result = queue.shortlist([page([TITLE]), page([TITLE], FAST + "&" + suffix)])
                self.assertFalse(result["picks"])
        for field in ("platform=tb", "page=2", "sort=updated"):
            with self.assertRaises(ValueError):
                run(TITLE, FAST + f"&{field}&{field}")
