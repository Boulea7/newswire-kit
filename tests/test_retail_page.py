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


if __name__ == "__main__":
    unittest.main()
