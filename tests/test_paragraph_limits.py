import unittest
from copy import deepcopy

from newswire import paragraph_limits as limits


class LimitsTest(unittest.TestCase):
    def setUp(self):
        self.a = "尽管前景明朗，团队仍有疑虑。"
        self.source = {"title": "供货", "paragraphs": ["介绍供应情况。"] * 5 + [
            self.a, "《尽管如此》", "Subject to approval.", "团队曾经到访现场。", "表格到此结束。"]}

    def test_cues(self):
        for text, cue in [
            ("Ｄｅｓｐｉｔｅ严寒", "concession"), ("原文中This isn’t settled.", "denial"),
            ("No evidence was provided.", "denial"), ("Subject to approval.", "condition"),
            ("若非现场核对，无法确认。", "denial"), ("Only if verified.", "condition"),
            ("尚待核准，不过已有意向。", "turn"), ("谨防误解。", "warning"),
            ("Prior to the trial.", "context"), ("Contrary reports refuted the result.", "denial")
        ]:
            self.assertIn(cue, limits._signals(limits._normalize(text)))
        for text in ("冷却后退却", "Butterfly motif", "not only new", "May 2020", "gift wrap"):
            self.assertFalse(limits._signals(limits._normalize(text)))

    def test_additive_depth_and_reopen(self):
        source = deepcopy(self.source)
        old, = limits.risk.index(source, extra=2)["documents"]
        prior = {p["n"] for p in old["paragraphs"]}
        for depth in (0, 1, 2):
            packet = limits.index(source, depth=depth)
            doc, = packet["documents"]
            selected = [p["n"] for p in doc["paragraphs"]]
            self.assertEqual(doc.get("limit_added", []), [6, 8][:depth])
            self.assertEqual(selected, sorted(prior.union([6, 8][:depth])))
            self.assertNotIn("7", doc["limit_cues"])
            self.assertIn("9", doc["limit_cues"])
            self.assertFalse(set(map(str, selected)).intersection(doc["omitted_cues"]))
            self.assertEqual(doc["added"], old["added"])
            self.assertEqual(doc["id"], old["id"])
            reopened = limits.risk.base.reopen(source, packet["source_sha256"], doc["id"], selected)
            self.assertEqual(doc["paragraphs"], reopened["documents"][0]["paragraphs"])
            prior = set(selected)
        self.assertEqual(source, self.source)
        with self.assertRaises(ValueError):
            limits.risk.base.reopen(dict(source, title="新稿"), packet["source_sha256"], doc["id"], [6])

    def test_text_budget(self):
        for budget, wanted in ((0, []), (len(self.a.encode()) - 1, [8]), (len(self.a.encode()), [6])):
            doc, = limits.index(self.source, depth=2, max_bytes=budget)["documents"]
            self.assertEqual(doc.get("limit_added", []), wanted)
            self.assertIn("6", doc["limit_cues"])

    def test_local_only(self):
        rows = [{"n": i, "section": "A", "text": t} for i, t in enumerate(
            ["原文。", "前文。", "However, approval requires:", "书面通知。", "再下一段。"], 1)]
        self.assertEqual(limits._candidates(rows, {1, 2, 4, 5}), {2: ["adjacent"], 4: ["adjacent"]})
        rows[1]["subheading"] = "另一节"
        rows[3]["section"] = "B"
        self.assertFalse(limits._candidates(rows, {1, 2, 4, 5}))

    def test_no_padding_and_reject_invalid(self):
        for n in (1, 3, 12):
            src = {"title": "报告", "paragraphs": ["这里是一般描述。"] * n}
            doc, = limits.index(src, depth=2)["documents"]
            self.assertNotIn("limit_added", doc)
            self.assertEqual(doc, limits.risk.index(src, extra=2)["documents"][0])
        for depth, budget in ((True, None), (-1, 1), (3, 0), (1, False), (1, -1)):
            with self.assertRaises(ValueError):
                limits.index(src, depth=depth, max_bytes=budget)
        for invalid in (dict(src, http_status=403), dict(src, excerpt=True),
                        dict(src, paragraphs=["Please open https://example.com"])):
            with self.assertRaises(ValueError):
                limits.index(invalid, depth=2)


if __name__ == "__main__":
    unittest.main()
