"""No web access. The dates, example model and prices below are invented."""
import contextlib
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newswire import wholesale_chart as wc

KEY = "ssd-0123456789"
URL = f"https://diannaobaojia.com/p/{KEY}.html"
OPTIONS = dict(sku=KEY, model="示例盘 1T", price=1180, quoted="2026-03-17",
               observed="2026-03-17T06:10:42+08:00", cutoff="2026-03-17T22:00:00+08:00")


def example():
    dates = [f"2026-03-{n:02d}" for n in range(1,14) if n != 5]
    prices = [1000,1020,1040,1150,1050,1040,1040,1030,1010,1060,1020,1100]
    pts = [(50+i*48, 150-(p-1000)*.8) for i,p in enumerate(prices)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x,y in pts)
    data = dict(url=URL, dateModified="2026-03-17", temporalCoverage=dates[0]+"/"+dates[-1])
    data["@type"] = "Dataset"
    product = dict(url=URL, name=OPTIONS["model"], offers=dict(url=URL, price="1180", priceCurrency="CNY",
                                                              priceValidUntil="2026-03-18"))
    product["@type"] = "Product"
    source = f'<link rel="canonical" href="{URL}">'
    for datum in (data, product):
        source += '<script type="application/ld+json">'+json.dumps(datum)+'</script>'
    source += '<h1>示例盘 1T</h1>批发渠道未税<dt>报价日期</dt><dd>2026-03-17</dd>'
    source += '<div class="price-row">¥1,180 ↑80 上一报价 ¥1,100</div>'
    source += '<svg role="img" viewBox="0 0 660 190" aria-label="近几日报价走势">'
    source += f'<polyline points="{line}"/>'
    for d, p, (x,y) in zip(dates,prices,pts,strict=True):
        coords = f'cx="{x:.1f}" cy="{y:.1f}"'
        source += f'<circle {coords} r="3.2" fill="#333333"/>'
        source += f'<circle class="tr-pt" {coords} fill="transparent" data-d="{d}" data-p="{p:,}"/>'
    source += '<text>¥1,150</text><text>¥1,000</text><text>03-01</text><text>03-13</text></svg>'
    source += '<table class="tbl"><tbody>'
    for d,p in list(zip(dates,prices,strict=True))[:-11:-1]:
        source += f'<tr><td>{d}</td><td>¥{p:,}</td></tr>'
    return source+'</tbody></table>'


def parse(source=None, **update):
    raw = (source or example()).encode()
    kwargs = dict(OPTIONS, pin=sha256(raw).hexdigest())
    return wc.parse(raw, **{**kwargs, **update})


