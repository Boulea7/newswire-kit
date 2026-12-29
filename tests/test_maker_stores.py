import json
import tempfile
import unittest
from pathlib import Path

from newswire import maker_stores as ms

CUTOFF = "2025-01-01T08:00:01+08:00"
SHOP = ms.JD + "123.html"
MAP = """<title>铭瑄</title><h1>在线商城</h1>
<div class="subchannel-content">
<img usemap="#Maphezuo" src="http://www.maxsun.com.cn/images/2015/dshezuo_01.jpg">
<map name="Maphezuo"><area shape="rect" coords="1,2,3,4" href="%s">
<area shape="rect" coords="4,5,6,7" href="%s?mall_id=42&amp;ts=88&amp;refer_share_id=abc">
</map></div>""" % (SHOP + "?from=pc", ms.PDD)
FOOTER = """<title>新闻 - 佰维存储</title><link rel="canonical" href="%s">
<a href="https://mall.jd.com/index-123.html">HP惠普</a>
<div class="index-footer"><div><dt>友情链接</dt><dl><dd>
<a href="%s">HP惠普</a></dd></dl></div></div>""" % (ms.BIWIN, ms.HP)


class MakerStoresTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def save(self, folder, url, html, **changes):
        body = html.encode("gb18030" if url == ms.MAXSUN else "utf-8")
        row = dict(url=url, start="2025-01-01T00:00:00Z", end="2025-01-01T00:00:01Z",
                   http=200, status="ok", server_date="Wed, 01 Jan 2025 00:00:00 GMT",
                   mime="text/html", sha256=ms.digest(body))
        row.update(changes)
        (folder / ("0.html" if url == ms.MAXSUN else "2.html")).write_bytes(body)
        (folder / "requests.json").write_text(json.dumps([row]))
        return row

    def test_map(self):
        row = self.save(self.folder, ms.MAXSUN, MAP)
        result = ms.review([self.folder], CUTOFF)
        self.assertEqual(result["seeds"], {SHOP: [[1, "1,2,3,4"]],
                                          ms.PDD + "?mall_id=42": [[1, "4,5,6,7"]]})
        self.assertFalse(result["publishable"])
        self.assertEqual(result["sources"][0]["sha256"], row["sha256"])
        self.assertEqual(result["sources"][0]["observed_at"], row["end"])
        self.assertNotIn("refer_share", json.dumps(result))

    def test_two_footers(self):
        self.save(self.folder, ms.BIWIN, FOOTER)
        child = self.folder / "second"
        child.mkdir()
        article = ms.BIWIN + "/530"
        self.save(child, article, FOOTER.replace(ms.BIWIN, article))
        result = ms.review([self.folder, child], CUTOFF)
        self.assertEqual(result["seeds"], {ms.HP: [[1, "友情链接 / HP惠普"], [2, "友情链接 / HP惠普"]]})

    def test_untrusted_or_ambiguous_map(self):
        for old, new in [("jd.com", "jd.com.bad.test"), ("jd.com", "jd.com@evil.test"),
                         ("index-123", "product-123"), ("ts=88", "mall_id=1"),
                         ("ts=88", "redirect=x"), ("mall_id=42", "mall_id=%34"),
                         ("#Maphezuo", "#other"), ("4,5,6,7", "2,2,4,5"),
                         ("<map ", "<map hidden "), ("<area ", '<area href="x" ')]:
            with self.subTest(new=new), self.assertRaises(ms.Rejected):
                ms.extract(ms.MAXSUN, MAP.replace(old, new).encode("gb18030"))

    def test_footer_scope(self):
        for old, new in [("友情链接", "帮助中心"), (ms.HP, SHOP), (ms.BIWIN, ms.BIWIN + "/1"),
                         ("<dl>", "<dl hidden>"), ("index-footer", "fake-footer")]:
            with self.subTest(new=new), self.assertRaises(ms.Rejected):
                ms.extract(ms.BIWIN, FOOTER.replace(old, new).encode())

    def test_receipts(self):
        for changes in [dict(sha256=""), dict(start="2025-01-01T00:00:00"),
                        dict(end="2025-01-01T00:00:02Z"), dict(server_date="bad"),
                        dict(http=429), dict(final_url="https://bad.test/")]:
            with self.subTest(changes=changes):
                self.save(self.folder, ms.MAXSUN, MAP, **changes)
                result = ms.review([self.folder], CUTOFF)
                self.assertFalse(result["seeds"])
                self.assertTrue(result["failures"])

    def test_unsupported_or_duplicate(self):
        for rows in [[dict(url=ms.MAXSUN + "?id=4")], [dict(url=ms.MAXSUN)] * 2]:
            (self.folder / "requests.json").write_text(json.dumps(rows))
            with self.assertRaises(ms.Rejected):
                ms.review([self.folder], CUTOFF)
