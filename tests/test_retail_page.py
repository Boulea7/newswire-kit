import unittest
from newswire.retail_page import parse_public_page


class RetailPageTests(unittest.TestCase):
    def test_jsonld_product_is_listing_only(self):
        html = '''<html><head><script type="application/ld+json">{"@type":"Product","name":"RTX 5070 12GB 标准版","sku":"JD-5070-12","offers":{"price":"3999","availability":"InStock"}}</script></head><body>现货 会员券 3999 元</body></html>'''
        row = parse_public_page(html, platform="jd", url="https://item.jd.com/123.html", observed_at="2026-12-27T01:00:00+00:00")
        self.assertEqual(row["sku_id"], "JD-5070-12")
        self.assertEqual(row["list_fen"], 399900)
        self.assertIsNone(row["delivered_total_fen"])
        self.assertIn("conditional_terms_present", row["reasons"])
        self.assertEqual(row["reads"], [])

    def test_blocked_page_never_invents_price(self):
        row = parse_public_page("请先登录后查看价格。人机验证", platform="taobao", url="https://item.taobao.com/item.htm?id=1", observed_at="2026-12-27T01:00:00+00:00")
        self.assertEqual(row["status"], "blocked")
        self.assertIsNone(row["list_fen"])
        self.assertIn("login_or_challenge", row["reasons"])

    def test_stock_unknown_is_explicit(self):
        row = parse_public_page('<meta property="og:title" content="RX 9070 XT 16GB"><meta property="product:price:amount" content="4599">', platform="pdd", url="https://mobile.yangkeduo.com/goods.html?goods_id=1", observed_at="2026-12-27T01:00:00+00:00")
        self.assertEqual(row["stock"], "unknown")
        self.assertIn("stock_unknown", row["reasons"])

    def page(self, html):
        return parse_public_page(html, platform="jd", url="https://example.org/item",
                                 observed_at="2026-12-27T01:00:00+00:00")

    def test_ungrouped_price_keeps_all_digits_and_fen(self):
        for text, expected in [("￥3999.00", 399900), ("¥1299.90", 129990),
                               ("CNY 4599", 459900), ("售价：9,999.01", 999901),
                               ("RMB 0.09", 9), ("价格: 15000.9", 1500090)]:
            with self.subTest(text=text):
                self.assertEqual(self.page(text)["list_fen"], expected)

    def test_incomplete_prices_are_not_rounded_or_truncated(self):
        for text in ("3999.019", "39,99", "0", "-1", "NaN", "Infinity", "1e9", "2999起",
                     "3200-3900", "2万", "990 ￥890"):
            with self.subTest(text=text):
                self.assertIsNone(self.page("￥" + text)["list_fen"])
                self.assertIsNone(self.page('<meta property="product:price:amount" content="' +
                                            text + '">')["list_fen"])
        self.assertIsNone(self.page("请先登录 ￥3999.00")["list_fen"])

    def test_foreign_currency_or_conflict_with_cny(self):
        base = ('<script type="application/ld+json">{"@type":"Product","offers":'
                '{"price":100,"priceCurrency":"CNY"}}</script>')
        for html in ("价格：100 USD", "¥100 日元", "JPY￥100", "￥100港币", "价格：100ＵＳＤ",
                     '<span data-currency="CHF">￥100</span>', "CNY 100 / $15", "¥100 <b>HKD</b>", base + "价格：100美元",
                     base + '<meta itemprop="priceCurrency" content="JPY">',
                     '<meta property="product:price:currency" content="EUR">'
                     '<meta property="product:price:currency" content="CNY">￥100'):
            with self.subTest(html=html):
                result = self.page(html)
                self.assertIsNone(result["list_fen"])
                self.assertIn("unsupported_currency", result["reasons"])
                self.assertIsNone(result["delivered_total_fen"])
        self.assertEqual(self.page(base + "<script>const p='$15'</script>￥100")["list_fen"], 10000)
        self.assertEqual(self.page("¥100 人民币")["list_fen"], 10000)

    def test_zero_stock_or_restricted_delivery_overrides_instock(self):
        base = ('<script type="application/ld+json">{"@type":"Product","offers":'
                '{"availability":"InStock","inventoryLevel":{"value":0}}}</script>')
        for html in ("库存为0 现货", "库存：<b>０</b>件 有货", "无库存 有货", "现货 0件库存",
                     "有货 仅剩0件", "有货 可售数量 0", '现货<button disabled>库存0</button>', base,
                     '<meta property="product:availability" content="OutOfStock">现货'):
            with self.subTest(html=html):
                self.assertEqual(self.page(html)["stock"], "out_of_stock")
        for text in ("此地区不配送 有货", "现货 不支持配送", "有货 无法发货", "超出配送范围 现货"):
            with self.subTest(text=text):
                result = self.page(text)
                self.assertEqual(result["stock"], "unknown")
                self.assertIn("delivery_restricted", result["reasons"])
        for text in ("有货 库存10件", "现货 10件库存", "有货 库存001", "有货 仅剩0小时15分", "现货 运费0元"):
            self.assertEqual(self.page(text)["stock"], "in_stock")

    def test_buttons_and_scripts_are_not_inventory(self):
        for text in ("<button disabled>立即购买</button>", "加入购物车", "可购买", "有货通知",
                     "预售 现货", "<script>const status='有货';</script>",
                     "<button aria-disabled='true'>有货</button>"):
            with self.subTest(text=text):
                self.assertEqual(self.page(text)["stock"], "unknown")
        for text in ("不可购买", "没有货", "无现货", "暂时无法购买", "not in stock",
                     "现货 <button disabled>已售罄</button>"):
            with self.subTest(text=text):
                self.assertEqual(self.page(text)["stock"], "out_of_stock")

    def test_partial_payments_and_multi_buy_are_not_unit_prices(self):
        base = ('<meta property="og:title" content="RTX 5060 Ti 16GB 128bit">'
                '<meta property="product:retailer_item_id" content="gpu1">')
        for label in ("月供", "１２ 期", "订金", "首付", "尾款", "仅限北京 2件价", "10件以上", "两件装"):
            with self.subTest(label=label):
                row = self.page(base + "现货 " + label + " ¥100")
                self.assertIsNone(row["list_fen"])
                self.assertIn("ambiguous_price_basis", row["reasons"])
                self.assertIn("conditional_terms_present", row["reasons"])
                if "件" in label:
                    self.assertIsNone(row["pack"])
        for label in ("满200减100", "仅限北京", "PLUS价"):
            self.assertIn("conditional_terms_present", self.page(base + label + " ¥100")["reasons"])
        row = self.page(base + "现货 1件装 库存10件 ¥2100")
        self.assertEqual((row["list_fen"], row["pack"], row["reasons"]), (210000, 1, []))

    def test_schema_negative_overrides_positive_text(self):
        base = ('<script type="application/ld+json">{"@type":"Product","name":"Z","sku":"A",'
                '"offers":{"availability":"https://schema.org/OutOfStock"}}</script>')
        row = self.page(base + "<button disabled>立即购买</button>￥3999.00")
        self.assertEqual(row["stock"], "out_of_stock")
        self.assertEqual(row["list_fen"], 399900)
        self.assertIn("out_of_stock", row["reasons"])
        self.assertEqual(self.page(base + "现货")["stock"], "out_of_stock")
        self.assertEqual(self.page(base.replace("OutOfStock", "InStock"))["stock"], "in_stock")
        self.assertEqual(self.page(base.replace("OutOfStock", "PreOrder")+"现货")["stock"], "unknown")
        self.assertEqual(self.page(base.replace("OutOfStock", "InStock")+"请先登录")["stock"], "unknown")


if __name__ == "__main__":
    unittest.main()
