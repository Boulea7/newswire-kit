"""Only synthetic, offline fixtures."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newswire import zol_promos as zol

_BASE = "https://diy.zol.com.cn/"
_PDD = "https://mobile.yangkeduo.com/goods.html?goods_id="
_DY = "https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id="
_STAMP = "2026-04-03T09:12:03+08:00"


def page(content, title="演示配件"):
    return (f'<h1>{title}</h1><span id="pubtime_baidu">2024-03-04 09:03:00</span>'
            f'<div id="article-content"><div class="article-cont">{content}</div></div>')


def card(link, market="pdd", dealer="拼多多"):
    return (f'<div class="zol-ec zol-ec-{market}" data-type="{market}">'
            f'<p class="content-dealer_product-name"><a href="{link}">测试硬盘</a></p>'
            f'<p class="content-dealer_dealer-name">[经销商] {dealer}</p>'
            '<p class="content-dealer_product-price">[产品售价] ￥60元</p>'
            f'<p><a href="{link}" class="content-dealer_buy_link">购买</a></p></div>')


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def archive(self, html, path="1/12.html", status=200):
        source = _BASE + path
        receipts = []
        for name, url, mime, raw in [
            ("diy.zol.com.cn.robots.txt", _BASE + "robots.txt", "text/plain", b"User-agent: *"),
            ("0.html", source, "text/html", html.encode("gbk")),
        ]:
            (self.root / name).write_bytes(raw)
            receipts.append(dict(url=url, mime=mime, start=_STAMP, end=_STAMP, http=status,
                                 status="ok", sha256=sha256(raw).hexdigest()))
        (self.root / "requests.json").write_text(json.dumps(receipts))
        intent = dict(started_at=_STAMP, targets=[source])
        (self.root / "intent.json").write_text(json.dumps(intent))
        files = {p.name: sha256(p.read_bytes()).hexdigest() for p in self.root.iterdir()
                 if p.name != "integrity.json"}
        (self.root / "integrity.json").write_text(json.dumps(dict(files=files, available=_STAMP)))
        return self.root

    def test_card_is_a_historical_label(self):
        html = page('<p>适合笔记本电脑，会员叠加信用卡限时优惠，实付52元</p>'
                    + card(_PDD + "123&amp;tracking=omit"))
        out = io.StringIO()
        with patch("socket.socket", side_effect=AssertionError), redirect_stdout(out):
            zol.main([str(self.archive(html))])
        row, = json.loads(out.getvalue())
        self.assertEqual(row["kind"], "purchase_card")
        self.assertFalse(row["system"])
        self.assertFalse(row["verified_retail"])
        self.assertEqual(row["published_local"], "2024-03-04 09:03:00")
        self.assertEqual(row["cards"][0]["product_id"], "123")
        self.assertEqual(row["cards"][0]["card_label"], "￥60元")
        self.assertIn("信用卡", row["condition_terms"])
        self.assertNotIn("tracking", out.getvalue())
        self.assertNotIn("52元", out.getvalue())

    def test_wrong_market_in_title(self):
        link = "https://union-click.jd.com/sem.php?to=https://item.jd.com/56.html"
        row, = zol.replay(self.archive(page(card(link, "jd", "京东商城"), "拼多多活动")))
        self.assertEqual(row["kind"], "platform_conflict")
        self.assertEqual(row["cards"][0]["platform"], "jd")
        self.assertEqual(row["cards"][0]["product_id"], "56")

    def test_opaque_jd(self):
        html = page(card("https://union-click.jd.com/jdc?p=opaque", "jd", "京东商城"))
        row, = zol.replay(self.archive(html))
        self.assertIsNone(row["cards"][0]["product_id"])

    def test_bundle_and_invalid_host(self):
        html = page(f'<p class="western">整机 {_PDD}21</p><p>{_PDD}22</p>'
                    '<p>http://invalid.example//mobile.yangkeduo.com/goods.html?goods_id=23</p>')
        row, = zol.replay(self.archive(html))
        self.assertTrue(row["system"] and row["multiple_products"])
        self.assertEqual(row["rejected_links"], 1)
        self.assertEqual([link["product_id"] for link in row["body_links"]], ["21", "22"])

    def test_adjacent_conditions_and_scope(self):
        hp = card(_PDD + "923")
        body = '<p>DDR5-6000平台，V2折叠屏</p><p class="note">仅限整机专享，晒单返京豆。</p>'
        parsed = zol._Article()
        parsed.feed(page(body+hp))
        parsed.close()
        item = parsed.result()
        self.assertTrue(item["system"])
        self.assertIn("晒单", item["condition_terms"])
        self.assertNotIn("2折", item["condition_terms"])
        self.assertNotIn("5-6000", item["condition_terms"])
        neutral = zol._Article()
        neutral.feed(page("<p>提升整机响应速度，搭配整机配色，不用整机换新。</p>"+hp))
        neutral.close()
        self.assertFalse(neutral.result()["system"])

    def test_article_scope(self):
        trap = card(_PDD + "123")
        html = page(f'<nav>{trap}</nav><div class="news-about">{trap}</div>'
                    f'<p class="western">整机 {_DY}9876543210123456789&amp;channel=1</p>') + trap
        row, = zol.replay(self.archive(html))
        self.assertEqual(row["kind"], "body_only")
        self.assertEqual(row["body_links"], [dict(platform="douyin", product_id="9876543210123456789")])
        self.assertEqual(row["cards"], [])

    def test_tmall_card_has_no_item_id(self):
        link = "https://s.click.taobao.com/t?e=omitme&amp;union_lens=omitalso"
        html = page("<p>天猫领券，下单1件</p>" + card(link, "tamll", "天猫商城"))
        row, = zol.replay(self.archive(html))
        self.assertEqual(row["kind"], "purchase_card")
        self.assertEqual(row["cards"][0]["platform"], "tmall")
        self.assertIsNone(row["cards"][0]["product_id"])
        self.assertIn("领券", row["condition_terms"])
        self.assertNotIn("omit", str(row))
        self.assertFalse(row["verified_retail"])

    def test_tmall_redirect_needs_card_context(self):
        link = "https://s.click.taobao.com/t?e=notanid"
        row, = zol.replay(self.archive(page(f'<p>天猫 <a href="{link}">手机</a></p>')))
        self.assertEqual(row["body_links"], [])
        self.assertEqual(row["rejected_links"], 1)
        for extra in ["&amp;e=second", "&amp;id=123", "&amp;to=wrong"]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                zol.replay(self.archive(page(card(link + extra, "tamll", "天猫"))))
        with self.assertRaises(ValueError):
            zol.replay(self.archive(page(card(link, "jd", "京东"))))

    def test_list(self):
        row, = zol.replay(self.archive(page(card(_PDD + "123")), "list.html"))
        self.assertEqual(row["kind"], "listing")
        self.assertNotIn("cards", row)

    def test_reject_inconsistent_or_unsafe_links(self):
        for link in (_PDD + "1&goods_id=2", _PDD + "x", _DY + "1", "javascript:void(0)"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                zol.replay(self.archive(page(card(link))))

    def test_integrity_and_receipt(self):
        html = page("<p>示例</p>")
        with self.assertRaises(ValueError):
            zol.replay(self.archive(html, status=403))
        for name in ("0.html", "requests.json", "intent.json", "diy.zol.com.cn.robots.txt"):
            (self.archive(html) / name).write_bytes(b"changed")
            with self.subTest(name=name), self.assertRaises(ValueError):
                zol.replay(self.root)

    def test_cli_no_partial_output(self):
        root = self.archive(page("<p>示例</p>"))
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ex:
            zol.main([str(root), "https://invalid.example"])
        self.assertEqual(ex.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
