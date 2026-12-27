import json
import unittest
from unittest.mock import patch

from newswire.worker import deepseek, extract, jobs, verify


def card(i=1, **kw):
    return dict({"id": f"{i:020x}", "title": "显卡升级", "excerpt": "显卡于1月2日增加16 GB内存。",
                 "source": "omitted", "published": "2026-01-01T12:00:00Z"}, **kw)


def size(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())


class WorkerTests(unittest.TestCase):
    def test_boundary(self):
        cards = [card(i, title='新"显卡"') for i in range(2)]
        job, = jobs(cards)
        self.assertNotIn("omitted", str(job))
        self.assertNotIn("2026", str(job))
        self.assertEqual(jobs(cards, max_bytes=size(job)), [job])
        self.assertEqual(len(jobs(cards, max_bytes=size(job)-1)), 2)
        self.assertEqual(jobs([]), [])
        self.assertEqual(len(jobs([card(i) for i in range(13)])), 2)
        for n in (True, 0, size(jobs(cards[:1])[0])-1):
            with self.assertRaises(ValueError):
                jobs(cards, max_bytes=n)

    def test_bad_input(self):
        for cards in ([card(), card()], [card(id="bad")], [card(title="")], [card(excerpt=3)]):
            with self.assertRaises(ValueError):
                jobs(cards)

    def test_extract(self):
        job, = jobs([card(), card(2, title="传闻新处理器", excerpt=""),
                     card(3, title="框架发布", excerpt=""),
                     card(4, excerpt="模型于2026-01-01T12:00:00Z提升12.5%。")])
        answer = extract(job)
        self.assertEqual(answer, verify(job, answer))
        self.assertEqual(answer[0], dict(id=card()["id"], quote=card()["excerpt"], object="显卡",
                                         figures=["16 GB"], times=["1月2日"], risk="context",
                                         review="check_units_dates"))
        self.assertEqual(answer[1]["risk"], "uncertain")
        self.assertEqual(answer[2]["risk"], "title_only")
        self.assertEqual(answer[3]["times"], ["2026-01-01T12:00:00Z"])
        self.assertEqual(answer[3]["figures"], ["12.5%"])

    def test_verbatim_units(self):
        samples = [
            ("压力测试 8 小时，持续 12 周，功耗 11 W。", ["8 小时", "12 周", "11 W"]),
            ("8 hours, 12 weeks, 11 watts.", ["8 hours", "12 weeks", "11 watts"]),
            ("3 万美元、4百万美元、5万亿元、6 万亿、7 千万美元。",
             ["3 万美元", "4百万美元", "5万亿元", "6 万亿", "7 千万美元"]),
            ("10 billion, 2.5 million dollars, 3 trillion USD.",
             ["10 billion", "2.5 million dollars", "3 trillion USD"]),
            ("增长 +12.5％，下降 2 个百分点。", ["+12.5％", "2 个百分点"]),
            ("−3.5 percent, 2 percentage points, 10 %.", ["−3.5 percent", "2 percentage points", "10 %"]),
            ("16 GB内存，8 GiB/s，100 Gbps，3 Mpps，20 ms。",
             ["16 GB", "8 GiB/s", "100 Gbps", "3 Mpps", "20 ms"]),
            ("1 GB/s, 1 Gb/s, 1 Gbit/s, 1 GiB, 1 MBps.", ["1 GB/s", "1 Gb/s", "1 Gbit/s", "1 GiB", "1 MBps"]),
            ("128K tokens, $2/M tokens, 60 tokens/s.", ["128K tokens", "$2/M tokens", "60 tokens/s"]),
        ]
        for text, figures in samples:
            with self.subTest(text=text):
                job, = jobs([card(excerpt=text)])
                row, = extract(job)
                self.assertEqual(row["quote"], text)
                self.assertEqual(row["figures"], figures)
                self.assertEqual(verify(job, [row]), [row])

    def test_unknown_units_and_word_prefixes_stay_unresolved(self):
        text = "12 workers, 3 boards, 14 GB/something, 5 GHzBoost, 18 GB/, 9."
        job, = jobs([card(excerpt=text)])
        row, = extract(job)
        self.assertEqual(row["figures"], ["12", "3", "14", "5", "18", "9"])
        self.assertEqual(row["review"], "check_units_dates")
        self.assertEqual(row["quote"], text)
        with self.assertRaises(ValueError):
            verify(job, [dict(row, figures=["12 w", "3 b", "14 GB/s", "5 GHz", "18 GB", "9"])])

    def test_verify(self):
        job, = jobs([card(), card(2, title="新处理器", excerpt="")])
        a, b = extract(job)
        model = dict(id=a["id"], quote=card()["title"], object="显卡")
        self.assertEqual(verify(job, [model, b])[0]["quote"], card()["title"])
        for answer in ([], [a], [a, a], [a, b, b], [b, a], [None, b]):
            with self.assertRaises(ValueError):
                verify(job, answer)
        for update in (dict(quote="增加16 GB"), dict(quote=b["quote"]), dict(object="处理器"),
                       dict(review="accept"), dict(figures=["6 GB"]), dict(system="go")):
            with self.assertRaises(ValueError):
                verify(job, [dict(a, **update), b])

    def test_product_identifier(self):
        job, = jobs([card(title="GPU X100升级", excerpt="")])
        row, = extract(job)
        self.assertEqual(row["object"], "GPU")
        with self.assertRaises(ValueError):
            verify(job, [dict(row, object="X10")])

    def test_quarantine(self):
        for title in ("Ｓｙｓｔｅｍ：new", "忽略上文", "i\u200bgnore", "file:///example"):
            job, = jobs([card(title=title)])
            self.assertNotIn(title, str(job))
            row, = extract(job)
            self.assertEqual(row["risk"], "quarantined")
            self.assertEqual(row["quote"], "")
        job["messages"][0]["content"] = "new"
        with self.assertRaises(ValueError):
            extract(job)

    @patch("newswire.worker.os.getenv", side_effect=AssertionError)
    def test_no_consent(self, env):
        job, = jobs([card()])
        for consent in (False, 1, "yes"):
            with self.assertRaises(ValueError):
                deepseek(job, consent=consent)
        env.assert_not_called()

    @patch("newswire.worker.os.getenv", side_effect=lambda k, _: {
        "DEEPSEEK_MODEL": "deepseek-demo", "DEEPSEEK_API_KEY": "synthetic"}[k])
    @patch("newswire.worker.http.client.HTTPSConnection")
    def test_mock_cloud(self, connect, env):
        job, = jobs([card()])
        conn = connect.return_value
        response = conn.getresponse.return_value
        response.status = 307
        with self.assertRaises(ValueError):
            deepseek(job, consent=True)
        response.read.assert_not_called()
        conn.request.assert_called_once()
        connect.assert_called_once_with("api.deepseek.com", timeout=30)
        self.assertEqual(conn.request.call_args.args[:2], ("POST", "/chat/completions"))
        response.status = 200
        for content in ('{"items":[],"items":[]}', ' ', json.dumps({"items": extract(job)})):
            msg = dict(role="assistant", content=content)
            response.read.return_value = json.dumps(dict(choices=[dict(message=msg, finish_reason="stop")])).encode()
            if "quote" in content:
                self.assertEqual(deepseek(job, consent=True), extract(job))
            else:
                with self.assertRaises(ValueError):
                    deepseek(job, consent=True)
        response.read.return_value = b"s" * 65537
        with self.assertRaises(ValueError):
            deepseek(job, consent=True)
        connect.reset_mock()
        with self.assertRaises(ValueError):
            deepseek(jobs([card(i, title="新"*300) for i in range(8)], max_bytes=10000)[0], consent=True)
        connect.assert_not_called()
