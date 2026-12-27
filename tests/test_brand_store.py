import json
import unittest
from unittest.mock import patch

from newswire import brand_store as store

URL = "https://rog.asus.com.cn/graphics-cards/graphics-cards/rog-strix/rog-strix-rtx5070-o12g-gaming/spec/"
MODEL = "ROG-STRIX-RTX5070-O12G-GAMING"
PANEL = """
<div class="ProductTabBar__productBuyPrice__a">
  <span class="ProductTabBar__productStartingAt__a">ASUS estore 价格</span>
  <span class="ProductTabBar__productMoney__a">￥1234.50</span>
  <span style="display: none;" class="ProductTabBar__originalPriceValue__a">￥9999</span>
</div>"""
HTML = f"""
<link rel="canonical" href="{URL}">
<div id="productTabBarContainer" class="ProductTabBar__noPrice__v">
  <a href="{URL[:-5]}" class="ProductTabBar__productName__v"><h1>{MODEL}</h1></a>
  {PANEL}
  <div class="ProductTabBar__productTabBarBuyNow__v">
    {PANEL}
    <a href="https://www.asus.com.cn/store/goods/detail?productId=42246411799082">立即购买</a>
  </div>
  <div hidden>会员价 ￥500</div><div style="display:none">ASUS estore 起价 ￥1</div>
  <script>{PANEL.replace("1234.50", "10")}</script>
</div>
<p class="ProductSpecSingle__specProductName__x">{MODEL}</p>
<div class="ProductSpecSingle__productSpecItemRow__x"><h2>显示核心</h2>
<span class="ProductSpecSingle__descriptionItemValue__x">NVIDIA<sup>®</sup> GeForce RTX™ 5070</span></div>
<div class="ProductSpecSingle__productSpecItemRow__x"><h2>显存大小</h2>
<span class="ProductSpecSingle__descriptionItemValue__x">12GB GDDR7</span></div>
""".encode()
END = "2025-01-01T00:00:01+00:00"


class BrandStoreTests(unittest.TestCase):
    def test_one_reference(self):
        item = store.extract(URL, HTML)
        self.assertEqual(item["price_cny"], "1234.50")
        self.assertEqual(item["price_fields"], 2)
        self.assertTrue(item["no_price_class"])
        for key in ("rendered", "stock", "membership_required", "checkout_price_cny"):
            self.assertIsNone(item[key])

    def test_reject_conflicts_and_gates(self):
        for old, new in [
            (URL, URL + "?a"), (MODEL, "other"), ("12GB", "16GB"), ("5070</span>", "5080</span>"),
            ("42246411799082", "42246178600605"), ("www.asus.com.cn", "store.example.org"),
            ("ASUS estore 价格", "ASUS estore 起价"), ("1234.50", "1234.51"),
            ("<div hidden>", "<div>￥99"), ("<div hidden>", "<div>券前"),
            ("<div hidden>会员价 ￥500", "<div>￥300"),
            ("1234.50", "0"), ("1234.50", "1起"), ("<div hidden>", "<div>"),
            ('class="ProductTabBar__productMoney', 'hidden class="ProductTabBar__productMoney'),
        ]:
            with self.subTest(old=old):
                with self.assertRaises(store.Rejected):
                    store.extract(URL, HTML.replace(old.encode(), new.encode(), 1))
        with self.assertRaises(store.Rejected):
            store.extract(URL, HTML.replace(PANEL.encode(), b""))

    def replay(self, *, cutoff=END, body=HTML, **changes):
        entry = dict(url=URL, start="2025-01-01T00:00:00.200+00:00", end=END,
                     server_date="Wed, 01 Jan 2025 00:00:00 GMT", status="ok",
                     http=200, mime="text/html", sha256=store.digest(HTML))
        entry.update(changes)
        data = {"requests.json": json.dumps([entry]).encode()}
        if entry["http"] == 200:
            data["0.html"] = body
        files = {k: store.digest(v) for k, v in data.items()}
        data["integrity.json"] = json.dumps({"available": END, "files": files}).encode()
        with patch.object(store, "read", side_effect=lambda folder, name: data[name]):
            return store.review(None, cutoff)

    def test_receipt_checks(self):
        result = self.replay(cutoff="2025-01-01T08:00:01+08:00")
        self.assertEqual(len(result["observations"]), 1)
        for args in (dict(body=HTML + b" "), dict(server_date="Wed, 01 Jan 2025 00:00:02 GMT"),
                     dict(mime="text/plain"), dict(http=403), dict(http=401), dict(http=429)):
            with self.subTest(args=list(args)):
                result = self.replay(**args)
                self.assertEqual(result["observations"], [])
                self.assertTrue(result["failures"])
        for args in (dict(start="2025-01-01T00:00:02+00:00"), dict(end="2025-01-01T00:00:01"),
                     dict(cutoff="2025-01-01T00:00:00+00:00")):
            with self.assertRaises(store.Rejected):
                self.replay(**args)
