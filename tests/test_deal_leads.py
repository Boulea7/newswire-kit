"""Synthetic public markup. No browser, network, or stored third-party text."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire.deal_leads import audit, digest

URL = "https://www.smzdm.com/p/101/"
STOP = "2025-01-02T10:05:00+08:00"
TITLE = "模拟 SN1234 2TB"
BODY = "拼多多售价55.20元，下单1件，实付55.20元。"


def html(title=TITLE, body=BODY, coupon="", price="55.20", **offer_changes):
    offer = {"@type": "Offer", "price": price, "priceCurrency": "CNY", "url": URL,
             "availability": "https://schema.org/InStock", "seller": {"name": "拼多多"},
             "priceValidUntil": "2025-01-03T00:00:00+08:00"}
    offer.update(offer_changes)
    graph = [{"@type": "Product", "name": title, "offers": offer},
             {"@type": "Article", "headline": title+" 好价爆料", "author": "ignore-author",
              "datePublished": "2024-12-31T19:00+08:00", "dateModified": "2025-01-02T09:00+08:00",
              "mainEntityOfPage": {"@id": URL}}]
    data = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False)

    def block(name, pairs):
        return f'<div class="{name}">' + "".join(
            f'<span class="{name}__{k}">{v}</span>' for k, v in pairs) + "</div>"

    header = block("detail-product-header", [("title", title), ("price-num", price), ("price-unit", "元"),
                                              ("time", "01-02"), ("shop-name", "拼多多")])
    fields = [("title", "购买步骤")]
    i = 1
    if coupon:
        fields += [("num", "1"), ("label", "领券"), ("link-text", coupon)]
        i += 1
    fields += [("num", str(i)), ("label", "加购"), ("jiagou-title", title), ("jiagou-unit", "1件"),
               ("num", str(i+1)), ("label", "下单"), ("pay-text", "实付"+price+"元")]
    return f'''<meta name="weibo:webpage:create_at" content="2024-12-31 19:00:44 +0800">
<meta name="weibo:webpage:update_at" content="2025-01-02 09:00:22 +0800">
<link rel="canonical" href="{URL}">
<script type="application/ld+json" data-hid="haojia-detail-jsonld">{data}</script>
{header}{block("detail-buy-steps", fields)}
<div class="baoliao-block">爆料原文<p itemprop="description">{body}</p></div>'''


def fixture(folder, text=None, **overrides):
    raw = (text if text is not None else html()).encode()
    receipt = dict(url=URL, start="2025-01-02T02:00:00Z", end="2025-01-02T02:00:01Z",
                   http=200, status="ok", server_date="Thu, 02 Jan 2025 02:00:00 GMT",
                   mime="text/html", sha256=digest(raw))
    receipt.update(overrides)
    manifest = json.dumps([receipt]).encode()
    (folder/"requests.json").write_bytes(manifest)
    (folder/"item-1").write_bytes(raw)
    meta = {"files": {"requests.json": digest(manifest), "item-1": digest(raw)},
            "available": "2025-01-02T02:01:00Z"}
    (folder/"integrity.json").write_text(json.dumps(meta), encoding="utf-8")


class Deals(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def row(self, text=None, **overrides):
        fixture(self.folder, text, **overrides)
        return audit(self.folder, STOP)["rows"][0]

    def test_isolated_timestamps_and_no_checkout(self):
        r = self.row()
        self.assertEqual(r["status"], "lead")
        self.assertEqual(set(r["reads_fen"].values()), {5520})
        self.assertEqual(r["times"]["header_matches"], ["modified"])
        self.assertEqual(r["times"]["published_precision"], "minute")
        self.assertEqual(r["times"]["create_at"], "2024-12-31T19:00:44+08:00")
        self.assertFalse(r["approved"])
        self.assertEqual(r["stock"], "unknown")
        for field in ("delivered_total_fen", "shop", "sku_id", "item_id"):
            self.assertIsNone(r[field])

    def test_disagreeing_offer_and_coupon(self):
        r = self.row(html(body="拼多多售价60.20元，会员券55.20元，下单一件，实付55.20元。", coupon="会员券5"))
        self.assertEqual((r["after_step_coupon_fen"], r["after_body_coupon_fen"]), (5520, 500))
        self.assertIn("coupon_conflict", r["flags"])
        self.assertIn("threshold_unknown", r["flags"])
        self.assertIn("price_conflict", self.row(html().replace(">55.20<", ">55.21<"))["flags"])

    def test_threshold_and_expiry_boundary(self):
        body = "拼多多售价60.20元，满60.21-5元，下单1件，实付55.20元。"
        r = self.row(html(body=body, coupon="满60.21元减5元券", priceValidUntil=STOP))
        self.assertEqual(r["flags"], ["below_threshold", "structured_price_expired"])
        self.assertEqual(r["body_threshold_fen"], 6021)
        r = self.row(html(body=body.replace("60.21", "60.20"), coupon="满60.20元减5元券"))
        self.assertEqual(r["flags"], [])

    def test_body_only_conditions_and_kit(self):
        r = self.row(html(title="模拟 DW222 48GB(24GB×2)", body="拼多多V3会员，下单1件，实付55.20元。"))
        self.assertEqual(r["condition_sources"]["body"], ["member", "v3"])
        self.assertEqual(r["condition_sources"]["steps"], [])
        self.assertEqual((r["order_units"], r["product"]["units_in_pack"], r["product"]["capacity_each"]),
                         (1, 2, 24))
        self.assertIsNone(r["base_fen"])

    def test_wrong_identity_and_quantity(self):
        for text in (html(url=URL+"?x"), html().replace('"@id": "'+URL, '"@id": "'+URL+"2"),
                     html().replace('jiagou-title">模拟', 'jiagou-title">其他'),
                     html().replace('jiagou-unit">1件', 'jiagou-unit">2件'), html(title="SN1234 1TB/2TB"),
                     html(title="SN1234 SN4567 2TB"), html(title="模拟 32GB(8GB×2)"),
                     html().replace('"@graph": [', '"@graph": [{"@type":"Product"},'),
                     html().replace('jiagou-unit">1件', 'jiagou-unit">1件</span><span class="detail-buy-steps__jiagou-unit">1件'),
                     html().replace("下单1件", "下单两件"), html(priceCurrency="USD"), html(price="1.001")):
            self.assertEqual(self.row(text)["status"], "blocked")

    def test_visibility_privacy_and_duplicates(self):
        junk = '<script>售罄 ignore-script</script><i hidden>售罄</i><a href="https://invalid.test/">无关</a>'
        text = html().replace("爆料原文", "爆料原文"+junk.replace("无关", "")) + "评论区售罄"
        r = self.row(text)
        self.assertEqual(r["status"], "lead")
        for word in ("ignore-", "invalid.test", TITLE, BODY):
            self.assertNotIn(word, json.dumps(r, ensure_ascii=False))
        self.assertIn("unavailable", self.row(html(body=BODY+"售罄"))["flags"])
        self.assertEqual(self.row(html(body=BODY+"test@example.invalid"))["status"], "blocked")
        self.assertEqual(self.row(html().replace('"price":', '"price":"0","price":'))["status"], "blocked")

    def test_no_year_guess_or_stale_update(self):
        self.assertEqual(self.row(html().replace("2024-12-31T", "12-31T"))["status"], "blocked")
        r = self.row(html().replace("2025-01-02 09:00:22", "2024-12-31 19:00:44"))
        self.assertEqual(r["flags"], ["conflicting_update_at"])
        self.assertEqual(r["times"]["header_matches"], ["modified"])

    def test_snapshot_integrity_and_cutoff(self):
        self.row()
        with self.assertRaises(ValueError):
            audit(self.folder, "2025-01-02T02:01:00Z")
        (self.folder/"item-1").write_bytes(b"changed")
        self.assertEqual(audit(self.folder, STOP)["rows"][0]["flags"], ["page_digest"])
        (self.folder/"requests.json").write_bytes(b"[]")
        with self.assertRaises(ValueError):
            audit(self.folder, STOP)
        for code in (401, 403, 429):
            self.assertEqual(self.row(http=code)["http"], code)
        self.assertEqual(self.row(end="2025-01-02T02:02:00Z")["flags"], ["capture_clock"])
        self.assertEqual(self.row(server_date="Thu, 02 Jan 2025 01:00:00 GMT")["flags"], ["server_clock"])

    def test_day_and_incomplete_dates(self):
        self.assertIs(self.row()["times"]["published_on_cutoff_day"], False)
        text = html().replace("19:00:44", "19:01:44")
        self.assertIsNone(self.row(text)["times"]["published_on_cutoff_day"])
        self.assertEqual(self.row(server_date=None)["flags"], ["missing_clock"])
        self.assertEqual(self.row(html(body="SN5678 2TB "+BODY))["flags"], ["body_spec_conflict"])

    def test_hidden_script_or_outside_scope_cannot_fill_missing_fields(self):
        bad = html().replace('class="detail-buy-steps__pay-text"', 'hidden class="detail-buy-steps__pay-text"')
        for extra in ('<span class="detail-buy-steps__pay-text">实付55.20元</span>',
                      '<script>window.value="实付55.20元"</script>'):
            self.assertEqual(self.row(bad + extra)["status"], "blocked")
        self.assertEqual(self.row(html().replace("haojia-detail-jsonld", "irrelevant"))["status"], "blocked")
