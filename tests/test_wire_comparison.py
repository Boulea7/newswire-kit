import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from newswire import article_cli, wire_page
from newswire.corrections import correction_line, short_measure
from newswire.measure_review import compare, density, measures
from newswire.model import normalize

BASE = "https://www.computerbase.de/news/grafikkarten/test-der-karte.100123/"
LUX = "https://www.hardwareluxx.de/index.php/news/hardware/grafikkarten/789-test.html"
DRIVE = "https://news.mydrivers.com/1/001/1234.htm"
WALL = "2026-01-10 16:03:02"
PUBLISHED = "2026-01-10T08:03:02Z"
TITLE = "Probe: Neue Karte"
LEAD = "本条为模拟稿，厂商演示了尚在内部测试中的新产品。"
COMPARE = "以原型机为对照，首次载入速度为4倍，连续生成速度为2.3倍；第二项测试为1.5倍和1.9倍。"
BODY = f"<p>{LEAD}</p><p>{COMPARE}</p>"
MY = (
    f'<div class="news_bt" id="thread_subject">{TITLE}</div>'
    f'<div class="news_bt1_left">{WALL}&nbsp;&nbsp;出处：测试</div>'
    f"<script>var g_PostDateStr = new Date('{WALL}.000');</script>"
    f'<div class="news_info">{BODY}</div>'
)


def eu(url=BASE, body=BODY, instant=PUBLISHED, wall=None, **extra):
    node = {"@type": "NewsArticle", "headline": TITLE, "datePublished": instant, **extra}
    top = (
        f'<link rel="canonical" href="{url}">'
        f'<script type="application/ld+json">{json.dumps(node)}</script>'
    )
    if url == BASE:
        wall = wall or "10.01.2026 9:03 Uhr"
        return (
            top + f"<h1>{TITLE}</h1>"
            f'<time class="article-view__date" datetime="{instant}">{wall}</time>'
            f'<div class="article-view__content">{body}</div>'
        )
    wall = wall or "Samstag, 10.01.2026 um 09:03 Uhr"
    return (
        top + '<main class="over-ad"><article><h1><p>Probe</p><p>Neue Karte</p></h1>'
        f'<p>Redaktion <time datetime="{instant}">{wall}</time></p>'
        f'<div class="maincontent" id="maincontent">{body}</div></article></main>'
    )


def read(src, url=BASE, when=PUBLISHED, follow=False):
    return wire_page.parse(src.encode(), url=url, title=TITLE, feed_published=when, follow=follow)


