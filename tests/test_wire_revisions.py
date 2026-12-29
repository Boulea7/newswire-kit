"""Synthetic pages for editorial changes outside the usual article fields."""

import unittest

from newswire import wire_page

DRIVE = "https://news.mydrivers.com/1/001/1234.htm"
LUX = "https://www.hardwareluxx.de/index.php/news/hardware/grafikkarten/789-test.html"
FEED = "2026-01-10T08:03:02Z"
WALL = "2026-01-10 16:03:02"
UPDATE = "2026-01-11 12:00:00"
LEAD = "<p>演练稿称新款显卡在同一台测试机上提速4倍。</p>"


def drive(suffix="", *, meta="", more="", follow=False):
    html = (
        f'{meta}<div id="thread_subject" class="news_bt">显卡提速</div>'
        f'<div class="news_bt1_left">{WALL}&nbsp;出处：测试{suffix}</div>'
        f"<script>var g_PostDateStr = new Date('{WALL}.000');</script>"
        f'<div class="news_info">{LEAD}{more}</div>'
    )
    return wire_page.parse(html.encode(), url=DRIVE, title="显卡提速", feed_published=FEED, follow=follow)


def lux(heading):
    html = (
        f'<link rel="canonical" href="{LUX}">'
        '<script type="application/ld+json">{"@type":"NewsArticle",'
        '"headline":"Probe: Neue Karte","datePublished":"2026-01-10T08:03:02Z"}</script>'
        f'<main class="over-ad"><article><h1>{heading}</h1>'
        f'<time datetime="{FEED}">Samstag, 10.01.2026 um 09:03 Uhr</time>'
        f'<div class="maincontent" id="maincontent">{LEAD}</div></article></main>'
    )
    return wire_page.parse(html.encode(), url=LUX, title="Probe: Neue Karte", feed_published=FEED)


class WireRevisions(unittest.TestCase):
    def test_update_after_attribution_preserves_publication(self):
        for suffix in (f" 更新：{UPDATE}", f"<span>最后更新时间: {UPDATE}</span>"):
            with self.subTest(suffix=suffix):
                result = drive(suffix)
                self.assertEqual(result["status"], "ok")
                self.assertEqual(result["published"], "2026-01-10T16:03:02+08:00")
                self.assertEqual(result["modified"], "2026-01-11T12:00:00+08:00")

    def test_duplicate_updates_agree_across_offsets(self):
        meta = '<meta property="article:modified_time" content="2026-01-11T04:00:00Z">'
        suffix = f" 更新：{UPDATE} 更新于 {UPDATE}"
        self.assertEqual(drive(suffix, meta=meta)["modified"], "2026-01-11T12:00:00+08:00")
        result = drive(suffix, meta=meta.replace("04:", "05:"))
        self.assertEqual(result["status"], "time_mismatch")
        self.assertIn("modified_conflict", result["warnings"])

    def test_ambiguous_or_invalid_clocks(self):
        for suffix in (
            f" {UPDATE}", f" 更新：{UPDATE} 13:00", f" 更新：{UPDATE} 更新：{WALL}",
            " 更新：2026-01-10 16:03:01", " 更新：2026-02-30 12:00:00", " 更新：待查",
            " 更新：2026-01-11 12:00", " 编辑于 2026/01/11", f" 更新：{UPDATE}Z", f" 更新：{UPDATE} UTC",
        ):
            with self.subTest(suffix=suffix):
                result = drive(suffix)
                self.assertEqual(result["status"], "time_mismatch")
                self.assertFalse(result["paragraphs"])

    def test_extra_visible_text_outside_heading_lines(self):
        lines = "<p>Probe</p><p>Neue Karte</p>"
        for heading in (
            "Widerrufen " + lines, lines + "<strong>Widerrufen</strong>",
            lines.replace("</p><p>", "</p><span><em>Widerrufen</em></span><p>"),
        ):
            with self.subTest(heading=heading):
                result = lux(heading)
                self.assertEqual(result["status"], "mismatch")
                self.assertFalse(result["paragraphs"])
        clean = " <span hidden>hidden</span><p>Probe</p>\n<p>Neue <i>Karte</i></p> "
        self.assertEqual(lux(clean)["status"], "ok")

    def test_revisions_with_no_topic_match_are_read_first_and_counted(self):
        more = (
            "<p>新款显卡预计下月交付，具体日期仍需确认。</p>"
            "<p>显卡的销售情况取决于产能，尚未获得订单。</p>"
            "<p>更正：实为1.6倍。</p><p>勘误</p><p>撤回</p><p hidden>撤稿</p>"
        )
        first = drive(more=more)
        self.assertEqual(first["correction_candidates"], 3)
        self.assertEqual([p["text"] for p in first["paragraphs"]][1:], ["更正：实为1.6倍。", "勘误"])
        self.assertIn("撤回", [p["text"] for p in drive(more=more, follow=True)["paragraphs"]])

    def test_short_measure_is_not_itself_a_correction(self):
        result = drive(more="<p>1.6倍。</p>")
        self.assertEqual(result["correction_candidates"], 0)
        self.assertEqual(result["paragraphs"][-1]["text"], "1.6倍。")
