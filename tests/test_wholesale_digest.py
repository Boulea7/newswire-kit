"""Dated movers vs a previous full list. Synthetic and offline."""
from contextlib import redirect_stdout
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import wholesale as w
from newswire import wholesale_digest as d

DAY = "2025-03-01"
AT = DAY + "T16:00:00+08:00"
STOP = DAY + "T22:00:00+08:00"
ROW = ('<tr><td>显卡</td><td><a href="/p/gpu-0000000001.html">样例 甲</a></td>'
       '<td>¥1,200</td><td>¥1,100</td><td class="nw-down">-8.3%</td></tr>')
HEAD = '<thead><tr><th>品类</th><th>型号</th><th>昨日</th><th>今日</th><th>幅度</th></tr></thead>'


def table(text):
    return '<table class="nw-tbl">' + HEAD + '<tbody>' + text + '</tbody></table>'


def page(body=table(ROW)):
    return (f'<title>{DAY} 电脑硬件渠道行情日报｜电脑报价网</title><time datetime="{DAY}">{DAY}</time>'
            f'<p>数据快照 {DAY} · 未税</p>' + body).encode()


def parse(raw, **kwargs):
    args = dict(day=DAY, observed=AT, cutoff=STOP, pin=sha256(raw).hexdigest())
    return d.parse(raw, **{**args, **kwargs})


def old(folder, name="样例 甲", number=1, price=1200, ask="", date="2025-02-28"):
    sizes = dict.fromkeys(w.CATEGORIES, 1)
    meta = dict(date=date, updated_at=date + " 12:00:00", cats=[dict(id=k, n=1) for k in sizes])
    docs = {w.META: meta}
    for cat, p, path in w.pages(sizes):
        item = dict(id=f"{cat}-{number:010d}", cat=cat, name=name, brand="样例厂", spec="16GB",
                    note="", price=price, prev=price, chg=0, ask=ask)
        docs[path] = dict(total=1, page=p, size=200, date=date, has_more=False, list=[item])
    raw = {k: w.compact(dict(ok=True, data=v)).encode() for k, v in docs.items()}
    raw[w.ROBOTS] = b"User-agent: *\nAllow: /\n"
    with patch.object(w, "now", return_value=datetime.fromisoformat(date + "T14:00:00+08:00")), \
            patch.object(w.time, "sleep"), patch.object(w, "request", side_effect=raw.__getitem__):
        w.capture(folder)


class Movers(unittest.TestCase):
    def test_prices(self):
        up = ROW.replace("gpu-", "ram-").replace("显卡", "内存").replace("1,100", "1,300")
        up = up.replace("-8.3", "+8.3").replace("nw-down", "nw-up")
        res = parse(page(table(ROW) + table(up)))
        self.assertEqual(res["counts"], {"not_checked": 2})
        self.assertEqual([a["difference"] for a in res["rows"]], [-100, 100])
        self.assertFalse(res["post_cutoff"])
        self.assertEqual(res["verified_checkout"], 0)

    def test_silent_and_duplicate_tables(self):
        for text in [table(ROW) * 2, table(ROW + ROW), "<script>" + table(ROW) + "</script>",
                     table(ROW).replace("昨日", "前年"), table(""), table(ROW).replace("</table>", "")]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(page(text))

    def test_amount_checks(self):
        for token, replacement in [("1,200", "12,00"), ("1,200", "0"), ("1,100", "1,200"),
                                   ("8.3", "8.4"), ("nw-down", "nw-up"), ("gpu-", "ssd-"),
                                   ("样例", "&#x202e;样例"), ("/p/", "https://example.org/p/")]:
            with self.subTest(pair=(token, replacement)), self.assertRaises(ValueError):
                parse(page(table(ROW.replace(token, replacement))))

    def test_clock_and_basis(self):
        self.assertTrue(parse(page(), observed=STOP)["post_cutoff"])
        for kwargs in [dict(day="2025-03-02"), dict(cutoff=DAY), dict(pin="0"*64),
                       dict(observed="2025-02-28T15:59:59Z"), dict(observed="2099-01-01T00:00:00Z")]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                parse(page(), **kwargs)
        for token in ["未税", "数据快照", "渠道行情日报", "datetime"]:
            with self.assertRaises(ValueError):
                parse(page().replace(token.encode(), b"x"))

    def test_previous_replay(self):
        cases = (({}, "same_id_name_price"), (dict(price=1199), "price_conflict"),
                 (dict(name="样例甲", number=2), "similar_name_other_id"),
                 (dict(name="样例 乙", number=2), "id_missing"), (dict(name="样例 乙"), "changed_name"),
                 (dict(ask="需询价"), "prior_held"))
        for inputs, expected in cases:
            with self.subTest(inputs=inputs), TemporaryDirectory() as t:
                p = Path(t) / "prior"
                old(p, **inputs)
                res = parse(page(), previous=p)
                self.assertEqual(res["counts"], {expected: 1})
                self.assertEqual(res["previous_receipt"], sha256((p/"receipt.json").read_bytes()).hexdigest())

    def test_no_bridge_or_tamper(self):
        with TemporaryDirectory() as t:
            for suffix in ["27", "28"]:
                p = Path(t) / suffix
                old(p, date="2025-02-"+suffix)
                if suffix == "28":
                    (p/"02.raw").write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    parse(page(), previous=p)

    def test_cli(self):
        with TemporaryDirectory() as t:
            f = Path(t)/"sample.html"
            f.write_bytes(page())
            with redirect_stdout(StringIO()) as dump:
                d.main([str(f), "--day", DAY, "--observed", AT, "--cutoff", STOP,
                        "--sha256", sha256(page()).hexdigest()])
            self.assertEqual(json.loads(dump.getvalue()), parse(page()))


if __name__ == "__main__":
    unittest.main()
