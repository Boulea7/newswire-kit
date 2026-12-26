"""Offline acceptance test using the same commands as docs/first-run.md."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "examples/history.ndjson"
END = "2026-01-03T00:00:00Z"


def read(path):
    return json.loads(path.read_bytes())


class NewUser(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def cli(self, *args, error=False):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "newswire", *args],
            cwd=self.root, env={"PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"},
            capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(result.returncode, 2 if error else 0, (args, result.stderr))
        if error:
            self.assertIn("newswire:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.stdout, "")
            return result.stderr
        return json.loads(result.stdout)

    def packet(self, desk, view, pool, kept, *, end=END):
        folder = self.root / f"{desk}-{view}-{end.replace(':', '')}"
        report = self.cli("pack", "--desk", desk, "--view", view, "--hours", "24",
                          "--cutoff", end, "--out", folder)
        self.assertEqual(read(folder / "manifest.json"), report)
        self.assertEqual((report["desk"], report["view"], report["cutoff"]), (desk, view, end))
        self.assertEqual((report["observed_pool"], report["kept"]), (pool, kept))
        cards = read(folder / "cards.json")
        self.assertEqual(len(cards), kept)
        self.assertEqual(read(folder / "checks.json")["rows"], pool)
        self.assertEqual(set(report["jobs"]), {p.name for p in folder.glob("job-*.json")})
        self.assertEqual(bool(report["jobs"]), bool(kept))
        return cards

    def test_replay(self):
        receipt = self.cli("import", ARCHIVE)
        self.assertEqual((receipt["channel"], receipt["added"]), ("archive", 10))
        for desk in ("hardware", "ai"):
            self.packet(desk, "live", 0, 0)
            self.packet(desk, "asof", 0, 0)
        early = self.packet("hardware", "archive", 3, 2)
        history = self.packet("hardware", "history", 4, 3)
        original, = [card for card in early if card["related"]]
        self.assertEqual(len(original["related"]), 1)
        revised, = [card for card in history if "256 GB" in card["excerpt"]]
        self.assertNotEqual(original["id"], revised["id"])
        show = ("show", "--cutoff", END)
        self.cli(*show, original["id"], error=True)  # Default view is live.
        self.cli(*show, "--view", "archive", revised["id"], error=True)
        rows = self.cli(*show, "--view", "history", original["id"], revised["id"])
        self.assertEqual({row["url"] for row in rows}, {"https://reed.example/s1"})
        versions = {r["id"]: r["text"] for r in rows}
        self.assertIn("512 GB", versions[original["id"]])
        self.assertIn("256 GB", versions[revised["id"]])
        following = self.packet("hardware", "archive", 1, 1, end="2026-01-04T00:00:00Z")
        self.assertEqual(following[0]["topic"], "power")

        timely = self.packet("ai", "archive", 2, 2)
        self.assertEqual({c["topic"] for c in timely}, {"speech", "inference"})
        all_ai = self.packet("ai", "history", 4, 4)
        extra = [c["id"] for c in all_ai if c["topic"] in ("vision", "eval")]
        rows = self.cli(*show, "--view", "history", *extra)
        self.assertEqual({r["mode"] for r in rows}, {"captured", "backfill"})
        later = self.packet("ai", "archive", 3, 3, end="2026-01-03T00:00:01Z")
        self.assertIn("eval", {c["topic"] for c in later})

    def test_repeat_and_handoff(self):
        self.cli("import", ARCHIVE)
        pack = ("pack", "--desk", "ai", "--view", "history", "--hours", "24", "--cutoff", END)
        first = self.cli(*pack, "--out", "first")
        self.assertEqual(self.cli("import", ARCHIVE)["added"], 0)
        self.assertEqual(self.cli(*pack, "--out", "second"), first)
        self.cli(*pack, "--out", "first", error=True)
        for name in ("cards.json", "checks.json", "manifest.json", *first["jobs"]):
            self.assertEqual((self.root / "first" / name).read_bytes(),
                             (self.root / "second" / name).read_bytes())
        job = self.root / "first/job-001.json"
        cards = read(job.parent / "cards.json")
        rows = json.loads(read(job)["messages"][1]["content"])
        self.assertEqual(rows, [[c["id"], c["title"], c["excerpt"]] for c in cards])
        self.cli("work", job, "--out", "draft.json")
        draft = read(self.root / "draft.json")
        items = draft["items"]
        self.assertEqual([item["id"] for item in items], [c["id"] for c in cards])
        self.assertTrue(any("40" in item["figures"] for item in items))
        answer = {"items": [{k: i[k] for k in ("id", "quote", "object")} for i in items]}
        path = self.root / "answer.json"
        path.write_text(json.dumps(answer), encoding="utf-8")
        self.cli("work", job, "--answer", path, "--out", "checked.json")
        self.assertEqual(read(self.root / "checked.json"), draft)
        answer["items"][0]["quote"] += "改写"
        path.write_text(json.dumps(answer), encoding="utf-8")
        self.cli("work", job, "--answer", path, "--out", "bad.json", error=True)
        self.assertFalse((self.root / "bad.json").exists())

    def test_invalid_edition_and_import(self):
        bad = self.root / "bad.ndjson"
        bad.write_bytes(ARCHIVE.read_bytes().splitlines()[0] + b'\n{}\n')
        self.assertIn("line 2", self.cli("import", bad, error=True))
        self.assertEqual(self.cli("import", ARCHIVE)["added"], 10)
        self.cli("pack", "--desk", "ai", "--cutoff", "2026-01-03T00:00:00",
                 "--out", "invalid", error=True)
        self.assertFalse((self.root / "invalid").exists())