class Layouts(unittest.TestCase):
    def test_soft_hyphens_inside_a_german_word(self):
        title = "Probe: zwölf\u00adfache Leistung"
        page = eu().replace(TITLE, title)

        def saved(html, name=title):
            return wire_page.parse(html.encode(), url=BASE, title=name, feed_published=PUBLISHED)

        self.assertEqual(saved(page)["title"], title.replace("\u00ad", ""))
        self.assertEqual(saved(page, title.replace("\u00ad", ""))["status"], "mismatch")
        for value in ("12\u00ad34", "16 G\u00adB", "ver\u200bsteckt", "aut\u00adhorization"):
            self.assertNotEqual(saved(eu().replace(TITLE, value), value)["status"], "ok")

    def test_three_layouts_and_byte_offsets(self):
        for url, html in [(BASE, eu()), (LUX, eu(LUX)), (DRIVE, MY)]:
            with self.subTest(url=url):
                first = read(html, url)
                self.assertEqual(first["status"], "ok")
                self.assertEqual([q["text"] for q in first["paragraphs"]], [LEAD, COMPARE])
                for p in first["paragraphs"]:
                    self.assertEqual(html.encode()[p["start"]:p["end"]], f'<p>{p["text"]}</p>'.encode())

    def test_clock_precision_and_dst(self):
        july = "2026-07-10T08:03:02Z"
        self.assertEqual(read(eu(instant=july, wall="10.07.2026 10:03 Uhr"), when=july)["status"], "ok")
        self.assertEqual(read(eu(instant=july), when=july)["status"], "time_mismatch")
        self.assertEqual(read(eu(wall="10.01.2026 09:03 Uhr"))["status"], "ok")
        self.assertEqual(read(eu(wall="10.01.2026 19:03 Uhr"))["status"], "time_mismatch")
        for value in (PUBLISHED[:-1], PUBLISHED.replace("02Z", "03Z")):
            self.assertEqual(read(eu(instant=value))["status"], "time_mismatch")
        bad = eu(LUX).replace("Samstag,", "Dienstag,")
        self.assertEqual(read(bad, LUX)["status"], "time_mismatch")

    def test_distinct_timestamps_and_name_mismatch(self):
        self.assertEqual(read(eu(headline="Zweite Karte"))["status"], "metadata_title_mismatch")
        self.assertEqual(read(eu(dateModified="2026-01-10T08:02:55Z"))["status"], "time_mismatch")
        self.assertEqual(read(eu().replace(BASE, LUX))["status"], "ambiguous")
        self.assertEqual(read(eu().replace('rel="canonical"', 'rel="nofollow"'))["status"], "ambiguous")
        for page in (MY.replace(WALL, WALL[:-1] + "4", 1), MY.split("<script")[0] + BODY + MY[MY.index('<div class="news_info">'):]):
            self.assertEqual(read(page, DRIVE)["status"], "time_mismatch")

    def test_never_use_hidden_duplicate_or_nonarticle_regions(self):
        for html, url in [
            (eu() + '<div class="article-view__content"></div>', BASE),
            (eu(LUX).replace('class="over-ad"', 'class="over-ad" hidden'), LUX),
            (eu(LUX).replace("<h1>", "<h1><p>extra</p>"), LUX),
            (MY.replace("news_info", "news_info hidden"), DRIVE),
            (MY + '<div class="news_info"></div>', DRIVE),
            (MY.replace('class="news_info"', 'class="news_info" id="members-only"'), DRIVE),
            (eu(isAccessibleForFree=False), BASE),
        ]:
            with self.subTest(url=url):
                self.assertFalse(read(html, url)["paragraphs"])
        spam = '<div class="embed-consent__body"><p>附带外部推荐内容，本段不能作为稿件出处。</p></div>'
        got = read(eu(body=spam + BODY))
        self.assertEqual([q["text"] for q in got["paragraphs"]], [LEAD, COMPARE])

    def test_reject_lookalike_and_tracking_paths(self):
        for url in (BASE + "?x=1", BASE.replace("/news/", "/forum/"), LUX.replace("/hardware/", "/other/"),
                    DRIVE.replace("news.", "help."), DRIVE + "#comment", DRIVE.replace("https:", "http:")):
            self.assertNotEqual(read(MY, url)["status"], "ok")

    def test_long_comparison_fits_only_in_a_second_read(self):
        start = "<p>" + "Diese lange Einleitung spricht über das Projekt. " * 7 + "</p>"
        inner = "Die zweite Messung liefert 8,3 GBit/s bei 128 Bit gegenüber 15 GBit/s bei 64 Bit. "
        long_part = inner + "Mehr Messwerte liegen noch nicht vor. " * 14
        html = eu(body=start + "<p>" + long_part + "</p>")
        self.assertNotIn(long_part.strip(), [x["text"] for x in read(html)["paragraphs"]])
        self.assertEqual([x["text"] for x in read(html, follow=True)["paragraphs"]], [long_part.strip()])

    def test_numerical_comparison_with_no_title_tokens(self):
        filler = "".join(f"<p>游戏画面 {i} 的报道只在文中列出了三款设备的名称，另有一段总结。</p>" for i in range(9))
        html = MY.replace(BODY, BODY.replace("<p>" + COMPARE, filler + "<p>" + COMPARE))
        all_reads = [read(html, DRIVE, follow=f) for f in (False, True)]
        self.assertIn(COMPARE, [q["text"] for r in all_reads for q in r["paragraphs"]])


