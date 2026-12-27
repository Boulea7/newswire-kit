import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from newswire.public_offers import BASE, report

ROW = """<tr><td class="c-shop"><div>京东自营店<span>最低</span></div></td>
<td class="c-price"><div>¥1,234.5</div></td><td class="c-upd">12/31</td>
<td class="c-act"><button data-id="ignored">¥1 ignored</button></td></tr>"""
TABLE = """<table class="offers"><caption>2TB · 该规格共 1 个在售报价（券后价）</caption>
<thead><tr><th>平台 / 店铺</th><th>券后价</th><th>更新</th><th>操作</th></tr></thead>
<tbody>""" + ROW + "</tbody></table>"
DETAIL = """<h1>测试 A 价格</h1><span>首屏价格按主规格「2TB」统计</span>
<section class="source">本页数据更新于 2026-12-31 23:59</section>
<script>ignored</script><table><caption>历史</caption></table>""" + TABLE
INDEX = """<p class="hero-sub">截至 2027-01-01 00:00</p>
<table class="cmp-table"><thead><tr><th>型号与平台</th><th>当前最低</th>
<th>历史最低</th><th>报价数</th></tr></thead><tbody class="more-rows" hidden>
<tr data-price="100"><td><a class="tbl-n" href="/p/test.html">测试 A</a></td>
<td class="price">¥1</td><td>¥0.2</td><td>1</td></tr></tbody></table>"""


class OffersTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.save("p", DETAIL)
        self.save("c", INDEX)

    def save(self, key, html, **overrides):
        b = html.encode()
        now = "2027-01-01T00:01:00+08:00"
        meta = dict(url=f"{BASE}/{key}/test.html", sha256=hashlib.sha256(b).hexdigest(),
                    bytes=len(b), start=now, received=now, available=now, status=200)
        (self.folder / (key + ".gz")).write_bytes(gzip.compress(b))
        (self.folder / (key + ".json")).write_text(json.dumps(meta | overrides))

    def product(self):
        return report(self.folder)["products"][0]

    def test_clocks_and_comparison(self):
        item = self.product()
        self.assertEqual(item["comparison"]["status"], "conflict")
        self.assertEqual(item["primary_min_fen"], 123450)
        self.assertEqual(item["offers"][0]["age_days"], 1)
        self.assertEqual(item["offers"][0]["updated_on"], "2026-12-31")
        self.assertNotIn("ignored", str(item))
        self.save("c", INDEX.replace("/p/test", "/p/other"))
        self.assertEqual(self.product()["comparison"]["status"], "missing")

    def test_collapsed_variants(self):
        extra = TABLE.replace("2TB", "32GB(16GB*2) 白色 / 黑色").replace("京东自营店", "京东第三方店铺")
        self.save("p", DETAIL + '<div class="spec-panel" hidden>' + extra + "</div>")
        item = self.product()
        self.assertEqual(item["comparison"]["status"], "variant_uncertain")
        self.assertIn("merged_variants", item["offers"][1]["risks"])
        self.assertEqual(item["offers"][1]["shop_type"], "第三方店铺")
        self.assertIsNone(item["offers"][1]["seller"])

    def test_old_price(self):
        self.save("p", DETAIL.replace("12/31", "12/25").replace("2TB", "默认").replace("京东自营店", "未知"))
        risks = self.product()["offers"][0]["risks"]
        self.assertTrue({"platform_unknown", "packaging_unknown", "past_refresh_window"} <= set(risks))

    def test_reject_bad_rows(self):
        for old, new in [("12/31", "01/01"), ("12/31", "12/21"), ("12/31", ""),
                         ("1,234.5", "1.234"), ("1,234.5", "1,23"), ("2TB ·", " ·"),
                         ("23:59", "27:00"), ("1 个", "2 个"), ("c-upd", "other")]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.save("p", DETAIL.replace(old, new))
                self.product()

    def test_reject_bad_index(self):
        self.save("c", INDEX.replace('data-price="100"', 'data-price="101"'))
        with self.assertRaisesRegex(ValueError, "data-price"):
            self.product()

    def test_reject_bad_capture(self):
        for key, page in [("p", DETAIL), ("c", INDEX)]:
            for bad in [dict(status=429), dict(sha256="bad"), dict(received="2026-01-01T00:00:00Z"),
                        dict(start="2027-01-01T00:01:00"), dict(bytes=0)]:
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    self.save(key, page, **bad)
                    self.product()
            self.save(key, page)
