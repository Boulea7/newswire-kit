"""Offline fixtures. Two price columns, one stock label, no purchase."""
from datetime import datetime, timezone
from email.utils import format_datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire.dealer_table import (LIST, DETAIL, digest, parse_list, review)


ROW = """<tr><td></td><td class="model-col" data-model="M 8G Ti" data-price="415">M 8G Ti</td>
<td class="spec-sum-col" data-summary="G Ti / 8G / MEM / 黑色"></td><td>示例</td>
<td>¥415<span class="pt-tag" data-id="80" data-cat="gcard" data-diff="-5" data-state="down"></span></td>
<td>¥520</td><td><span class="stock-status">少量</span></td><td>-</td>
<td><a class="btn-detail" href="/index/gcard/detail?id=80">详情</a></td></tr>"""
HEADERS = ("图片 显卡型号↕ 规格摘要 别名 单价↕ 含税单价 库存状态 活动&备注 操作").split()
LIST_HTML = ('<span class="update-time">报价更新时间：2025-03-01 12:34</span>'
             '<span class="mt-count">共 1 条</span><table class="param-table"><tr>'
             + "".join(f"<th>{s}</th>" for s in HEADERS) + "</tr>" + ROW + "</table>")
DETAIL_HTML = ('<h1 class="product-title">M 8G Ti</h1><div class="price-label">单价</div>'
               '<div class="price-value">¥415</div><div class="price-label">含税单价</div>'
               '<div class="price-value">¥520</div>' + "".join(
                   f'<div class="param-item"><span class="pl">{k}</span><span class="pv">{v}</span></div>'
                   for k,v in [("GPU型号","G Ti"),("显存容量","8G"),("显存类型","MEM"),("库存状态","少量")]))
NOW = datetime(2025, 3, 2, 10, tzinfo=timezone.utc)
STOP = "2025-03-02T10:00:01+00:00"


def archive(root, url, html, *, corrupt=False):
    root.mkdir()
    page = html.encode()
    t = NOW.isoformat()
    row = dict(url=url, start=t, end=t, http=200, server_date=format_datetime(NOW, usegmt=True),
               mime="text/html", sha256="0"*64 if corrupt else digest(page), status="ok")
    requests = json.dumps([row]).encode()
    (root/"0.html").write_bytes(page)
    (root/"requests.json").write_bytes(requests)
    sig = {"0.html":digest(page), "requests.json":digest(requests)}
    (root/"integrity.json").write_text(json.dumps(dict(files=sig, available=t)))
    return root


class TestDealer(unittest.TestCase):
    def setUp(self):
        base = TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.base = Path(base.name)
        self.goods = archive(self.base/"table", LIST, LIST_HTML)

    def test_linked(self):
        ref = archive(self.base/"doc", DETAIL+"80", DETAIL_HTML)
        result = review(self.goods, STOP, [ref])
        row, = result["rows"]
        self.assertTrue(row["detail_checked"])
        self.assertEqual(result["stock_labels"], {"少量":1})
        self.assertIsNone(result["update_timezone"])
        self.assertEqual((row["unit_cny"], row["tax_included_cny"]), (415, 520))
        self.assertIsNone(row["checkout_cny"])
        self.assertIsNone(row["available_to_order"])
        self.assertNotIn("day_delta",row)

    def test_optional_detail(self):
        row, = review(self.goods, STOP)["rows"]
        self.assertFalse(row["detail_checked"])

    def test_reject_inconsistencies(self):
        for i,(a,b) in enumerate([("8G</span>", "16G</span>"), ("¥520", "¥521"), ("少量","充足"),
                                   ("G Ti</span>","G</span>"),("M 8G Ti", "M 8G")]):
            with self.subTest(a=a),self.assertRaises(ValueError):
                ref = archive(self.base/str(i), DETAIL+"80", DETAIL_HTML.replace(a,b))
                review(self.goods,STOP,[ref])

    def test_reject_ambiguity(self):
        for s in (LIST_HTML.replace("含税单价","单价"), LIST_HTML.replace("¥415","¥500"),
                  LIST_HTML.replace("¥520","¥350"), LIST_HTML.replace("共 1","共 2"),
                  LIST_HTML.replace("id=80","id=81"), LIST_HTML.replace(ROW,ROW*2).replace("共 1","共 2"),
                  LIST_HTML.replace("¥520","¥520 ¥500"), LIST_HTML.replace("¥520","¥520.95")):
            with self.assertRaises(ValueError):
                parse_list(s.encode())

    def test_reject_receipt(self):
        with self.assertRaises(ValueError):
            review(self.goods,NOW.isoformat())
        with self.assertRaises(ValueError):
            review(archive(self.base/"bad",LIST,LIST_HTML,corrupt=True),STOP)
        with self.assertRaises(ValueError):
            review(archive(self.base/"future",LIST,LIST_HTML.replace("2025-03-01","2025-03-04")),STOP)
        with self.assertRaises(ValueError):
            review(self.goods,STOP,[archive(self.base/"mismatch",DETAIL+"81",DETAIL_HTML)])