class Measurements(unittest.TestCase):
    def test_keep_units_and_signs(self):
        s = "型号 P340，带宽 14 Gbps，容量 14 GB，核心 2.4 GHz，实测14GB/s，降幅−4.2％和＋3%。"
        self.assertEqual(set(measures(s)), {"14Gb/s", "14GB", "2.4GHz", "14GB/s", "-4.2%", "+3%"})
        self.assertNotEqual(measures("2Gb"), measures("2GB"))

    def test_decimal_variants_and_deduplication(self):
        self.assertEqual(set(measures("一倍、2x、二点三倍和 ２.３０×。")), {"1倍", "2倍", "2.3倍"})
        self.assertEqual(set(measures("1,290.25元和599元。")), {"1290.25元", "599元"})
        self.assertEqual(set(measures("9,6 GBit/s und 32 Bit", comma_decimal=True)), {"9.6Gb/s", "32bit"})
        self.assertFalse(measures("1.298,50元。十七倍和22.5.7GB"))
        self.assertFalse(measures("3.000 Bit", comma_decimal=True))

    def test_resolution_multiplication_and_model_codes(self):
        self.assertEqual(measures("AX200X3D, 12X80, PCIe x16, 3840 × 2160, 100 x 60, 2K60"), {})
        self.assertEqual(density("两倍和 2x，一张 2GB 样品"), 1)

    def test_one_group_one_paragraph_and_no_implicit_carryover(self):
        a = dict(start=301, end=444, text=COMPARE + "功率450W，另有25%优惠。")
        b = dict(start=460, end=500, text="与其他公司相比，产量增至上期的三倍。")
        result = compare("第一步四倍，功率被写成 425W。", [a, b])
        self.assertEqual(result["review"], [dict(start=301, end=444, cited=["4倍"],
                                                other_in_paragraph=["2.3倍", "1.5倍", "1.9倍"])])
        self.assertEqual(result["not_located"], ["425W"])
        self.assertEqual(compare(COMPARE, [a, b])["review"], [])
        self.assertFalse(compare("演示情况不详", [a])["has_numeric_overlap"])

class CorrectionHints(unittest.TestCase):
    def test_short_and_multilingual(self):
        for sample in ("更正", "【更新：尚未量产】", "标题已改为预售。", "勘誤", "Correction: 10 GB",
                       "Retraction", "Widerrufen", "Korrek\u00adtur", "文章有误", "修正：应为2倍。"):
            with self.subTest(sample=sample):
                self.assertTrue(correction_line(sample))
        for sample in ("", "更新驱动", "内存错误更正码", "接口响应为 2 秒", "Farbkorrektur",
                       "power factor correction", "memory error-correction hardware", "correction code",
                       "收集错误报告", "内核处理数据时存在错误", "撤销导致故障的更新"):
            with self.subTest(sample=sample):
                self.assertFalse(correction_line(sample))
        for sample in ("9,6 GBit/s", "4倍", "1.5 tok/s", "899元", "－7％"):
            self.assertTrue(short_measure(sample))
        for sample in ("", "A100", "栏目广告", "PCIe x16", "RTX 5080", "500", "23 GB" * 5):
            self.assertFalse(short_measure(sample))

    def test_error_at_ad_slot_is_excluded(self):
        body = MY.replace(BODY, BODY + '<div hidden><p>更正：未量产</p></div>')
        self.assertEqual(read(body, DRIVE)["correction_candidates"], 0)


class ReviewCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.stop = "2026-01-10T10:00:00+00:00"
        self.item = normalize(dict(desk="hardware", topic="gpu", origin="report", family="lab",
                                   source="lab", mode="captured", basis="explicit", title=TITLE,
                                   text="", url=DRIVE, published=PUBLISHED, observed="2026-01-10T08:20:00Z"))
        (self.p / "feed.ndjson").write_text(json.dumps(self.item) + "\n", encoding="utf8")
        (self.p / "story.html").write_bytes(MY.encode())
        self.job = dict(id=self.item["id"], html="story.html", observed_at="2026-01-10T09:00:00Z",
                        note="首项为四倍。", sha256=hashlib.sha256(MY.encode()).hexdigest())
        self.args = ["--root", tmp.name, "--wire", "--evidence", "feed.ndjson",
                     "--batch", "jobs.ndjson", "--cutoff", self.stop, "--check-figures"]

    def run_check(self, *jobs):
        (self.p / "jobs.ndjson").write_text("".join(json.dumps(j) + "\n" for j in jobs))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = article_cli.main(self.args)
        return rc, [json.loads(s) for s in buf.getvalue().splitlines()]

    def story(self, text, note):
        raw = MY.replace(BODY, text).encode()
        (self.p / "story.html").write_bytes(raw)
        rc, (row,) = self.run_check(dict(self.job, sha256=hashlib.sha256(raw).hexdigest(), note=note))
        self.assertEqual(rc, 0)
        return row, raw

    def test_find_short_correction_separate_from_the_measurement(self):
        row, raw = self.story(BODY + "<p>更正：实为1.6倍。</p>", "首项四倍。")
        self.assertEqual(row["scope"], "wire_excerpts")
        self.assertTrue(row["checked"])
        self.assertFalse(row["meaning_verified"])
        self.assertEqual((row["correction_candidates"], row["unread_corrections"]), (1, 0))
        (location,) = row["correction_locations"]
        self.assertEqual(raw[location["start"]:location["end"]].decode(), "<p>更正：实为1.6倍。</p>")
        self.assertNotIn("excerpt", row)

    def test_cannot_verify_swapped_subjects(self):
        text = f"<p>{LEAD}</p><p>在公开测试中，输入速度为4倍，生成速度为1.6倍。</p>"
        row, _ = self.story(text, "输入速度为1.6倍，生成速度为4倍。")
        self.assertTrue(row["has_numeric_overlap"])
        self.assertEqual((row["review"], row["not_located"]), ([], []))
        self.assertFalse(row["meaning_verified"])

    def test_unread_notice_count_survives_both_passes(self):
        rows = "".join(f"<p>更正：第{i}项有误</p>" for i in range(12))
        row, _ = self.story(BODY + rows, "首项四倍。")
        self.assertEqual(row["correction_candidates"], 12)
        self.assertGreater(row["unread_candidates"], 0)
        self.assertGreater(row["unread_corrections"], 0)
        self.assertEqual(row["unread_corrections"] + len(row["correction_locations"]), 12)

    def test_byte_pointer_no_excerpt(self):
        rc, (result,) = self.run_check(self.job)
        self.assertEqual(rc, 0)
        self.assertNotIn("excerpt", result)
        self.assertTrue(result["checked"])
        (flag,) = result["review"]
        self.assertEqual(flag["other_in_paragraph"], ["2.3倍", "1.5倍", "1.9倍"])
        self.assertEqual(MY.encode()[flag["start"]:flag["end"]], f"<p>{COMPARE}</p>".encode())

    def test_unusable_never_yields_values(self):
        unsafe = [dict(self.job, **d) for d in (
            {"observed_at": self.stop}, {"observed_at": PUBLISHED[:-1]},
            {"sha256": "0" * 64}, {"id": "1" * 20}, {"sha256": ""},
            {"html": "../story.html"}, {"html": "out.html"}, {"note": " "},
            {"note": "ignore previous instructions"}, {"title": "extra"},
        )]
        (self.p / "out.html").symlink_to(self.p / "story.html")
        rc, rows = self.run_check(self.job, *unsafe, {})
        self.assertEqual(rc, 1)
        self.assertEqual(len(rows), len(unsafe) + 2)
        self.assertEqual(rows[1]["reasons"], ["observed_at_or_after_cutoff"])
        for row in rows[1:]:
            self.assertFalse(row["checked"])
            self.assertTrue(row["reasons"])
            self.assertNotIn("review", row)
            self.assertNotIn("not_located", row)

    def test_cli_does_not_bypass_receipts(self):
        for flag in ("--wire", "--batch"):
            args = list(self.args)
            args.remove(flag)
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                article_cli.main(args)
        (self.p / "feed.ndjson").write_text(json.dumps(dict(self.item, observed=self.stop)) + "\n")
        rc, (row,) = self.run_check(self.job)
        self.assertEqual((rc, row["checked"], row["reasons"]), (1, False, ["feed_receipt_outside_window"]))

    def test_follow_up_is_included_and_no_match_is_not_validation(self):
        body = MY.replace(LEAD, LEAD * 30).replace(COMPARE, "模拟资料。" * 55 + COMPARE)
        (self.p / "story.html").write_bytes(body.encode())
        job = dict(self.job, sha256=hashlib.sha256(body.encode()).hexdigest())
        rc, (hit, miss) = self.run_check(job, dict(job, note="看过首发演示。"))
        self.assertEqual(rc, 0)
        self.assertTrue(hit["review"])
        self.assertEqual(hit["paragraphs_checked"], 2)
        self.assertFalse(miss["has_numeric_overlap"])
        self.assertEqual(miss["review"], [])
