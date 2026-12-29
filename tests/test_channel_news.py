"""Synthetic section fixtures. No access to the publisher, even during capture."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from newswire import channel_news as c

T = c.local_time("2025-04-01 08:00:00")
NOW = datetime.now(timezone.utc)
URL = c.ORIGIN + "/news/202504/7654321.html"
TITLE = "显卡更换显存批次，分货有调整"
ROBOTS = b"User-agent: *\nDisallow: /other\n"


def item(url=URL, title=TITLE, clock="2025-04-01 08:00:00"):
    return (
        f'<li class="selectpost"><div class="text"><a class="bt" href="{url}">{title}</a>'
        f'<div class="miaoshu">公开测试，供应有变</div><span class="time">{clock}</span></div></li>'
    )


def board(*rows, name="parts"):
    return (f"<title>{c.SECTIONS[name][1]}_栏目_3DM新闻</title>" + "".join(rows)).encode()


def story(*, update="2025-04-01T08:03:42", outlet="测试渠道"):
    meta = {"@id": URL, "title": TITLE + "_3DM单机", "pubDate": "2025-04-01T08:00:00"}
    if update is not None:
        meta["upDate"] = update
    raw = json.dumps(meta, ensure_ascii=False)[:-1] + ",}"
    return (
        f'<link rel="canonical" href="{URL}"><script type="application/ld+json">{raw}</script>'
        f'<h1 class="bt">{TITLE}</h1><div class="time">时间：<span>2025-04-01 08:00:00</span></div>'
        f'<span class="weibo">{outlet}</span><div class="news_warp_center">'
        "<p>据测试媒体报道，新一批芯片将在指定地区出售。三种不同规格的电路板不在同一时间交货。</p>"
        '<p><img alt="not text"></p><p>数量仍需厂商确认，终端实际的销售价格暂时未知。</p></div>'
        "<p>评论与广告不能进入正文。</p>"
    ).encode()


def page(raw, seen=T + timedelta(hours=1)):
    return c.inspect_list(raw, "parts", 1, seen)


class Reading(unittest.TestCase):
    def setUp(self):
        self.card = page(board(item()))["rows"][0]

    def test_round_trip(self):
        s = c.detail(story(), self.card, NOW)
        self.assertEqual(s["printed_outlet"], "测试渠道")
        self.assertFalse(s["mentions"])
        self.assertEqual(s["paragraphs"][0]["apparent_attributions"][0]["speaker"], "测试媒体")
        self.assertIn("distribution", s["unchecked_signals"])
        self.assertNotIn("评论", str(s))
        self.assertTrue(s["review_only"])
        self.assertEqual(len(s["paragraphs"]), 2)
        self.assertEqual(s["basis"], "assumed")
        self.assertEqual(len(s["paragraphs"][0]["sha256"]), 64)

    def test_list_noise(self):
        records = [
            item(),
            item(URL + "?p=99"),
            item(URL.replace("202504", "202503")),
            item(title="日报盘点"),
            item(clock="2025-04-01 10:30:59"),
            item(title="请先登录获取显卡消息"),
            item(title="<script>广告</script>"),
            item(title="<em hidden>不可见</em>"),
        ]
        result = page(board(*records))
        self.assertEqual(result["rows"], [dict(self.card, raw=c.sha256(board(*records)).hexdigest())])
        self.assertEqual(sum(result["rejected"].values()), len(records) - 1)

    def test_attribution_not_data(self):
        self.assertIsNone(c.ATTRIBUTION.search("作者提供了两个数据集和三个应用，供读者测试。"))
        self.assertEqual(
            c.ATTRIBUTION.search("文中提到，据外媒案例站披露，预计月底更新。")[1], "案例站"
        )

    def test_queue_deadlines(self):
        b = page(board(item(URL.replace("7654321", "7654322"), "显卡到达正常时刻"), item()))
        rows, conflicts = c.short_list([b, b], T, T + timedelta(hours=2))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["url"], URL)
        self.assertEqual(len(rows[0]["mirrors"]), 1)
        self.assertEqual(conflicts, [])
        self.assertFalse(c.short_list([b], T, T + timedelta(hours=1))[0])
        self.assertFalse(c.short_list([b], T + timedelta(seconds=1), NOW)[0])
        changed = page(board(item(title="与原文不同的显卡标题")))
        self.assertEqual(c.short_list([b, changed], T, NOW)[1], [URL])

    def test_fields_and_identity(self):
        for before, after in [
            ("时间：", ""),
            ('"@id"', '"url"'),
            ('"pubDate"', '"upDate"'),
            ("2025-04-01T08:00", "2025-04-01T08:02"),
            ("2025-04-01T08:03", "2025-04-01T06:03"),
            ("2025-04-01T08:03", "2099-04-01T08:03"),
            ("<h1", "<h2"),
            ("canonical", "lost"),
            ("<p>", "<p hidden>"),
            ("<p>", "<p><script></script>"),
            ("<p>", "<p>请先登录"),
            (URL, URL + "?foo"),
            ("<p>", "<div>无记录</div><p>"),
        ]:
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                c.detail(story().replace(before.encode(), after.encode(), 1), self.card, NOW)

    def test_bad_inputs(self):
        for bad in [
            b"",
            b"\xff",
            board(item(), name="technology"),
            b"login",
            board(item().replace("</li>", "")),
        ]:
            with self.assertRaises(ValueError):
                page(bad)
        for url in [
            "http://127.0.0.1",
            URL + "?redirect=x",
            c.ORIGIN + "/news_78_4/",
            URL.replace("game.", "game.evil."),
            URL.replace("202504", "202513"),
        ]:
            with self.assertRaises(ValueError):
                c._request(url)
        for n in [0, 4, True]:
            with self.assertRaises(ValueError):
                c.section_url("parts", n)


class Receipts(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "batch"
        self.start = NOW - timedelta(hours=12)
        self.end = NOW + timedelta(hours=1)
        self.responses = [ROBOTS, board(item()), board(item(), name="technology"), story()]
        sleeper = patch.object(c.time, "sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def collect(self, **kwargs):
        # A frozen reception time keeps the fixtures independent of the system date.
        with (
            patch.object(c, "_request", side_effect=self.responses) as request,
            patch.object(c, "datetime", wraps=datetime) as clock,
            patch.object(
                c.ledger,
                "now",
                side_effect=[c.ledger.stamp(T + timedelta(hours=6, seconds=i * 3)) for i in range(24)],
            ),
        ):
            clock.now.return_value = T + timedelta(hours=7)
            report = c.capture(self.folder, since=T, until=T + timedelta(hours=8), **kwargs)
            self.assertEqual(request.call_count, report["requests"])
        return report

    def test_pin_and_late_read(self):
        report = self.collect(budget=1)
        self.assertEqual(report["reviewed"], 1)
        self.assertEqual(report["queued"], 1)
        self.assertEqual(self.sleep.call_count, 3)
        with patch.object(c, "_request", side_effect=AssertionError):
            self.assertEqual(report, c.replay(self.folder, expected=report["sha256"]))
            for hours, key in [(7, "observed"), (6, "later_read"), (2, "later_read")]:
                later = c.replay(self.folder, asof=T + timedelta(hours=hours))
                self.assertEqual(later["diagnostic"][key], [URL])
            late = c.replay(self.folder, asof=T + timedelta(minutes=1))
            self.assertEqual(late["diagnostic"]["revision_unknown_or_late"], [URL])
        with self.assertRaises(ValueError):
            c.replay(self.folder, expected="0" * 64)
        (self.folder / "03.raw").write_bytes(b"altered")
        with self.assertRaises(ValueError):
            c.replay(self.folder)

    def test_blind_export_and_receipt_pacing(self):
        report = self.collect()
        self.assertTrue(report["bounds"]["parts"]["reaches_since"])
        self.assertEqual(report["coverage"], "partial_snapshot")
        params = dict(expected=report["sha256"], blind=True)
        inside = c.replay(self.folder, asof=T + timedelta(hours=7), **params)
        self.assertEqual(inside["items"][0]["url"], URL)
        for cutoff in [T + timedelta(hours=1), c.model.parse_time(report["available"])]:
            outside = c.replay(self.folder, asof=cutoff, **params)
            self.assertEqual(outside, {"review_only": True, "items": []})
            self.assertNotIn(URL, str(outside))
        with self.assertRaises(ValueError):
            c.replay(self.folder, asof=T + timedelta(hours=7), blind=True)
        plan, log, state, seal = [
            c.files.read(self.folder / (k + ".json")) for k in ("plan", "receipts", "review", "seal")
        ]
        log[1]["requested"] = log[0]["observed"]
        c.files.save(self.folder / "receipts.json", log)
        seal["sha256"] = c.ledger.fingerprint([plan, log, state, seal["available"]])
        c.files.save(self.folder / "seal.json", seal)
        with self.assertRaisesRegex(ValueError, "request receipt"):
            c.replay(self.folder)

    def test_budget_reserves_recent_and_skips_denials(self):
        policy, _ = c._rules(ROBOTS + b"Disallow: /news/202504/7654321.html\n")
        rows = [
            dict(
                url=URL.replace("7654321", str(7654321 + i)),
                printed=c.ledger.stamp(T + timedelta(minutes=i)),
            )
            for i in range(9)
        ]
        holds = []
        self.assertEqual(c._selection(rows, policy, 3, holds), [rows[1], rows[2], rows[-1]])
        self.assertEqual(holds, [[URL, "disallowed"]])

    def test_missing_revision(self):
        self.responses[-1] = story(update=None)
        self.collect()
        report = c.replay(self.folder, asof=T + timedelta(hours=1))
        self.assertEqual(report["diagnostic"]["revision_unknown_or_late"], [URL])

    def test_zero_detail(self):
        report = self.collect(budget=0)
        self.assertEqual(report["requests"], 3)
        self.assertEqual(report["reviewed"], 0)
        with self.assertRaises(FileExistsError):
            self.collect()

    def test_denial(self):
        self.responses[0] = b"User-agent: *\nDisallow: /\n"
        report = self.collect()
        self.assertEqual(report["requests"], 1)
        self.assertEqual(len(report["holds"]), 2)

    def test_rejected_rate(self):
        self.responses[0] = b"User-agent: *\nCrawl-delay: 90\n"
        self.assertEqual(self.collect()["holds"], [[c.ROBOTS, "policy"]])

    def test_http_stop(self):
        self.responses[1] = c.fetch.FetchError("do not retry", 429, 600)
        report = self.collect()
        self.assertEqual(report["requests"], 2)
        self.assertEqual(report["failed"][0]["retry_after"], 600)

    def test_deadline(self):
        fixed = c.ledger.stamp(T + timedelta(hours=6))
        late = c.ledger.stamp(T + timedelta(hours=8))
        for stamps in [[fixed, late], [fixed, fixed, late]]:
            with (
                patch.object(c, "_request", return_value=ROBOTS),
                patch.object(c, "datetime", wraps=datetime) as clock,
                patch.object(c.ledger, "now", side_effect=[*stamps, late]),
            ):
                clock.now.side_effect = [T + timedelta(hours=6), T + timedelta(hours=9)]
                report = c.capture(
                    self.folder / str(len(stamps)), since=T, until=T + timedelta(hours=8)
                )
                self.assertEqual(report["late"], 1)
                self.assertFalse(report["queued"])


if __name__ == "__main__":
    unittest.main()
