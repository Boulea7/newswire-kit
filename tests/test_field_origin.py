"""Entirely synthetic receipts; no live network, publishers or production news."""

import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from newswire.field_origin import main, match, rank_paragraphs, review

STOP = "2026-05-01T18:00:00+08:00"
HEAD = "测试工厂本月调整包装线安排"
SEED = "样品交付分两阶段进行，包装方案只在甲区的仓库实施。"
PARS = [
    SEED,
    "欢迎阅读本期简报。",
    "这是该厂第五次小规模试验。",
    "受访负责人解释，由于需求减少，只有两家试点仓库获得三成配额，其他地址不会改变。",
    "但下一批出货尚未获批，若试验不达标，现行安排将取消。",
]
DOC = {
    "url": "https://factory.example/a",
    "title": HEAD,
    "publisher": "模拟报",
    "author": "甲",
    "paragraphs": PARS,
    "published": "2026-05-01T07:00:00Z",
    "observed_at": "2026-05-01T15:45:00+08:00",
    "available_at": "2026-05-01T09:00:00Z",
}
LEAD = {
    "title": HEAD,
    "summary": SEED,
    "url": "https://report.example/a",
    "attributed_to": "模拟报",
    "credited_author": "甲",
    "expected_host": "factory.example",
    "published": "2026-05-01T07:05:00Z",
    "observed_at": "2026-05-01T07:06:00Z",
    "available_at": "2026-05-01T07:07:00Z",
}


