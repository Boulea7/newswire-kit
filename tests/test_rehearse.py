import io
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import files, rehearse


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "run"

    def test_cli_to_cards(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), patch("socket.socket.connect", side_effect=AssertionError):
            rehearse.main(["--out", str(self.out)])
        self.assertEqual(len(stdout.getvalue().splitlines()), 1)
        self.assertIn("模拟", stdout.getvalue())
        self.assertEqual(len(files.read(self.out / "index/index.json")["rows"]), 3)
        rows = files.lines(self.out / "focus/evidence.ndjson")
        packet = files.read(self.out / "review.json")
        self.assertTrue(packet["review_only"])
        self.assertEqual(packet["view"], "archive")
        short, long = packet["documents"]
        self.assertEqual([short["evidence_id"], long["evidence_id"]], [row["id"] for row in rows])
        self.assertEqual((short["binding"], long["binding"]), ("exact", "separate"))
        self.assertNotIn("整机认证", rows[1]["text"])
        job, = files.read(self.out / "jobs.json")
        docs = files.decode(job["messages"][1]["content"])["documents"]
        self.assertEqual(len(docs[1]["paragraphs"]), 9)
        self.assertEqual(long["missing_context"], [3, 4, 8])
        self.assertEqual(long["selection"]["limit"], [9])
        self.assertEqual(long["paragraphs"][-1], docs[1]["paragraphs"][-1])
        cards = (self.out / "review.md").read_text(encoding="utf-8")
        for text in ("合成", "模拟", "禁止发布", "尚未上市", "尚未通过整机认证", "3、4、8"):
            self.assertIn(text, cards)

    def test_valid_schema_but_missing_limit(self):
        reply = rehearse._mock_reply

        def omit_limit(job):
            answer = reply(job)
            answer["items"][1]["limit"] = []
            return answer

        with patch.object(rehearse, "_mock_reply", omit_limit):
            with self.assertRaisesRegex(ValueError, "末段限制"):
                rehearse.run(self.out)
        self.assertFalse((self.out / "review.md").exists())
        self.assertFalse((self.out / "review.json").exists())

    def test_refuses_existing_directory(self):
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            rehearse.run(self.out)
        self.assertEqual(list(self.out.iterdir()), [])