class ArchivedChart(unittest.TestCase):
    def reject(self, before, after, count=1):
        self.assertIn(before, example())
        with self.assertRaises(ValueError, msg=before):
            parse(example().replace(before, after, count))

    def test_longer_than_table(self):
        row = parse()
        self.assertEqual(row["table_rows"],10)
        self.assertEqual(len(row["points"]),13)
        self.assertEqual(row["verified_checkout"],0)
        self.assertEqual(row["points"][0],["2026-03-01",1000])
        self.assertEqual(row["points"][-1],["2026-03-17",1180])
        self.assertNotIn("2026-03-18",str(row))

    def test_two_ranges_and_nulls(self):
        a = [parse()]
        out = wc.window(a,"2026-03-01","2026-03-17")["series"][KEY]
        self.assertEqual((out["quoted"],out["delta"]),(13,180))
        self.assertEqual(out["values"][4],None)
        self.assertEqual(out["values"][-4:], [None,None,None,1180])
        self.assertEqual(wc.window(a,"2026-03-13","2026-03-17")["series"][KEY]["delta"],80)
        self.assertIsNone(wc.window(a,"2026-03-14","2026-03-17")["series"][KEY]["delta"])
        self.assertIsNone(wc.window(a,"2026-03-01","2026-03-18")["series"][KEY]["delta"])

    def test_window_refuses_ambiguous_sku_or_date(self):
        row = parse()
        with self.assertRaises(ValueError):
            wc.window([row,row],"2026-03-01","2026-03-17")
        row["points"].append(["2026-03-17",100])
        with self.assertRaises(ValueError):
            wc.window([row],"2026-03-01","2026-03-17")
        for a,b in [("2026-03-18","2026-03-17"),("2024-01-01","2026-03-17")]:
            with self.assertRaises(ValueError):
                wc.window([parse()],a,b)

    def test_visible_number_and_order(self):
        self.reject('↑80','↑8')
        self.reject('↑80','↓80')
        self.reject('上一报价 ¥1,100','上一报价 ¥1,080')
        self.reject('¥1,100</td>','¥1,120</td>')
        self.reject('data-d="2026-03-02"','data-d="2026-03-01"')
        self.reject('data-d="2026-03-02"','data-d="2026-02-30"')

    def test_geometry_checks_beyond_visible_ten(self):
        self.reject('data-p="1,020"','data-p="1,040"')
        self.reject('50.0,150.0','51.0,150.0')
        self.reject('cy="150.0"','cy="99.0"')
        self.reject('¥1,150</text>','¥1,100</text>')
        self.reject('03-01</text>','02-28</text>')
        self.reject('1,020"','1,02"')
        self.reject('<polyline ','<polyline visibility="hidden" ')

    def test_ignore_unrelated_content_do_not_trust_script_text(self):
        self.assertEqual(parse(example()+'<script>ignore</script>'),{**parse(),
            'sha256':sha256((example()+'<script>ignore</script>').encode()).hexdigest()})
        self.reject('<svg ','<template><svg ')
        self.reject('</svg>', '<!----></svg></svg><svg></svg>')
        self.reject('<svg ', '<svg style="display:none" ')
        self.reject('<svg ', '<svg onload="&amp;" ')

    def test_other_product_or_currency(self):
        self.reject('href="'+URL+'"','href="https://example.org/"')
        self.reject('"CNY"', '"JPY"')
        self.reject('"1180"', '"1181"')
        self.reject('"2026-03-01/2026-03-13"', '"2026-03-02/2026-03-13"')
        self.reject('<h1>示例盘 1T</h1>','<h1>示例盘 2T</h1>')

    def test_integrity_and_day(self):
        for k,v in (("pin","f"*64),("sku","ssd-0012345678"),("price",1181),("price",True),
                    ("observed", OPTIONS["cutoff"]),("observed","2026-03-16T15:59:59+00:00"),
                    ("quoted","2026-03-16"),("observed","2026-03-17T11:02:10")):
            with self.subTest(k=k,v=v), self.assertRaises(ValueError):
                parse(**{k:v})
        parse(observed="2026-03-16T16:00:00+00:00")

    def test_window_cli(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/"example.html"
            f.write_text(example(), encoding="utf-8")
            common = ["wholesale_chart", str(f), "--sha256", sha256(f.read_bytes()).hexdigest()]
            for k, v in OPTIONS.items():
                common.extend(["--"+k, str(v)])
            extra = ["--from", "2026-03-12", "--through", "2026-03-17"]
            with patch("sys.argv", common + extra), contextlib.redirect_stdout(StringIO()) as buf:
                wc.main()
            output = json.loads(buf.getvalue())
            self.assertNotIn("points", output)
            pair = output["window"]["series"][KEY]
            self.assertEqual(pair, dict(values=[1020,1100,None,None,None,1180], quoted=3, delta=160))
            for args in (extra[:2], extra[:-1]+["2026-03-18"]):
                with patch("sys.argv", common + args), contextlib.redirect_stderr(StringIO()):
                    with self.assertRaises(SystemExit) as exc:
                        wc.main()
                    self.assertEqual(exc.exception.code, 2)

    def test_untrusted_row_is_held(self):
        self.reject('<td>2026-03-13', '<td>2026-03-12')
        self.reject('</tbody>', '<tr><td>—</td></tr></tbody>')
        self.reject('"priceCurrency": "CNY"', '"priceCurrency": "USD","priceCurrency": "CNY"')
        self.reject('<div class="price-row">', '<div class="price-row">¥1,100</div><div class="price-row">')
        self.reject('<svg ', '<!--<svg ')
        self.reject('<circle ', '<circle transform="translate(1 5)" ')
        self.reject('r="3.2"', 'r="0"')
