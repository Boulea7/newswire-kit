"""Synthetic source HTML. All network and clock interactions in these tests are mocked."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newswire import market_quotes as mq

T = datetime(2026, 12, 29, 12, tzinfo=mq.CN)
A = "rtx-5070-ti"
B = "rtx-5060-ti-8gb"
NAME = "RTX 5070 Ti 16GB"
URL = mq.INDEX + A + "/"
POLICY = b"User-agent: *\nAllow: /\n"
HREF = f'<a href="/market/{A}/">{NAME}</a>'
LINK = f'<a href="/market/{B}/">RTX 5060 Ti 8GB 价格走势</a>'


def row(label, day, value, percent=False):
    item = f"2026-12-{day:02}"
    return (f'<tr><th>{label}</th><td><time datetime="{item}">{item}</time></td>'
            f'<td>¥{value}</td>' + ('<td>-5%</td>' if percent else '') + '</tr>')


def table(caption, rows, index=False):
    columns = ["型号及显存", "报价日期", "挂牌价", "较上笔"] if index else ["统计口径", "报价日期", "人民币"]
    headings = ''.join(f'<th>{x}</th>' for x in columns)
    return (f'<table><caption>{caption}</caption><thead><tr>{headings}</tr></thead>'
            '<tbody>' + ''.join(rows) + '</tbody></table>')


def shell(url, heading, html):
    return (f'<link rel="canonical" href="{url}"><main><h1>{heading}</h1>{html}</main>').encode()


def index():
    t = table("全新显卡最近报价", [row(HREF, 28, "9,700", True), row("RX 9070 GRE 12GB", 28, "100.11", True)], True)
    return shell(mq.INDEX, "显卡行情中心", t + HREF + LINK + '<a href="/gpu-daily/">other</a>')


def details(new=None, used=None):
    if new is None:
        new = [row(mq.DISPLAY, 28, '9,700'), row(mq.DISPLAY, 26, '9,800')]
    if used is None:
        used = [row('近7天均价', 28, '6,700.50'), row('近7天均价', 27, '6,800')]
    text = table("全新挂牌价 · 最近报价", new) if new else ''
    text += table("二手成交均价 · 最近报价", used) if used else ''
    return shell(URL, NAME + " 价格走势", f'<section aria-label="同规格行情">{text}</section>')


class Market(unittest.TestCase):
    def take(self, values=None, cap=1, pace=4):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'market'
        clock = iter(mq.ledger.stamp(T + timedelta(seconds=i * pace)) for i in range(40))
        with (patch.object(mq, 'get', side_effect=values or [POLICY, index(), details()]) as get,
              patch.object(mq.ledger, 'now', side_effect=clock),
              patch.object(mq.time, 'sleep') as sleep):
            report = mq.capture(self.folder, cap)
        self.sleep, self.get, self.pin = sleep, get, report['sha256']
        return report

    def replay(self, t=T + timedelta(minutes=2), day='2026-12-28'):
        return mq.replay(self.folder, self.pin, t, day)

    def test_both_series_and_radeon_summary(self):
        self.assertEqual(self.take()['reason'], 'end')
        self.assertEqual([c.args[0] for c in self.get.call_args_list], [mq.POLICY, mq.INDEX, URL])
        self.assertEqual(self.sleep.call_count, 2)
        card, rx = self.replay()['rows']
        self.assertEqual(card['origin'], URL)
        self.assertEqual(card["on_day"]['new']['status'], 'one')
        self.assertEqual(card["on_day"]['used']['delta_fen'], -9950)
        self.assertEqual(rx['origin'], mq.INDEX)
        self.assertEqual(rx['on_day']['new']['fen'], 10011)
        self.assertEqual(rx['on_day']['used'], {"status": "missing"})
        result = mq.digest(self.replay())
        self.assertEqual(len(result['cards']), 3)
        self.assertEqual(result['unquoted_series'], {'used': 1, 'new': 0})
        self.assertNotIn("observed", json.dumps(result))

    def test_cutoff_excludes_saved_exactly_at_boundary(self):
        self.take()
        early = mq.ledger.compact(self.replay(T + timedelta(seconds=20)))
        self.assertNotIn("RX 9070", early)
        self.assertNotIn("RTX 5070", early)
        before_save = self.replay(T + timedelta(seconds=32))
        self.assertNotIn(URL, mq.ledger.compact(before_save))
        self.assertNotIn('670050', mq.ledger.compact(before_save))
        self.assertEqual(before_save['rows'][0]['origin'], mq.INDEX)
        self.assertEqual(len(self.replay(T + timedelta(seconds=32.01))['rows'][0]["used"]), 2)

    def test_day_is_not_cutoff(self):
        self.take()
        view = self.replay(day="2026-12-27")
        self.assertEqual(len(view["rows"]), 1)
        self.assertNotIn("970000", json.dumps(view))
        self.assertNotIn("670050", json.dumps(view))
        self.assertEqual(view["rows"][0]["on_day"]["new"], {"status": "missing"})
        self.assertEqual(mq.digest(self.replay(day="2026-12-29"))["cards"], [])
        with self.assertRaises(ValueError):
            self.replay(day="2026-12-30")

    def test_conflict_holds_new_only(self):
        self.take([POLICY, index(), details([row(mq.DISPLAY, 28, '9,701')])])
        view = self.replay()
        self.assertIn("disagreement", view["held"][0]["reason"])
        self.assertNotIn("new", view['rows'][0])
        self.assertEqual(view['rows'][0]["on_day"]["used"]["window"], 7)

    def test_window_change_cannot_be_called_delta(self):
        self.take([POLICY, index(), details(used=[row("近7天均价", 28, 700), row("近30天均价", 27, 720)])])
        used = self.replay()['rows'][0]['on_day']['used']
        self.assertEqual(used['status'], 'window_changed')
        self.assertNotIn("delta_fen", used)

    def test_never_repair_missing_date(self):
        self.take([POLICY, index(), details([row(mq.DISPLAY, 27, '9,700')])])
        self.assertEqual(len(self.replay()['held']), 1)
        self.assertEqual(self.replay()['rows'][0]['on_day']['new']['status'], 'missing')

    def test_multiple_links_one_model(self):
        self.assertEqual(mq.directory(index()), {A: NAME, B: 'RTX 5060 Ti 8GB'})
        for value in (index().replace(b'16GB', b'8GB', 1), index().replace(b'Ti 8GB', b'Ti 16GB'),
                      index().replace(mq.INDEX.encode(), b'https://invalid.example/')):
            with self.assertRaises(ValueError):
                mq.directory(value)

    def test_alias_rejects_other_title(self):
        for data in (details().replace(b'16GB', b'8GB'), details().replace(b'5070', b'5080'),
                     details().replace(b'canonical', b'preload'), details().replace(b'<table>', b'<table hidden>')):
            with self.assertRaises(ValueError):
                mq.series(data, A, NAME, T)

    def test_unknown_rows(self):
        bad = [details([row(mq.DISPLAY, 30, 100)]), details([row(mq.DISPLAY, 28, '0')]),
               details([row(mq.DISPLAY, 28, '5,9')]), details([row(mq.DISPLAY, 28, '100~500')]),
               details([row(mq.DISPLAY, 28, 500)] * 2), details([row('建议售价', 28, 9)]),
               details(used=[row('约七天', 28, 7)]),
               details().replace(b'>2026-12-28<', b'>2026-12-27<'),
               details().replace(b'<td>', b'<td colspan="2">', 1)]
        for data in bad:
            with self.assertRaises(ValueError):
                mq.series(data, A, NAME, T)

    def test_no_request_for_bad_url_or_budget(self):
        for url in ['http://cdgpu.cn/market/', URL + "?go=1", mq.INDEX + "../x/", mq.ORIGIN + '/gpu-daily/']:
            with self.assertRaises(ValueError):
                mq.get(url)
        for v in (0, 33, -1, True, None):
            with self.assertRaises(ValueError):
                self.take(cap=v)

    def test_policy_or_error_stops(self):
        policy = b"User-agent: *\nDisallow: /market/rtx-5070-ti/\nCrawl-delay: 5"
        self.assertEqual(self.take([policy, index()], cap=2, pace=6)['reason'], 'robots')
        self.assertEqual(self.get.call_count, 2)
        self.assertGreaterEqual(self.sleep.call_args.args[0], 5)
        self.assertEqual(self.replay()['rows'][0]['origin'], mq.INDEX)

    def test_refusal_no_retry(self):
        self.assertEqual(self.take([POLICY, index(), mq.fetch.FetchError("stop", 429, 1800)], cap=2)
                         ['reason'], 'request')
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual(len(self.replay()['rows']), 2)
        self.assertEqual(json.loads((self.folder/'receipt.json').read_bytes())['pages'][-1]['retry_after'], 1800)

    def test_unreadable_policy(self):
        for data in [b'<html>', b'', POLICY+b'Crawl-delay: .1', POLICY+b'Request-rate: invalid']:
            with self.assertRaises(ValueError):
                mq.rules(data)
        self.assertEqual(self.take([b'not a policy'])['reason'], 'layout')
        self.assertEqual(self.replay()['rows'], [])

    def test_archive_and_pacing(self):
        self.take(pace=2)
        with self.assertRaisesRegex(ValueError, "pacing"):
            self.replay()

    def test_tamper_and_reuse(self):
        self.take()
        with self.assertRaises(FileExistsError):
            mq.capture(self.folder)
        (self.folder/'02.raw').write_bytes(details([], None))
        with self.assertRaisesRegex(ValueError, "drift"):
            self.replay()
        self.pin = '0'*64
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.replay()

    def test_never_use_symlink(self):
        self.take()
        target = self.folder/'01.raw'
        target.rename(self.folder/'other')
        target.symlink_to(self.folder/'other')
        with self.assertRaisesRegex(ValueError, "bad file"):
            self.replay()
