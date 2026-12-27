from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from newswire import files, ledger, model, sweep, sweep_worker as worker


class Worker(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(ledger.connect(self.root/"db", create=True))
        self.folder = self.root/"sweep"
        self.replies = self.root/"replies"
        self.replies.mkdir()
        data = [model.normalize(dict(desk="ai", topic="tools", family="fern", source="fern",
                origin="primary", title=f"Tool 发布版本 {n}", url=f"https://fern.example/{n}",
                text="", basis="explicit", published="2026-01-07T01:00:00Z",
                observed="2026-01-07T03:00:00Z", mode="captured")) for n in range(6)]
        ledger.append(self.db, data, channel="archive")
        sweep.prepare(self.db, self.folder, desk="ai", cutoff="2026-01-08T00:00:00Z",
                      view="archive", today=0)

    def test_export_check_nominate(self):
        with patch.object(worker, "local_generator", side_effect=AssertionError):
            result = worker.run(self.folder, self.root/"prompts")
        self.assertIsNone(result["in_tokens"])
        task, = (self.root/"prompts"/"tasks").glob("*.json")
        self.assertEqual(task.stem, ledger.fingerprint(files.read(task)))
        files.save(self.replies/task.name, [6, 2, 4, 5, 3])
        temp = self.root/"retry"
        self.assertEqual(worker.run(self.folder, temp, replies=self.replies)["errors"], 1)
        follow, = [p for p in (temp/"tasks").glob("*.json") if p.name != task.name]
        rows = files.decode(files.read(follow)["messages"][1]["content"])["rows"]
        self.assertEqual([r[0] for r in rows], [2, 3, 4, 5, 6])
        files.save(self.replies/follow.name, [6, 2])
        out = self.root/"final"
        self.assertEqual(worker.run(self.folder, out, replies=self.replies)["errors"], 0)
        answers = files.lines(out/"answers.ndjson")
        self.assertEqual(sweep.nominate(self.db, self.folder, answers, self.root/"done")["nominated"], 2)
        self.assertEqual(len(files.lines(out/"audit.ndjson")), 6)

    def test_invalid(self):
        for raw in ("[true]", "[1.0]", "[0]", "[7]", "[2,2]", '["2"]', "[]; print(1)", "{}"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                worker.validate(raw, {1, 2})
        self.assertEqual(worker.validate("[]", {1}), [])

    def test_retry_bound(self):
        for i, bad in enumerate(("[1,2,3,4,5]", "[6]")):
            out = self.root/str(i)
            seq = iter(["[1,2,3,4,5]", bad])
            with patch.object(worker, "local_generator", return_value=(lambda chat: (next(seq), 4, 2), {})):
                report = worker.run(self.folder, out, model=self.root)
            self.assertEqual((report["errors"], report["in_tokens"], report["retries"]), (1, 8, 1))
            self.assertEqual(files.lines(out/"answers.ndjson"), [])
            self.assertEqual({r["status"] for r in files.lines(out/"audit.ndjson")}, {"pending"})

    def test_binding(self):
        with self.assertRaises(ValueError):
            worker.local_generator(self.root/"absent")
        path, = (self.folder/"pages").glob("*.json")
        page = files.read(path)
        page["rows"][0][2] = page["rows"][0][2].replace("Tool", "Fool")
        files.save(path, page)
        with self.assertRaises(ValueError):
            worker.run(self.folder, self.root/"bad")

    def test_cli_and_version_hint(self):
        args = ["--sweep", str(self.folder), "--out", str(self.root/"cli")]
        with patch("builtins.print"):
            worker.main(args)
        task, = (self.root/"cli"/"tasks").glob("*.json")
        self.assertIn("AI", files.read(task)["messages"][0]["content"])
        page = dict(beat="drivers", view="archive", rows=[[1, "YPV", "Driver update", "更正"]])
        chat = worker.messages("hardware", page, 4)
        self.assertIn("同一网址", chat[0]["content"])
        self.assertEqual(files.decode(chat[1]["content"]), page)

    def test_bad_first_never_retries(self):
        for i, bad in enumerate(("[1,2,3,4,true]", "[1,2,3,4,5,5]", "[1,2,3,4,9]")):
            out = self.root/str(i)
            with patch.object(worker, "local_generator", return_value=(lambda chat: (bad, 4, 2), {})):
                report = worker.run(self.folder, out, model=self.root)
            self.assertEqual((report["errors"], report["retries"]), (1, 0))

    def test_partition_uses_original_rows(self):
        out = self.root/"parts"
        seq = iter(["[6,6]", "[3,1]", "[4,6]"])
        with patch.object(worker, "local_generator", return_value=(lambda chat: (next(seq), 4, 2), {})):
            report = worker.run(self.folder, out, model=self.root, split_depth=2)
        self.assertEqual((report["splits"], report["rejected"], report["pending"]), (1, 1, 0))
        answers = files.lines(out/"answers.ndjson")
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["pick"], [3, 1, 4, 6])
        self.assertEqual(sweep.nominate(self.db, self.folder, answers, self.root/"done")["nominated"], 4)
        self.assertEqual(len({r["id"] for r in files.lines(out/"audit.ndjson")}), 6)

    def test_partition_rejects_sibling_and_withholds_page(self):
        out = self.root/"parts"
        seq = iter(["[true]", "[3]", "[1]"])
        with patch.object(worker, "local_generator", return_value=(lambda chat: (next(seq), 4, 2), {})):
            report = worker.run(self.folder, out, model=self.root, split_depth=1)
        self.assertEqual((report["rejected"], report["pending"], report["errors"]), (2, 6, 1))
        self.assertEqual(files.lines(out/"answers.ndjson"), [])
        self.assertEqual(files.lines(out/"audit.ndjson")[2]["decision"], "picked")
        self.assertEqual(files.lines(out/"audit.ndjson")[2]["status"], "pending")

    def test_decode_grammar(self):
        def options(prefix, quota=2):
            return worker.legal_next(list(prefix), {("1",), ("1", "2"), ("4",)}, quota, "[", ",", "]", "$")
        self.assertEqual(options(""), {"["})
        self.assertEqual(options("["), {"1", "4", "]"})
        self.assertEqual(options("[1"), {",", "2", "]"})
        self.assertEqual(options("[1,1"), {"2"})
        self.assertEqual(options("[1,12"), {"]"})
        self.assertEqual(options("[4", 1), {"]"})
        self.assertEqual(options("[]"), {"$"})
