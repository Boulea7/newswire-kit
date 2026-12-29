import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from newswire import hardware_rss as rss

STOP = "2026-01-03T06:00:00Z"
LEAD = "<p>测试样机输入速度提升4倍，生成速度提升1.6倍。</p>"


class RevisionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def snapshot(self, minute, titles, body=LEAD):
        path = self.root / str(minute)
        items = []
        for n, title in enumerate(titles):
            url = f"https://news.mydrivers.com/1/123/{10000 + n}.htm"
            items.append(f"<item><link>{url}</link><guid>{url}</guid><title>{title}</title>"
                         "<pubDate>2026-01-03 12:55:01</pubDate>"
                         f"<description><![CDATA[{body}]]></description></item>")
        data = ("<rss><channel><title>快科技资讯_电脑配件</title>"
                f"<link>https://news.mydrivers.com</link>{''.join(items)}</channel></rss>").encode()
        with patch.object(rss.fetch, "fetch", return_value=(data, {"status": 200})), \
                patch.object(rss, "_stamp", return_value=f"2026-01-03T05:{minute:02}:00Z"):
            self.assertTrue(rss.capture("parts", path)["ok"])
        return path

    def test_lookup_one_literal_hit_without_promotion(self):
        text = "厂商给出的续航为间歇使用的结果，使用的是 ２ MB 内存样机。"
        body = (LEAD + "<p>官方续航有具体限制，连续工作时间仍需核对。</p>"
                + "<p>" + text + "</p><p hidden>其他续航报告测试结果需稍后另行公布。</p>")
        path = self.snapshot(1, ["样机续航"], body)
        key = rss.inspect(path, STOP)["index"][0][0]
        row = rss.inspect(path, STOP, show=key, find="续航", hit=2)
        self.assertEqual((row["read"], row["matched_paragraphs"], row["requested_hit"]), ("lookup", 2, 2))
        self.assertEqual(row["unread_candidates"], 2)
        self.assertFalse(row["verified_publish_time"])
        (found,) = row["excerpt"]
        self.assertEqual(found["text"], text)
        self.assertEqual(body.encode()[found["start"]:found["end"]], f"<p>{text}</p>".encode())
        self.assertEqual(rss.inspect(path, STOP, show=key, find="2 mb")["excerpt"], [found])
        for needle, hit, n in [(".*", 1, 0), ("续航", 3, 2), ("尚未披露", 1, 0)]:
            miss = rss.inspect(path, STOP, show=key, find=needle, hit=hit)
            self.assertEqual((miss["matched_paragraphs"], miss["excerpt"]), (n, []))

    def test_lookup_still_requires_receipt_and_query(self):
        path = self.snapshot(1, ["更正测试"])
        key = rss.inspect(path, STOP)["index"][0][0]
        for opts in (dict(hit=1), dict(find=" "), dict(find="产品", hit=0),
                     dict(find="产品", hit=True), dict(find="产品", hit=501),
                     dict(find="a" * 61), dict(find="字\n符"), dict(find="价格", follow=True),
                     dict(find="几代", note="本代更正")):
            with self.assertRaises(ValueError):
                rss.inspect(path, STOP, show=key, **opts)
        with self.assertRaises(ValueError):
            rss.inspect(path, STOP, find="实测")
        with self.assertRaises(ValueError):
            rss.inspect(path, "2026-01-03T05:01:00Z", show=key, find="输入")

    def test_revision_tracks_both_titles_and_preserves_index_triples(self):
        old = self.snapshot(1, ["显存测试", "报价", "显存清单", "显存现货", "无关"])
        new = self.snapshot(2, ["更正测试", "显存报价", "显存更换清单", "显存现货", "其他", "显存新品"])
        prior = rss.inspect(old, STOP)["index"]
        result = rss.inspect(new, STOP, previous=old, term="显存")
        self.assertEqual(result["counts"], {"same": 1, "revised": 4, "appeared": 1})
        self.assertEqual([title for _, _, title in result["index"]],
                         ["更正测试", "显存报价", "显存更换清单", "显存新品"])
        self.assertEqual(len(result["revisions"]), 3)
        for n, match in enumerate(("previous", "current", "both")):
            key, state, title = result["index"][n]
            self.assertEqual(state, "revised")
            self.assertEqual(result["revisions"][key], dict(previous_id=prior[n][0], term_match=match))
            self.assertEqual(rss.inspect(new, STOP, show=key)["title"], title)
            self.assertEqual(rss.inspect(old, STOP, show=prior[n][0])["title"], prior[n][2])
        all_rows = rss.inspect(new, STOP, previous=old)
        self.assertEqual(all_rows["revisions"][result["index"][0][0]], dict(previous_id=prior[0][0]))

    def test_short_correction_and_measure_with_utf8_offsets(self):
        body = LEAD + "<p>更正：实为1.6倍。</p><p>16GB。</p><p hidden>撤稿</p>"
        path = self.snapshot(1, ["样机测试"], body)
        key = rss.inspect(path, STOP)["index"][0][0]
        first = rss.inspect(path, STOP, show=key)
        self.assertEqual(first["eligible_paragraphs"], 3)
        self.assertEqual(first["correction_candidates"], 1)
        self.assertEqual(first["unread_corrections"], 0)
        self.assertIn("更正：实为1.6倍。", [p["text"] for p in first["excerpt"]])
        for p in first["excerpt"]:
            self.assertEqual(body.encode()[p["start"]:p["end"]], f'<p>{p["text"]}</p>'.encode())
        note = rss.inspect(path, STOP, show=key, note="输入1.6倍，生成4倍，显存16GB")
        self.assertEqual(note["figures"]["scope"], "description")
        self.assertFalse(note["figures"]["meaning_verified"])
        self.assertTrue(note["figures"]["has_numeric_overlap"])
        self.assertEqual(note["figures"]["not_located"], [])
        locations = note["figures"]["locations"]
        self.assertIn(len(LEAD.encode()), [p["start"] for p in locations if "1.6倍" in p["values"]])

    def test_follow_accounts_for_first_read_and_reports_remaining_retractions(self):
        body = "<p>" + "甲" * 900 + "</p><p>撤回</p><p>更正：1.6倍。</p>"
        path = self.snapshot(1, ["工程样机"], body)
        key = rss.inspect(path, STOP)["index"][0][0]
        first = rss.inspect(path, STOP, show=key)
        self.assertTrue(first["has_follow"])
        self.assertEqual((first["unread_candidates"], first["unread_corrections"]), (2, 2))
        second = rss.inspect(path, STOP, show=key, follow=True)
        self.assertEqual(second["excerpt"][0]["text"], "撤回")
        self.assertFalse(second["has_follow"])
        self.assertEqual((second["unread_candidates"], second["unread_corrections"]), (1, 1))
