"""Public captures are opt-in. All responses here are tiny synthetic pages."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

from newswire import maker_stores as stores, supply_capture as c, supply_dates as dates

BOT = b"User-agent: *\nDisallow: /admin/\n"
STAMP = "2025-11-02"
MODEL = "SSD 2 T"
PATH = "/p/ssd-2-t-000001.html"


def page(url, body):
    return f'<title>quote</title><link rel="canonical" href="{url}"><body>{body}</body>'.encode()


def board(url):
    k = Path(url).stem
    return page(url, f"""<h1>{dates.MARKETS[k][0]}价格行情</h1>
<div class="sub">行情统计截至 {STAMP} · 1 个型号有统计记录</div>
<table><thead><tr><th>型号</th><th>最新日均价</th><th>报价数</th></tr></thead>
<tbody><tr><td><a href="{PATH if k == 'ssd' else '/p/' + k + '-other.html'}">
{MODEL if k == 'ssd' else k}</a></td><td>¥9,999</td><td>1</td></tr></tbody></table>""")


def detail(url):
    return page(url, f"""<div class="crumb"><a href="/">首页</a> /
<a href="/market/ssd.html">SSD(固态硬盘)</a> / {MODEL}</div>
<h1>{MODEL} 价格与行情</h1><div class="sub">SSD(固态硬盘) · 行情统计截至 {STAMP}</div>
<div class="hero"><div class="price">¥9,999<span>最新报价（含税）</span></div>
<div class="sub">成色：全新 · 在架记录更新日期：<time datetime="{STAMP}">{STAMP}</time></div>
<div><b>1</b><span>最近报价日价格数</span></div></div>
<h2>{MODEL} 近 7 天报价走势</h2>
<table><thead><tr><th>日期</th><th>当日价格</th><th>价格数</th></tr></thead>
<tbody><tr><td>{STAMP}</td><td>¥9,999</td><td>1</td></tr></tbody></table>""")


class OneShot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.b = Path(temp.name) / "boards"
        self.d = self.b.parent / "details"
        self.robots = BOT
        self.stopped = None
        self.calls = []
        self.read = patch.object(c, "request", side_effect=self.response)
        self.read.start()
        self.addCleanup(self.read.stop)
        wait = patch.object(c.time, "sleep")
        self.wait = wait.start()
        self.addCleanup(wait.stop)

    def response(self, url):
        self.calls.append(url)
        clock = format_datetime(c.now(), usegmt=True)
        if url in c.POLICY:
            return self.robots, "text/plain", clock
        if url == self.stopped:
            raise c.fetch.FetchError("hold", 429, 300)
        value = board(url) if url in c.BOARDS else detail(url)
        return value, "text/html", clock

    def test_cutoff_and_compact_menu(self):
        created = c.capture(self.b, c.BOARDS)
        self.assertEqual(created["pages"], 4)
        self.assertFalse(created["failures"])
        self.assertEqual(self.wait.call_count, 4)
        index = c.search(self.b, ["ＳＳＤ2Ｔ"], created["available"])
        self.assertEqual(index["hits"], 1)
        self.assertNotIn("9,999", c.pack(index))
        self.assertEqual(index["first"], [["b1:1", MODEL, "ssd", STAMP]])
        self.assertEqual(index["board_pin"], created["sha256"])
        with self.assertRaises(c.Rejected):
            c.search(self.b, ["ssd"], STAMP + "T08:00:00Z")
        for pin, refs in [("0" * 64, ["b1:1"]), (created["sha256"], ["b4:2"]),
                          (created["sha256"], ["b0:1", "b0:1"])]:
            with self.assertRaises(c.Rejected):
                c.selection(self.b, pin, refs)

    def test_bound_roundtrip(self):
        created = c.capture(self.b, c.BOARDS)
        targets, parent = c.selection(self.b, created["sha256"], ["b1:1"])
        self.assertEqual(targets, [dates.HOST + PATH])
        c.capture(self.d, targets, parent)
        result = dates.review(self.b, self.d, "2025-11-03", audit=True)
        self.assertEqual(result["failures"], {})
        self.assertEqual(result["rows"]["d0"]["state"], "stale")
        self.assertEqual(result["sources"]["d"]["selected"], ["b1:1"])
        self.assertFalse(result["publishable"])
        with self.assertRaises(FileExistsError):
            c.capture(self.d, targets, parent)
        bad = self.d.parent / "copy"
        c.capture(bad, targets, dict(parent, refs=["b2:1"]))
        wrong = dates.review(self.b, bad, STAMP)
        self.assertFalse(wrong["rows"])
        self.assertIn("wrong selected", wrong["failures"]["d0"])
        c.capture(self.d.parent / "other", targets, dict(parent, manifest="0" * 64))
        with self.assertRaises(c.Rejected):
            dates.review(self.b, self.d.parent / "other", STAMP)

    def test_stop_at_block(self):
        self.stopped = c.BOARDS[0]
        result = c.capture(self.b, c.BOARDS)
        self.assertEqual(result["pages"], 0)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(result["failures"][0]["http"], 429)
        self.assertEqual(json.loads((self.b / "requests.json").read_bytes())[1]["retry_after"], 300)
        self.robots = b"User-agent: *\nDisallow: /\n"
        self.calls.clear()
        self.assertFalse(c.capture(self.d, c.BOARDS)["pages"])
        self.assertEqual(self.calls, [dates.HOST + "/robots.txt"])

    def test_preview_and_scope(self):
        with redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(c.main(["stores"]), 0)
        self.assertEqual(json.loads(stream.getvalue())["preview"], list(c.STORES))
        self.assertFalse(self.calls)
        for url in (stores.TMALL, stores.HP, dates.HOST + "/api/private", dates.HOST + "/p/a.html?x=1"):
            with self.assertRaises(c.Rejected):
                c.capture(self.d, [url], {"x": "a"})
        self.assertFalse(self.d.exists())

    def test_maker_clock(self):
        def storefront(url):
            t = format_datetime(c.now(), usegmt=True)
            if url in c.POLICY:
                return BOT, "text/plain", t
            if url == stores.MAXSUN:
                return ("""<title>铭瑄</title><h1>在线商城</h1>
<div class="subchannel-content"><img usemap="#Maphezuo"
src="http://www.maxsun.com.cn/images/2015/dshezuo_01.jpg">
<map name="Maphezuo"><area shape="rect" coords="1,2,3,4"
href="https://mall.jd.com/index-12.html"></map></div>""".encode("gb18030"), "text/html", t)
            body = (f'<title>佰维存储</title><link rel="canonical" href="{url}">'
                    f'<div class="index-footer"><div><dt>友情链接</dt><dl><dd>'
                    f'<a href="{stores.HP}">HP惠普</a></dd></dl></div></div>')
            return body.encode(), "text/html", t

        with patch.object(c, "request", side_effect=storefront):
            created = c.capture(self.b, c.STORES)
        report = stores.review([self.b], created["available"])
        self.assertEqual(len(report["sources"]), 3)
        self.assertEqual(len(report["seeds"][stores.HP]), 2)
        with self.assertRaises(c.Rejected):
            stores.review([self.b], STAMP + "T08:00:00Z")
        with (self.b / "requests.json").open("ab") as out:
            out.write(b" ")
        with self.assertRaises(c.Rejected):
            stores.review([self.b], created["available"])
