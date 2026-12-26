import json
import unittest
from copy import deepcopy

from newswire.model import normalize
from newswire.select import _candidate
from newswire.attention import rank


def item(title, family="sample", **overrides):
    row = dict(desk="ai", source=family, family=family, topic="model",
               origin="primary", text="", title=title, basis="explicit",
               published="2026-01-01T12:00:00Z", observed="2026-01-01T12:01:00Z",
               url=f"https://example.org/{family}", mode="captured")
    return normalize(dict(row, **overrides))


def size(rows):
    cards = [_candidate([r], False)[1] for r in rows]
    return len(json.dumps(cards, separators=(",", ":"), ensure_ascii=False).encode("utf8"))


class Ranking(unittest.TestCase):
    def test_budget(self):
        big = item("新模型正式发布" + "汉" * 100, text='他说"样本"。')
        small = item("细节", "brief", origin="community")
        rows = [small, big, small]
        self.assertEqual(rank(rows, 3, size([small])), [small["id"]])
        self.assertEqual(rank(rows, 3, size([small])-1), [])
        self.assertEqual(rank(rows, 3, size([small,big])-1), [big["id"]])
        self.assertEqual(rank(rows, 3, size([small,big])), [big["id"], small["id"]])
        self.assertEqual(rank(rows, 1, 9999), [big["id"]])
        self.assertEqual(rank(rows, 0, 9999), [])
        self.assertEqual(rank([], 1, 2), [])
        with self.assertRaises(ValueError):
            rank(rows, 1, 1)

    def test_evidence(self):
        launch = item("Sample model now available")
        rows = [launch, item(launch["title"], "forum", origin="community"),
                item("Sample project status"), item("v1.2.3", "dev"),
                item("Sample model giveaway", "promo")]
        prior = deepcopy(rows)
        result = rank(rows, 8, 5000)
        self.assertEqual(result[0], launch["id"])
        self.assertEqual(len(result), 3)
        self.assertEqual(rows, prior)
        self.assertEqual(rank(rows[::-1], 8, 5000), result)

    def test_local(self):
        spec = dict(desk="hardware", topic="gpu", origin="report")
        local = item("显卡国行售价 2999 元", "local", **spec)
        rows = [item("Graphics card pricing $399", "abroad", **spec), local,
                item("显卡限时抢 1999 元", "shop", **spec)]
        self.assertEqual(rank(rows, 1, 5000), [local["id"]])

    def test_clock(self):
        old = item("Model X launch", published="2026-01-01T16:00:00+08:00")
        new = item("Model Y launch", "other")
        undated = item("Model Z launch", "none", published=None, basis="unknown")
        self.assertEqual(rank([old, new, undated], 1, 9999), [new["id"]])
        self.assertEqual(rank([undated], 1, 9999), [undated["id"]])

    def test_diversity(self):
        a = item("Amber Sky model launch", url="https://example.org/a")
        b = item("Amber Sky model launch update", url="https://example.org/b")
        c = item("Delta 模型发布", "other", origin="report")
        self.assertEqual(rank([a, b, c], 2, 9999)[1], c["id"])
