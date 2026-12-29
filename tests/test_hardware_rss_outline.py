import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from newswire import hardware_rss as rss
from newswire import paragraph_finder as finder

PUBLIC = "2026-06-03T05:10:00Z"
CUTOFF = "2026-06-03T05:10:01Z"
Q = "最长续航是在什么使用条件下测的？"
BODY = [
    "这是一篇帮助编辑测试抽取功能的模拟稿件。",
    "新款样机提供蓝色和银色两种外观，暂未公布定价。",
    "开发团队将在本周末参加相关的行业交流会议。",
    "厂商说明，续航测试采用间歇使用条件，每天只开机三小时。",
    "在另一轮测试中，这款样机的顺序写入速度为920MB/s。",
]


class SearchTest(unittest.TestCase):
    def test_rank_works_locally_and_can_return_no_choice(self):
        self.assertEqual(finder.rank(Q, BODY)[0], 3)
        self.assertEqual(finder.rank("有写入速度吗", BODY)[0], 4)
        self.assertEqual(finder.rank("偏振镜", BODY), [])
        self.assertEqual(finder.rank("相机", []), [])

    def test_single_hint_per_original_paragraph(self):
        source = BODY + ["超长词" * 180, "11.1MB/s 和 921GB", "4倍"]
        answer = finder.hints(source)
        self.assertEqual(len(answer), len(source))
        self.assertIn("间歇", answer[3])
        self.assertTrue(all(0 < len(x) <= 19 for x in answer))
        self.assertEqual(answer, finder.hints(list(source)))


class OutlineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "saved"
        self.paragraphs = BODY + [f"第{i}段是其他模拟稿，用于验证分段索引是否稳定。" for i in range(32)]
        self.html = "".join(f"<p>{p}</p>" for p in self.paragraphs)
        url = "https://news.mydrivers.com/1/002/1234.htm"
        raw = ("<rss><channel><title>快科技资讯_电脑配件</title><link>https://news.mydrivers.com</link>"
               f"<item><title>测试稿</title><link>{url}</link><guid>{url}</guid>"
               f"<pubDate>2026-06-03 12:55:01</pubDate><description><![CDATA[{self.html}]]></description>"
               "</item></channel></rss>").encode()
        with patch.object(rss.fetch, "fetch", return_value=(raw, {"status": 200})), \
                patch.object(rss, "_stamp", return_value=PUBLIC):
            self.assertTrue(rss.capture("parts", self.path)["ok"])
        self.id = rss.inspect(self.path, CUTOFF)["index"][0][0]

    def read(self, **options):
        return rss.inspect(self.path, CUTOFF, show=self.id, **options)

    def test_read_one_whole_paragraph_and_original_byte_offsets(self):
        start = self.read(outline=0)
        end = self.read(outline=start["next_start"])
        self.assertEqual(start["index_base"], 0)
        self.assertEqual(start["next_start"], 32)
        self.assertIsNone(end["next_start"])
        self.assertEqual(start["outline"] + end["outline"], finder.hints(self.paragraphs))
        self.assertFalse(start["meaning_verified"])
        self.assertFalse(start["verified_publish_time"])
        self.assertEqual(start["excerpt"], [])
        self.assertEqual(start["unread_candidates"], len(self.paragraphs))
        for i in (0, 3, 32, 36):
            item = self.read(pick=i)
            self.assertEqual(item["indices"], [i])
            self.assertEqual(item["description_sha256"], start["description_sha256"])
            (raw,) = item["excerpt"]
            self.assertEqual(raw["text"], self.paragraphs[i])
            self.assertEqual(self.html.encode()[raw["start"]:raw["end"]], f'<p>{raw["text"]}</p>'.encode())

    def test_question_is_a_locator_only(self):
        result = self.read(ask=Q)
        self.assertFalse(result["meaning_verified"])
        self.assertIn(3, result["indices"])
        self.assertLessEqual(len(result["excerpt"]), 2)
        self.assertLessEqual(sum(len(x["text"]) for x in result["excerpt"]), 900)
        self.assertFalse(self.read(ask="偏振镜")["excerpt"])
        self.assertNotIn(Q, json.dumps(result, ensure_ascii=False))

    def test_invalid_requests_cannot_fall_back_to_first_read(self):
        for opts in (dict(pick=True), dict(pick=-1), dict(pick=37), dict(outline=37), dict(outline=False),
                     dict(outline=-1), dict(ask=" "), dict(ask=1), dict(ask="汉"*121),
                     dict(ask="a\nb"), dict(ask=Q, follow=True), dict(ask=Q, pick=2),
                     dict(ask=Q, outline=0), dict(pick=0, outline=1), dict(outline=0, hit=1),
                     dict(outline=0, find="测试"), dict(pick=1, note="检查")):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.read(**opts)
        for opts in (dict(pick=1), dict(outline=0), dict(ask=Q)):
            with self.assertRaises(ValueError):
                rss.inspect(self.path, CUTOFF, **opts)
            with self.assertRaises(ValueError):
                rss.inspect(self.path, PUBLIC, show=self.id, **opts)

    def test_large_article_bounded_also_when_both_match(self):
        p = [dict(text="书签" * 360), dict(text="另一项书签" * 102)]
        fields, got = rss._locate(p, outline=None, pick=None, ask="书签")
        self.assertEqual(fields["ranked"], 2)
        self.assertEqual(len(got), 1)

    def test_cli_default_outline_and_zero_pick(self):
        for args, mode in [(["--outline"], "outline"), (["--pick", "0"], "pick"), (["--ask", Q], "ask")]:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = rss.main(["inspect", str(self.path), "--cutoff", CUTOFF, "--show", self.id] + args)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["read"], mode)
