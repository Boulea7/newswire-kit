import json
import tempfile
import unittest
from pathlib import Path

from newswire import supply_dates as s

START = "2026-01-03T00:00:00+00:00"
URL = "/market/gpu.html"
ITEM = "/p/demo.html"
GROUP = "/p/group-gpu-demo.html"
ROW = '<tr><td><a href="/p/demo.html">甲</a></td><td>¥1,000</td><td>1</td></tr>'
BOARD = ('<h1>显卡价格行情</h1><div class="sub">行情统计截至 2026-01-03 · 2 个型号有统计记录</div>'
         '<table><thead><tr><th>型号</th><th>最新日均价</th><th>报价数</th></tr></thead>'
         '<tbody>' + ROW + ROW.replace(ITEM, GROUP).replace('>1<', '>2<') + '</tbody></table>')


def product(group):
    style, subtitle, label, trend, headers, n = (
        ("价格走势", "分组日均价走势 · ", "最新日均价（合并品牌）", "均价", ("当日均价", "报价数"), 2)
        if group else ("价格与行情", "", "最新报价（含税）", "报价", ("当日价格", "价格数"), 1))
    summary = ('最近报价日：<time datetime="2026-01-02">2026-01-02</time> · 覆盖 10 个在架型号'
               '</div><div><b>10</b><span>组内在架型号数</span></div>'
               '<div><b>¥1000</b><span>最新日均价</span>' if group else
               '成色：全新 · 在架记录更新日期：<time datetime="2026-01-01">2026-01-01</time>'
               '</div><div><b>1</b><span>最近报价日价格数</span>')
    return f"""
<div class="crumb"><a href="/">首页</a> / <a href="{URL}">显卡(GPU)</a> / 甲</div>
<h1>甲 {style}</h1><div class="sub">显卡(GPU) · {subtitle}行情统计截至 2026-01-02</div>
<div class="hero"><div class="price">¥1000<small>{label}</small></div>
<div class="sub">{summary}</div></div>
<h2>甲 近 7 天{trend}走势</h2>
<table><thead><tr><th>日期</th><th>{headers[0]}</th><th>{headers[1]}</th></tr></thead>
<tbody><tr><td>2026-01-02</td><td>¥1000</td><td>{n}</td></tr>
<tr><td>2026-01-01</td><td>¥900</td><td>—</td></tr></tbody></table>"""


def save(folder, pages, change=None):
    files, requests = {}, []

    def write(name, raw):
        (folder / name).write_bytes(raw)
        files[name] = s.digest(raw)

    for i, (path, text) in enumerate(pages):
        url = s.HOST + path
        raw = f'<link rel="canonical" href="{url}"><body>{text}</body>'.encode()
        write(f"{i}.html", raw)
        requests.append(dict(url=url, http=200, status="ok", mime="text/html", sha256=s.digest(raw),
                             server_date="Sat, 03 Jan 2026 00:00:00 GMT", start=START, end=START))
    if change:
        requests[0].update(change)
    write("requests.json", json.dumps(requests).encode())
    write("intent.json", json.dumps(dict(targets=[s.HOST + p for p, _ in pages], started_at=START)).encode())
    write("integrity.json", json.dumps(dict(files=files, available=START)).encode())


class Dates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = Path(tmp.name)
        self.d = self.b / "detail"
        self.d.mkdir()
        save(self.b, [(URL, BOARD)])
        save(self.d, [(ITEM, product(False)), (GROUP, product(True))])

    def check_day(self, target="2026-01-03", **kwargs):
        return s.review(self.b, self.d, target, **kwargs)

    def test_dates_and_audit(self):
        result = self.check_day(audit=True)
        self.assertEqual(result["counts"], {"stale": 2})
        self.assertFalse(result["publishable"])
        self.assertEqual(result["sources"]["d1"]["url"], s.HOST + GROUP)
        item, group = result["rows"].values()
        self.assertEqual(item["listing_day"], "2026-01-01")
        self.assertTrue(item["different_dates"])
        self.assertEqual(item["same_name_rows"], 2)
        self.assertEqual(group["ref"], "b0:2")
        self.assertEqual(group["kind"], "group_mean")
        self.assertEqual(group["n"], 2)
        self.assertNotIn("listing_day", group)
        self.assertEqual(group["excluded_no_count"], ["2026-01-01"])
        self.assertEqual(self.check_day("2026-01-02")["counts"], {"same_day": 2})
        self.assertEqual(self.check_day("2026-01-01")["counts"], {"future": 2})

    def test_price_day_and_knowledge_day(self):
        self.assertFalse(self.check_day("2026-01-02")["known_by_day_end"])
        self.assertTrue(self.check_day("2026-01-03")["known_by_day_end"])
        self.assertEqual(self.check_day()["available"], "2026-01-03T08:00:00+08:00")
        self.assertIn("合并品牌", self.check_day()["labels"]["group_mean"])

    def test_other_heading_and_attribute(self):
        for old, new in [("<table>", "<h2>乙 历史报价</h2><table>"),
                         ("<table>", "<table class='a' class='b'>"),
                         ("<table>", "<div><table>")]:
            save(self.d, [(ITEM, product(False).replace(old, new))])
            self.assertFalse(self.check_day()["rows"])

    def test_similar_names_never_join(self):
        second = ROW.replace(ITEM, GROUP).replace("甲", "三 星 PＲＯ").replace(">1<", ">2<")
        first = ROW.replace("甲", "三星pro")
        body = BOARD[:BOARD.index(ROW)] + first + second + "</tbody></table>"
        save(self.b, [(URL, body)])
        save(self.d, [(ITEM, product(False).replace("甲", "三星pro"))])
        row = self.check_day()["rows"]["d0"]
        self.assertNotIn("same_name_rows", row)
        self.assertEqual(row["check_other_rows"], ["b0:2"])
        self.assertEqual(row["ref"], "b0:1")
        save(self.d, [(ITEM, product(False).replace("甲", "三 星 PＲＯ"))])
        self.assertFalse(self.check_day()["rows"])

    def test_board_link(self):
        for row in (ROW * 2, ROW.replace(ITEM, "/p/unrelated.html"), ROW.replace("<tr>", "<tr hidden>"),
                    ROW.replace(">1<", ">—<"), ROW.replace("¥1,000", "¥1,00"), ROW.replace("甲", "乙")):
            with self.subTest(row=row):
                save(self.b, [(URL, BOARD.replace(ROW, row))])
                self.assertEqual(list(self.check_day()["rows"]), ["d1"])

    def test_detail_conflict(self):
        for old, new in (("¥1000", "¥1010"), ("<td>1", "<td>—"), ("<td>1", "<td>2"),
                         ("<td>2026-01-02", "<td>2026-01-03"), ("含税", "未税"),
                         ("<tbody>", '<tbody style="display:none">'), ("甲 价格", "乙 价格"),
                         ('datetime="2026-01-01"', 'datetime="2026-01-02"')):
            with self.subTest(new=new):
                save(self.d, [(ITEM, product(False).replace(old, new))])
                self.assertIn("d0", self.check_day()["failures"])

    def test_receipts(self):
        for change in ({"http": 403}, {"final_url": s.HOST + GROUP}, {"server_date": "bad"},
                       {"sha256": "0" * 64}, {"start": "2026-01-03"}):
            save(self.d, [(ITEM, product(False))], change)
            self.assertIn("d0", self.check_day()["failures"])
        with self.assertRaises(s.Rejected):
            self.check_day(cutoff="2026-01-02T00:00:00Z")
        (self.b / "requests.json").write_bytes(b"[]")
        with self.assertRaises(s.Rejected):
            self.check_day()
