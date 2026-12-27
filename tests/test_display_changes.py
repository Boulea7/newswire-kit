import gzip
from datetime import date
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from newswire import display_changes as dc


class PairedOffers(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.old, self.new = date(2026, 12, 31), date(2027, 1, 1)

    def save(self, day, offers, *, extra="", platform="京东", variant="2TB", stamp=None, name="A"):
        folder = self.root / day.isoformat()
        folder.mkdir()
        low = min(v for _, v in offers)
        rows = "".join(f'<tr><td class="c-shop"><div>{label}</div></td>'
                       f'<td class="c-price">¥{price}</td><td class="c-upd">{day:%m/%d}</td></tr>'
                       for label, price in offers)
        detail = f"""<h1>{name} 价格</h1>首屏价格按主规格「{variant}」统计
<section class="source">本页数据更新于 {stamp or day} 10:00</section><table class="offers">
<caption>{variant} · 该规格共 {len(offers)} 个在售报价（券后价）</caption>
<thead><tr><th>平台 / 店铺</th><th>券后价</th><th>更新</th><th>操作</th></tr></thead>
<tbody>{rows}</tbody></table>"""
        index = f"""<p class="hero-sub">截至 {day} 10:00</p><table class="cmp-table">
<thead><tr><th>型号与平台</th><th>当前最低</th><th>历史最低</th><th>报价数</th></tr></thead>
<tbody><tr data-price="{round(low*100)}"><td><a class="tbl-n" href="/p/example.html">{name}</a>
<span class="tag">{platform}</span>{extra}</td><td class="price">¥{low}</td><td>¥1</td><td>3</td></tr>
</tbody></table>"""
        t = f"{day}T10:03:00+08:00"
        for key, page in (("c/gutai-yingpan",index),("p/example",detail)):
            body = page.encode()
            meta = dict(url=f"{dc.po.BASE}/{key}.html",sha256=hashlib.sha256(body).hexdigest(),
                        bytes=len(body),start=t,received=t,available=t,status=200)
            (folder / (key[0]+".json")).write_text(json.dumps(meta))
            (folder / (key[0]+".gz")).write_bytes(gzip.compress(body))
        return dc.sample(folder, day)

    def test_added_cheap_display_is_not_a_same_store_drop(self):
        rows = [("京东官方店",100),("京东官方店",110),("京东官方店",110)]
        a = self.save(self.old, rows, extra='<span class="tag hot">2平台</span>')
        b = self.save(self.new, [("京东专营店",80)] + rows)
        result = dc.compare(a,b,self.old,self.new)
        r, = result["pairs"]
        self.assertEqual(r["delta_low_fen"], -2000)
        self.assertEqual(r["delta_median_twice_fen"], -1000)
        self.assertEqual(r["more"], [["京东专营店",8000,1]])
        self.assertEqual(r["fewer"], [])
        self.assertIn("new_low_with_all_old_values_present", r["flags"])
        self.assertFalse(result["seller_comparison"] or result["checkout_verified"])

    def test_half_cent_and_disappearing_quote(self):
        a = self.save(self.old, [("京东专营店",12),("京东专营店",12.01)])
        b = self.save(self.new, [("京东专营店",12.01)])
        pair, = dc.compare(a,b,self.old,self.new)["pairs"]
        self.assertEqual(pair["delta_median_twice_fen"],1)
        self.assertIn("old_low_absent_with_no_new_values",pair["flags"])

    def test_unrecognized_badge_or_platform_mismatch(self):
        a = self.save(self.old, [("京东旗舰店<span>定金</span>",10)])
        b = self.save(self.new, [("京东旗舰店",11)], platform="淘宝")
        self.assertFalse(a[0] or b[0])
        self.assertIn("unreviewed_badge",a[2][0]["omitted"][0]["reasons"])
        self.assertIn("primary_platform_disagrees",b[2][0]["page"])

    def test_duplicate_plain_platform_is_held(self):
        a = self.save(self.old, [("京东旗舰店",10)], extra='<span class="tag">京东</span>')
        self.assertFalse(a[0])

    def test_changed_product_and_variant_cannot_join(self):
        a = self.save(self.old, [("京东旗舰店",110)])
        b = self.save(self.new, [("京东旗舰店",97)],variant="1TB",name="B")
        report = dc.compare(a,b,self.old,self.new)
        self.assertEqual((report["pairs"], len(report["unmatched"])),([],2))
        with self.assertRaises(ValueError):
            dc.compare(b,a,self.new,self.old)

    def test_removed_evidence(self):
        self.save(self.old, [("京东旗舰店",110)])
        p = self.root / self.old.isoformat()
        (p / "p.gz").write_bytes(gzip.compress(b"changed"))
        with self.assertRaises(ValueError):
            dc.sample(p,self.old)
