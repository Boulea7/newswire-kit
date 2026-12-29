"""Revisit suggestions can only use the current, visible index, within a strict byte budget."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import gaps, ledger, reread, revisit


def shelf(titles, picked=(), *, cutoff="2026-07-27T09:30:00Z", view="live", outside=(),
          hidden=(), same_source=False, same_story=False):
    rows = {}
    audit = {}
    for k, t in enumerate(titles):
        rows[k] = dict(id=k, title=t, desk="hardware", origin="report", text="",
                       family="one" if same_source else str(k), url="https://example.org/" + str(0 if same_story else k),
                       published="2026-07-27T06:00:00Z")
        audit[k] = dict(status="withheld" if k in hidden else "unlisted",
                        lane="tracking" if k in outside else "today")
    keys = {k:(1, i, audit[k]) for i, k in enumerate(picked, 1)}
    return reread.Shelf(["hardware", cutoff, view, ledger.fingerprint(list(rows.values()))],
                        ["abc"], keys, rows, audit, [])


class Revisit(unittest.TestCase):
    def test_lanes_and_rejection(self):
        for text, group in [
            ("Brand halts production of GPU line", "supply"),
            ("New CPU socket for next desktop chipset", "platform"),
            ("SSD A1300 hands-on test", "test"),
            ("存储芯片停止支持旧主板", "withdrawal"),
            ("显卡不再推出零售版", "withdrawal"),
            ("New laptop with RTX 5070", None),
            ("Supply of fresh produce", None),
            ("历史回顾，主板当年上市", None),
            ("Get a GPU deal for $400", None),
        ]:
            with self.subTest(text):
                self.assertEqual(revisit.classify("hardware", text), group)
        self.assertEqual(revisit.classify("ai", "Endpoint pricing updates"), "terms")
        with self.assertRaises(ValueError):
            revisit.classify("sport", "Weekly board")

    def test_priors_are_hints_only(self):
        rows = ["隐去的文字", "只在旧版排行中", "已出现在主榜", "已过时"]
        s = shelf(rows, picked=[2], hidden=[0], outside=[3])
        earlier = shelf([*rows, "旧批次独有"], range(5), cutoff="2026-07-27T08:30:00Z")
        self.assertFalse(revisit.build(s)["rows"])
        q = revisit.build(s, earlier)
        self.assertEqual(q["batch"], s.batch)
        self.assertEqual(q["rows"], [["prior", *s._title(1)]])
        self.assertEqual(q["surfaced_again"], 1)
        self.assertEqual(q["counts"]["outside"], 1)
        self.assertEqual(q["earlier"], earlier.batch)
        self.assertNotIn("独有", ledger.compact(q))
        for old in [s, shelf(rows, view="archive", cutoff="2026-07-27T08:00:00Z")]:
            with self.assertRaisesRegex(ValueError, "earlier"):
                revisit.build(s, old)

    def test_dedup_and_caps(self):
        s = shelf(["新主板厂商发布"] * 4, same_story=True)
        q = revisit.build(s)
        self.assertEqual(q["counts"], {"displayed":1, "duplicate":3})
        self.assertEqual(q, revisit.build(s))
        q = revisit.build(shelf(["新主板厂商发布"] * 4, same_source=True))
        self.assertEqual(q["counts"], {"displayed":3, "source_limit":1})
        self.assertEqual(revisit.build(shelf(["新主板厂商发布"] * 4, same_story=True, picked=[0]))["rows"], [])

    def test_budget_and_older_gaps(self):
        s = shelf(["显卡创下涨价记录，准备调价", "显卡损坏故障紧急召回",
                   "兼容主板" * 14, "New CPU graphics benchmarks", "国产主板开售"])
        r = revisit.build(s, budget=200)
        self.assertLessEqual(r["row_bytes"], 200)
        self.assertEqual(r["row_bytes"], len(ledger.compact(r["rows"]).encode()))
        self.assertTrue(r["counts"]["overflow"])
        for i in [True, 0, -1, 199, 16001, 0.9]:
            with self.assertRaises(ValueError):
                revisit.build(s, budget=i)
        already = {r[1] for r in gaps.build(s, previous=True)["rows"]}
        self.assertTrue(already)
        excluded = revisit.build(s, skip_gaps=True)
        self.assertFalse({r[1] for r in excluded["rows"]} & already)
        self.assertEqual(len(already) + sum(excluded["counts"].values()), len(s.visible))

    def test_missing_store_is_not_created(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "no.sqlite"
            with self.assertRaises(FileNotFoundError):
                revisit.shelf_from(path, [])
            self.assertFalse(path.exists())
