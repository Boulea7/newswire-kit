import html
import json
import unittest
from newswire import display_cards as dc

URL = "https://rmperday.com/deals?kw=kit"
SEEN = "2026-12-28T04:41:00+08:00"
STOP = "2026-12-28T22:00:00+08:00"


def example(when="2026-12-28 02:30", price=1088.25, title="test 24GB×2", shop="Example A", **flags):
    obj = dict(platform="tb", observed=when, shop=shop, spec="", title=title, price=price,
               url="/out/p_abc?source=deals", stale=False, ambiguous=False)
    obj.update(flags)
    attrs = html.escape(json.dumps(obj))
    return f'''<article class="quote-card">
        <span class="tag tag-plain">淘宝 / 天猫</span><span class="quote-source">平台采集</span>
        <div class="quote-card-price">¥{price:.2f} <small>展示价</small></div>
        <div class="quote-card-title">{html.escape(title)}</div>
        <div class="quote-details"><div>店铺：{shop}</div><div>采集：{when}</div></div>
        <a href="{obj['url']}" data-buy-link data-platform="tb" data-product-label="{html.escape(title)}">去购买</a>
        <input data-product="{attrs}"></article>'''


def extract(cards, hits=1, seen=SEEN, available=SEEN):
    body=f"<span>{hits} 条报价线索</span><p>另有 29 条商品的所选规格待确认</p>{cards}".encode()
    return dc.extract(body, URL, seen, available, STOP)


class Display(unittest.TestCase):
    def test_pending_not_counted(self):
        p = extract(example(), hits=10)
        self.assertEqual((p["pending_spec"],p["not_shown"],p["page_cards"]), (29,9,1))
        out = dc.report([p,p])
        self.assertEqual((out["cards"],out["distinct"],out["same_day_display"]), (2,1,1))
        row = out["rows"][0]
        self.assertIsNone(row["sku"])
        self.assertIsNone(row["checkout_fen"])
        self.assertEqual(row["price_fen"],108825)
        self.assertNotIn("/out/", json.dumps(out))

    def test_missing_visible_agreement(self):
        body = example()
        for value in (body.replace("¥1088", "¥88"),body.replace("店铺：Example A","店铺：B"),
                      body.replace("采集：2026","采集：2025"),body.replace("淘宝 / 天猫","京东"),
                      body.replace("24GB×2","16GB×2",1),body.replace('class="quote-card-title"', 'hidden class="quote-card-title"'),
                      body.replace("</article>", ""),body + body,body.replace('href="/out','href="/x'),"",
                      '<script>' + body + '</script>',body.replace("店铺：","店家：")):
            with self.assertRaises(ValueError):
                extract(value)

    def test_hold_time_and_type(self):
        for row,reason in [(example(when="2026-12-28 05:31"),"future"),
                           (example(when="2026-12-27 23:59"),"different_day"),
                           (example(ambiguous=True),"multiple_options"),
                           (example(stale=True),"stale"),(example(spec="new"),"variant_not_visible"),
                           (example().replace("展示价","起售价"),"price_type")]:
            r=dc.report([extract(row)])
            self.assertEqual(r["same_day_display"],0)
            self.assertIn(reason,r["exclusions"])
        yesterday="2026-12-27T23:24:00+08:00"
        self.assertEqual(dc.report([extract(example(when="2026-12-27 23:00"), seen=yesterday,
                                             available=yesterday)])["same_day_display"],0)

    def test_receipt_clock(self):
        with self.assertRaises(ValueError):
            extract(example(), available=STOP)
        with self.assertRaises(ValueError):
            extract(example(), available="2026-12-28T04:00:00+08:00")
        with self.assertRaises(ValueError):
            extract(example(), available="2026-12-28T05:00:00")

    def test_mixed_price_or_link(self):
        report = dc.report([extract(example()),extract(example(price=500))])
        self.assertEqual(report["exclusions"], {"conflict":1})
        report = dc.report([extract(example()),extract(example(shop="Other"))])
        self.assertEqual(report["exclusions"], {"reused_link":2})
        self.assertEqual(report["same_day_display"],0)

    def test_zero_hits_are_not_template_failures(self):
        self.assertEqual(dc.report([extract("",hits=0)])["distinct"],0)
        with self.assertRaises(ValueError):
            dc.extract(b"<html></html>",URL,SEEN,SEEN,STOP)
        for bad in (True, "2.142", 0, "-10", "12345.678"):
            with self.assertRaises(ValueError):
                dc.money(bad)
