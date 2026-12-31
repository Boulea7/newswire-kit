import unittest

from newswire import paragraph_index as base
from newswire.paragraph_risk import index


class RiskTest(unittest.TestCase):
    def test_short(self):
        for n in range(1, 4):
            doc, = index({"title": "成品", "paragraphs": ["原文"] * n}, extra=2)["documents"]
            self.assertEqual(doc["added"], [])
            self.assertEqual(len(doc["paragraphs"]), n)

    def test_additive_and_reopen(self):
        source = {"title": "设备", "paragraphs": ["交付。", "通过验收。", "仅限甲组。",
                  "会员价另计。", "一旦环境改变，旧报告未必成立。", "0.03N、0.04N 和 0.05N。",
                  "会上还举行了演示。", "仍有人参加活动。"]}
        first = base.index(source)
        self.assertEqual(first, index(source, extra=0))
        for extra in (1, 2):
            packet = index(source, extra=extra)
            doc, = packet["documents"]
            self.assertEqual(doc["added"], [6, 5][:extra])
            self.assertEqual([p["n"] for p in doc["paragraphs"]], sorted([1, 2, 3, 4] + doc["added"]))
            self.assertNotIn("6", doc["omitted_cues"])
            self.assertEqual(base.reopen(source, packet["source_sha256"], doc["id"], [7])
                             ["documents"][0]["paragraphs"][0]["text"], "会上还举行了演示。")

    def test_no_forced_padding(self):
        src = {"title": "设备", "paragraphs": ["开篇。", "变动。", "背景资料。", "结束语。"]}
        self.assertEqual(index(src, extra=2)["documents"][0]["added"], [])
        for bad in (-1, True, 3):
            with self.assertRaises(ValueError):
                index(src, extra=bad)
        with self.assertRaises(ValueError):
            index(dict(src, http_status=429), extra=1)


if __name__ == "__main__":
    unittest.main()
