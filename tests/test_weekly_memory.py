"""Offline, invented two-quote series and interrupted sessions."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import weekly_memory as w, quote_http, market_quotes


T = datetime(2026, 1, 6, 4, tzinfo=timezone.utc)
POLICY = b"User-agent: *\nDisallow: /private\n"


def row(kind="ram", amount="101.00", delta="1.00", pct="1.00"):
    title = "DDR5 UDIMM 16GB 6000" if kind == "ram" else "SSD(PCIe 4.0) 2TB"
    link = '/price/ews/900000'
    return (f'<tr><th><a href="{link}">{title}</a></th><td><b>$</b>{amount}</td><td>{delta}</td>'
            f'<td>{pct}%</td><td>$100.00</td><td>$103.00</td><td>$96.00</td>'
            f'<td><a href="{link}"></a></td></tr>')


def doc(kind="ram", data=None, day="2026-01-06"):
    text = w.NAMES[kind]
    head = "".join(f"<th>{s}</th>" for s in w.HEADERS)
    return (f'<title>{text}(渠道)_报价中心_CFM闪存市场</title>'
            '<div class="price-box"><table class="price-table">unrelated</table></div>'
            f'<div class="price-box"><nav><div><a href="{w.CHANNEL[kind][len(w.MEMORY):]}">{text}(渠道市场)</a>'
            f'<span class="hb-box">$美元</span><div class="setup">{day} 11:00</div></div></nav>'
            f'<table class="price-table"><thead><tr>{head}</tr></thead><tbody>'
            f'{row(kind) if data is None else data}</tbody></table></div>'
            '每周二11:00 AM (GMT+8)更新，上一个报价周').encode()


class Parse(unittest.TestCase):
    def test_good_deltas(self):
        for amount, delta, cents in [("101.00", "+1.00", 100), ("96.01", "-3.99", -399), ("100.00", "0.00", 0)]:
            page = w.parse(doc(data=row("ram", amount, delta, delta)), "ram", T)
            self.assertEqual(page["rows"][0]["delta"], cents)
            self.assertEqual(page["quoted"], "2026-01-06T11:00:00+08:00")

    def test_no_silent_repairs(self):
        for old, new in [
            ("$美元", "人民币"), ("上周价", "低价"), ("DDR5 UDIMM", "LPDDR5"), ("11:00", "11:30"),
            ("渠道市场", "行业市场"), ("101.00", "100.00"), ("$100.00", "$0.00"), ("1.00%", "0.99%"),
            ("103.00", "100.99"), ("2026-01-06", "2026-01-07"), ("2026-01-06", "2026-01-13"),
            ('class="setup"', 'hidden class="setup"'), ("<td>", '<td colspan="2">'), ("GMT+8", "EST"),
            ("900000", "000000"), ('/price/ews/', '//account.example/'), ('1.00%', '-1.00%'),
            ("上一个报价周", "任意日期"), ('href="/price/ews/900000"', 'href="/price/ews/900001"')
        ]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                w.parse(doc().replace(old.encode(), new.encode(), 1), "ram", T)

    def test_duplicates_and_ambiguous_pages(self):
        for bad in [doc("ssd"), doc() * 2, doc(data=row() * 2), doc(data=""),
                    doc(data=row() + row().replace("900000", "900002")),
                    doc(data=row() + row().replace("16GB", "32GB")),
                    b"<script>" + doc() + b"</script>"]:
            with self.assertRaises(ValueError):
                w.parse(bad, "ram", T)

    def test_scope_before_any_request(self):
        with patch.object(w.fetch, "_Connection", side_effect=AssertionError):
            for wrong in ("", "https://www.chinaflashmarket.com/price/ews/900000",
                          w.SCOPE["ram"] + "?other", w.SCOPE["ssd"] + "/",
                          "https://www.chinaflashmarket.com.evil.example/price/ddrchannel",
                          market_quotes.ORIGIN + "/gpu-daily/"):
                with self.assertRaises(ValueError):
                    quote_http.get(wrong)


class Book(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "run"

    def take(self, answers=None):
        times = [w.ledger.stamp(T + timedelta(seconds=i * 5 + j)) for i in range(3) for j in range(3)]
        with (patch.object(w, "get", side_effect=answers or [POLICY, doc(), doc("ssd")]) as request,
              patch.object(w.ledger, "now", side_effect=times), patch.object(w.time, "sleep")):
            meta = w.capture(self.out)
            self.assertEqual([a.args[0] for a in request.call_args_list], list(w.SCOPE.values())[:meta["pages"]])
        self.pin = meta["sha256"]
        return meta

    def view(self, delta=15):
        return w.replay(self.out, self.pin, T + timedelta(seconds=delta))

    def test_cutoff_and_current(self):
        m = self.take()
        self.assertEqual(m["reason"], "end")
        self.assertEqual(self.view(7)["pages"], {})
        self.assertEqual(self.view(12)["missing"], ["ssd"])
        self.assertNotIn("PCIe", str(self.view(12)))
        actual = self.view(13)
        self.assertTrue(actual["aligned"])
        self.assertEqual(w.digest(actual)["pages"]["ssd"]["cards"][0][1:], [10100, 100, 9600, 10300])
        with self.assertRaises(FileExistsError):
            self.take()

    def test_do_not_reissue_old_news(self):
        self.take()
        at = w.digest(self.view(23 * 3600))
        self.assertTrue(at["pages"]["ram"]["cards"])
        for t, stage in [(23*3600+1, "earlier_week"), (8*86400, "check_date")]:
            view = self.view(t)
            self.assertEqual(view["pages"]["ram"]["freshness"], stage)
            self.assertFalse(w.digest(view)["pages"]["ram"]["cards"])
            self.assertTrue(view["pages"]["ram"]["rows"])

    def test_clocks_are_per_source_page(self):
        self.take([POLICY, doc(day="2025-12-30"), doc("ssd")])
        view = w.digest(self.view())
        self.assertFalse(view["aligned"])
        self.assertFalse(view["pages"]["ram"]["cards"])
        self.assertTrue(view["pages"]["ssd"]["cards"])

    def test_stop_without_future_status(self):
        m = self.take([POLICY, doc(), w.fetch.FetchError("slow", 429, 129)])
        self.assertEqual(m["reason"], "request")
        self.assertEqual(self.view()["missing"], ["ssd"])
        self.assertNotIn("429", str(self.view()))
        self.assertEqual(w.files.read(self.out / "receipt.json")["pages"][-1]["retry_after"], 129)

    def test_declined_scope(self):
        m = self.take([b"User-agent: *\nDisallow: /price/\n"])
        self.assertEqual((m["pages"], m["reason"]), (1, "robots"))
        self.assertEqual(self.view()["pages"], {})

    def test_bad_layout(self):
        self.assertEqual(self.take([POLICY, b"<title>Login</title>"])["reason"], "layout")
        self.assertEqual(self.view()["pages"], {})

    def test_bad_clock_or_tamper(self):
        self.take()
        with self.assertRaises(ValueError):
            w.replay(self.out, "0" * 64, T)
        orig = w.files.read(self.out / "receipt.json")
        orig["pages"][1]["started"] = orig["pages"][0]["saved"]
        raw = w.ledger.compact(orig).encode()
        (self.out / "receipt.json").write_bytes(raw)
        self.pin = sha256(raw).hexdigest()
        with self.assertRaisesRegex(ValueError, "clock"):
            self.view()

    def test_changed_page(self):
        self.take()
        (self.out / "ssd.raw").write_bytes(doc("ssd") + b" ")
        with self.assertRaisesRegex(ValueError, "file mismatch"):
            self.view()


if __name__ == "__main__":
    unittest.main()