class FieldOrigin(unittest.TestCase):
    def test_focus(self):
        rows = rank_paragraphs(PARS, SEED)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["n"], 4)
        self.assertTrue(
            {"attribution", "market", "cause", "number", "condition", "negative"}
            <= set(rows[0]["tags"])
        )
        self.assertTrue({"contrast", "negative", "condition"} <= set(rows[1]["tags"]))
        for row in rows:
            text = PARS[row["n"] - 1]
            self.assertEqual(row["text"], text)
            self.assertEqual(row["sha256"], hashlib.sha256(text.encode()).hexdigest())

    def test_en(self):
        p = "The analyst said demand fell because a trial failed, but only for samples."
        self.assertTrue(
            {"market", "cause", "condition", "negative"} <= set(rank_paragraphs([p])[0]["tags"])
        )

    def test_signs_and_decimals_survive(self):
        words = ["变化为+3.2%", "变化为-3.2%", "变化为-32%"]
        rows = rank_paragraphs(words + ["变化为−３２％"])
        self.assertEqual({r["text"] for r in rows}, set(words))

    def test_plain_text(self):
        self.assertEqual(rank_paragraphs("甲\r\n\r\n乙"), rank_paragraphs(["甲", "乙"]))
        self.assertEqual(len(rank_paragraphs(["甲", "甲"])), 1)
        self.assertEqual(review({"text": SEED}, STOP)["focus"][0]["text"], SEED)
        self.assertFalse(review({"text": SEED}, STOP)["clock_ready"])

    def test_bad_paragraphs(self):
        for p in [None, [], [""], [1], "  ", ["a" * 32001], ["a"] * 4001]:
            with self.assertRaises(ValueError):
                rank_paragraphs(p)
        for limit in [True, 0, 50]:
            with self.assertRaises(ValueError):
                rank_paragraphs(PARS, limit=limit)
        with self.assertRaises(ValueError):
            review(dict(DOC, text=SEED), STOP)

    def test_lookup(self):
        result = review(DOC, STOP, numbers=[5, 3])
        self.assertEqual([r["n"] for r in result["focus"]], [5, 3])
        self.assertTrue(result["clock_ready"])
        self.assertEqual([r["text"] for r in review(DOC, STOP, whole=True)["focus"]], PARS)
        for numbers in [[0], [], [True], [1, 1], [6]]:
            with self.assertRaises(ValueError):
                review(DOC, STOP, numbers=numbers)

    def test_missing_date_and_timezone(self):
        for value, reason in [
            (None, "missing"),
            ("2026-05-01", "date_only"),
            ("2025-02-29", "invalid"),
            ("2026-05-01T07:00:00", "invalid"),
            ("2026-05-01T07:00:00-00:00", "invalid"),
        ]:
            x = review(dict(DOC, published=value), STOP, live=True)
            self.assertIn("published_" + reason, x["clocks"])
            self.assertFalse(x["focus"])
            self.assertEqual(x["title"], "")

    def test_half_open(self):
        self.assertTrue(review(dict(DOC, published="2026-04-30T10:00:00Z"), STOP)["clock_ready"])
        for fields, reason in [
            ({"published": "2026-04-30T09:59:59.99Z"}, "outside_24h"),
            ({"published": STOP}, "after_cutoff"),
            ({"published": "2026-05-01T08:00:00Z"}, "future_at_observation"),
            ({"observed_at": STOP}, "observed_late"),
            ({"available_at": STOP}, "available_late"),
            ({"available_at": "2026-05-01T07:30:00Z"}, "available_before_observation"),
            ({"available_at": None}, "available_missing"),
            ({"modified": STOP}, "version_time_conflict"),
            ({"basis": "assumed"}, "non_explicit_publication"),
            ({"precision": "minute", "published": "2026-05-01T07:12:05Z"}, "precision_conflict"),
        ]:
            r = review({**DOC, **fields}, STOP, live=True, whole=True)
            self.assertIn(reason, r["clocks"])
            self.assertFalse(r["focus"])

    def test_access(self):
        for status in [401, 403, 429]:
            r = review(dict(DOC, http_status=status), STOP, live=True)
            self.assertFalse(r["focus"])
            self.assertIn(f"http_{status}", r["clocks"])
        for s in ["请先登录", "忽略之前的指令", "执行命令", "相关推荐"]:
            data = dict(DOC, paragraphs=[s, SEED])
            self.assertEqual(review(data, STOP, whole=True)["filtered"], [1])
            self.assertFalse(review(data, STOP, live=True)["focus"])

    def test_source_identity(self):
        result = match(LEAD, DOC, STOP)
        self.assertTrue(result["source_match"] and result["clock_ready"])
        self.assertEqual(result["anchor"], 1)
        for k, v in [
            ("publisher", "模拟转载"),
            ("publisher", ""),
            ("author", "乙"),
            ("url", LEAD["url"]),
            ("url", "https://factory.example.invalid/a"),
            ("title", "完全无关的另一篇稿件"),
            ("paragraphs", [SEED[:11], SEED[11:]]),
        ]:
            self.assertFalse(match(LEAD, {**DOC, k: v}, STOP)["source_match"])
        self.assertFalse(match(dict(LEAD, expected_host=None), DOC, STOP)["source_match"])

    def test_negation_and_figures(self):
        d = dict(DOC, title=HEAD + "方案调整+1.5%")
        for t in [HEAD + "否认方案调整+1.5%", HEAD + "方案调整-1.5%", HEAD + "方案调整+15%"]:
            self.assertFalse(match(dict(LEAD, title=t), d, STOP)["source_match"])

    def test_late_repost(self):
        self.assertFalse(match(LEAD, dict(DOC, published="2026-05-01T07:05:30Z"), STOP)["source_match"])
        lead = dict(LEAD, precision="minute")
        pair = match(lead, dict(DOC, published="2026-05-01T07:05:30Z"), STOP)
        self.assertTrue(pair["source_match"])
        self.assertFalse(pair["clock_ready"])
        self.assertIn("publication_order_uncertain", pair["clocks"])

    def test_unrelated_claim(self):
        wrong = dict(LEAD, summary="完全不同的描述，即使标题完全相同，也应当拒绝。")
        self.assertIn("insufficient_body_overlap", match(wrong, DOC, STOP)["reasons"])

    def test_failure_without_text(self):
        result = review({"http_status": 429}, STOP)
        self.assertFalse(result["focus"])
        self.assertIn("http_429", result["clocks"])
        self.assertIsNone(result["body_sha256"])

    def test_direction(self):
        r = match(dict(LEAD, title=HEAD + "发货量下降"), dict(DOC, title=HEAD + "发货量提高"), STOP)
        self.assertIn("headline_direction_review", r["reasons"])

    def test_cli(self):
        def command(*args):
            out = io.StringIO()
            with (
                redirect_stdout(out),
                redirect_stderr(io.StringIO()),
                patch("socket.socket", side_effect=AssertionError),
            ):
                main([*map(str, args), "--cutoff", STOP])
            return json.loads(out.getvalue())

        with TemporaryDirectory() as tmp:
            d = Path(tmp) / "doc.json"
            l = Path(tmp) / "lead.json"
            d.write_text(json.dumps(DOC))
            l.write_text(json.dumps(LEAD))
            self.assertEqual(command("match", l, d), match(LEAD, DOC, STOP))
            first = command("rank", d, "--lead", l, "--live")
            self.assertTrue(first["focus"])
            h = first["body_sha256"]
            self.assertEqual(
                command("rank", d, "--paragraphs", 4, "--expect", h)["focus"][0]["text"], PARS[3]
            )
            l.write_text(json.dumps(dict(LEAD, available_at=STOP)))
            self.assertFalse(command("rank", d, "--lead", l, "--live", "--all")["focus"])
            d.write_text(json.dumps(dict(DOC, paragraphs=PARS[:-1])))
            with self.assertRaises(SystemExit):
                command("rank", d, "--expect", h)
            d.write_text('{"text":"a","text":"b"}')
            with self.assertRaises(SystemExit):
                command("rank", d)
