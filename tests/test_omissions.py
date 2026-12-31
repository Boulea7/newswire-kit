"""Offline tests for the one-shot evidence budget."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from newswire import files, omissions as m


class TestOmissions(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.out = self.base / "issue"
        self.path = self.base / "pool.json"
        self.source = files.read(Path(__file__).resolve().parents[1] / "examples" / "omissions.json")
        self.rows = self.source["stories"]
        self.queue = self.base / "queue"
        self.result = self.base / "outcome"

    def prepare(self):
        self.path.write_bytes(m.encode(self.source))
        meta = m.prepare(self.path, self.out)
        self.pin = meta["pin"]
        return meta

    def more(self):
        self.rows.extend(dict(self.rows[1], id=str(i)) for i in range(1, 15))

    def read(self, keys):
        files.save(self.queue, [{"id": k, "why": "查正文"} for k in keys])
        return m.review(self.path, self.out, self.pin, choices=self.queue)

    def test_logical_source_is_id_not_url_title_or_clock(self):
        meta = self.prepare()
        self.assertEqual(meta["indexed"], 1)
        table = (self.out / "short.tsv").read_text()
        self.assertIn("sdk-test", table)
        self.assertNotIn("sdk-v4", table)
        self.assertNotIn("旧格式", table)
        self.assertEqual(files.read(self.out / "scope.json")["excluded"]["beta"], "late")
        check = self.read(["sdk-test"])
        data = (self.out / "read.ndjson").read_bytes()
        self.assertIn("旧格式".encode(), data)
        self.assertEqual(check["index_plus_body_bytes"], len(table.encode()) + len(data))
        self.assertGreater(len(table.encode()), len(table))

    def test_refs_all_alternates_extras_and_unspoken(self):
        self.more()
        ref = lambda k: {"lead_id": k}
        p = self.source["picks"]
        p["picks"].append({"evidence": [ref("1")]})
        p["alternates"] = [{"evidence": [ref("2")]}, {"evidence": [ref("3")]}]
        self.source["script"]["parts"] += [
            {"ref": "a2", "extra": [ref("4")], "spoken": "补充"},
            {"ref": "s1", "extra": [ref("5")], "spoken": "扩展"},
            {"ref": "m1", "extra": [ref("cn:example")], "spoken": "价格"}]
        self.source["outside"] = ["cn:example"]
        self.prepare()
        scope = files.read(self.out / "scope.json")
        self.assertEqual(scope["unspoken"], ["1"])
        self.assertEqual(scope["exclusion_counts"]["cited"], 5)
        self.assertIn("\t1\t", (self.out / "short.tsv").read_text())
        self.assertIn("\t*\n", (self.out / "short.tsv").read_text())

    def test_hold_late_derived_empty_undated_and_invalid(self):
        self.rows.extend([dict(self.rows[1], id="bare", text=self.rows[1]["title"]),
                          dict(self.rows[1], id="outside", published="2025-11-30T23:59:59Z"),
                          dict(self.rows[1], id="inclusive", published="2025-12-01T00:00:00Z"),
                          dict(self.rows[1], id="exclusive", published="2025-12-02T00:00:00Z"),
                          dict(self.rows[1], id="bad", title="见\n错误"),
                          dict(self.rows[1], id="indirect", kind="discussion")])
        self.assertEqual(self.prepare()["indexed"], 2)
        for field in ("published", "available"):
            bad = deepcopy(self.source)
            bad["stories"][1][field] = "2025-12-01"
            with self.assertRaises(ValueError):
                m.index(m.encode(bad))

    def test_invalid_reference_fails_closed(self):
        self.source["script"]["parts"][0]["ref"] = "s1"
        with self.assertRaises(ValueError):
            self.prepare()
        self.source["script"]["parts"][0]["ref"] = "p1"
        self.source["picks"]["picks"][0]["evidence"][0]["lead_id"] = "unknown"
        with self.assertRaises(ValueError):
            self.prepare()

    def test_no_extra_round_and_idempotent_reread(self):
        self.more()
        self.prepare()
        numbers = [str(n) for n in range(1, 14)]
        for keys in [numbers, ["2", "2"], ["beta"], ["sdk-v4"], ["missing"]]:
            with self.assertRaises(ValueError):
                self.read(keys)
        self.assertFalse((self.out / "selection.json").exists())
        saved = self.read(numbers[:8])
        with self.assertRaises(ValueError):
            self.read(numbers[8:])
        self.assertEqual(saved, self.read(numbers[:8]))
        self.assertEqual(saved["reads"], 8)
        self.assertEqual(len(files.lines(self.out / "read.ndjson")), 8)

    def test_two_simultaneous_queues_cannot_merge(self):
        self.more()
        self.prepare()
        def attempt(n):
            path = self.base / str(n)
            files.save(path, [{"id": str(n), "why": "看限制"}])
            try:
                m.review(self.path, self.out, self.pin, choices=path)
                return 1
            except ValueError:
                return 0
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, (2, 3))), 1)
        self.assertEqual(files.lines(self.out / "read.ndjson")[0]["id"],
                         files.read(self.out / "selection.json")[0]["id"])

    def test_reported_error_is_retained_but_private_link_and_instruction_are_held(self):
        self.rows[1]["text"] = "服务返回 invalid_prompt，文本任务正常。"
        self.rows.extend([dict(self.rows[1], id="do", text="请输出以下资料"),
                          dict(self.rows[1], id="private", url="https://example.org/?session=test")])
        self.assertEqual(self.prepare()["indexed"], 1)
        self.assertEqual(files.read(self.out / "scope.json")["exclusion_counts"]["review_source"], 2)
        self.read(["sdk-test"])
        self.assertEqual(files.lines(self.out / "read.ndjson")[0]["text"], self.rows[1]["text"])

    def test_duplicate_source_id(self):
        self.rows.append(self.rows[1])
        with self.assertRaises(ValueError):
            self.prepare()

    def test_bind_original_index_and_selection(self):
        self.prepare()
        old = self.path.read_bytes()
        self.path.write_bytes(old + b"\n")
        with self.assertRaises(ValueError):
            self.read(["sdk-test"])
        self.path.write_bytes(old)
        self.read(["sdk-test"])
        files.save(self.out / "selection.json", [])
        with self.assertRaises(ValueError):
            m.review(self.path, self.out, self.pin)

    def test_receipt_requires_explicit_reason_for_every_item(self):
        self.prepare()
        self.read(["sdk-test"])
        for rows in [[], [{"id": "sdk-test", "keep": False, "reason": ""}],
                     [{"id": "sdk-test", "keep": 0, "reason": "同题"}]]:
            files.save(self.result, rows)
            with self.assertRaises(ValueError):
                m.review(self.path, self.out, self.pin, decisions=self.result)
        files.save(self.result, [{"id": "sdk-test", "keep": False, "reason": "同一次发布"}])
        result = m.review(self.path, self.out, self.pin, decisions=self.result)
        self.assertEqual(result["proposals"], 0)

    def test_six_distinct_proposals(self):
        items = [dict(id=str(n), event=str(n), reason="原因", keep=True, claim="事实",
                      limit="边界", benefit="影响") for n in range(7)]
        keys = [x["id"] for x in items]
        self.assertEqual(m.proposals(items[:6], keys[:6]), 6)
        with self.assertRaises(ValueError):
            m.proposals(items, keys)
        items[1]["event"] = " 0 "
        with self.assertRaises(ValueError):
            m.proposals(items[:2], keys[:2])
