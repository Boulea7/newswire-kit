"""Synthetic fixtures only. No X client or network required."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import files, xfeed


class XFeedTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = Path(__file__).resolve().parents[1] / "examples/x-accounts.ndjson"
        self.account = files.lines(self.config)[0]
        self.pages = self.root / "input.ndjson"
        self.args = ["--accounts", str(self.config), "--account", self.account["id"]]
        self.window = ["--start", "2026-01-01T08:00:00+08:00", "--cutoff", "2026-01-02T00:00:00Z"]
        self.url = self.cli("--plan").strip()

    def cli(self, *args, code=0, window=None):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            status = xfeed.main(self.args + (window or self.window) + list(args))
        self.assertEqual(status, code, out.getvalue())
        return out.getvalue()

    def page(self, key="777", token=None, more=None):
        user = dict(id=self.account["user_id"], protected=False,
                    username=self.account["handle"], description="omit-this")
        post = dict(id=key, text="Example\n<b>release</b>", author_id=user["id"],
                    created_at="2026-01-01T00:00:00.000Z", geo="omit-this")
        meta = dict(result_count=1)
        if more:
            meta["next_token"] = more
        return dict(url=self.url + ("&pagination_token=" + token if token else ""),
                    response=dict(meta=meta, data=[post], includes=dict(users=[user])))

    def load(self, name, pages, code=0, window=None):
        files.save_lines(self.pages, pages)
        folder = self.root / name
        output = self.cli("--pages", str(self.pages), "--out", str(folder), code=code, window=window)
        if code == 2:
            return
        self.assertNotIn("omit-this", output)
        self.assertNotIn("cursor1", output)
        receipt = files.read(folder / "receipt.json")
        self.assertEqual(files.decode(output), receipt)
        if code:
            self.assertIsNone(receipt["checkpoint"])
            self.assertFalse((folder / "observations.jsonl").exists())
            self.assertEqual(receipt["coverage"], "gap")
        return receipt

    def test_snapshot_increment(self):
        self.assertTrue(self.url.startswith("https://api.x.com/2/users/1234567890123456789/tweets?"))
        self.assertIn("start_time=2026-01-01T00%3A00%3A00Z", self.url)
        receipt = self.load("a", [self.page(more="cursor1"), self.page("776", token="cursor1")])
        self.assertEqual((receipt["pages"], receipt["rows"]), (2, 2))
        rows = files.lines(self.root / "a/observations.jsonl")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["mode"], "backfill")
        self.assertNotIn("omit-this", str(rows))
        self.assertNotIn("<", rows[0]["text"])
        self.assertEqual(rows[0]["url"], "https://x.com/DemoLabExample/status/777")
        window = ["--previous", str(self.root / "a/receipt.json"), "--cutoff", "2026-01-03T00:00:00Z"]
        url = self.cli("--plan", window=window).strip()
        self.assertIn("start_time=2026-01-02T00%3A00%3A00Z", url)
        self.load("b", [self.page()], 1, window)
        self.assertEqual(receipt, files.read(self.root / "a/receipt.json"))
        self.cli("--plan", code=2, window=["--previous", str(self.root / "b/receipt.json")] + window[2:])
        empty = dict(url=url, response=dict(meta=dict(result_count=0)))
        self.assertEqual(self.load("c", [empty], window=window)["phase"], "increment")
        self.load("a", [], 2)

    def test_pagination_gaps(self):
        first = self.page(more="cursor1")
        for i, pages in enumerate([[], [first], [first, self.page("2", "wrong")],
                                   [first, self.page("2", "cursor1", "cursor1")],
                                   [first, self.page(token="cursor1")], [self.page(), self.page("2")],
                                   [self.page(str(i+1), "p"+str(i) if i else None, "p"+str(i+1))
                                    for i in range(xfeed.MAX_PAGES + 1)]]):
            with self.subTest(i=i):
                self.load(str(i), pages, 1)

    def test_privacy_and_integrity(self):
        for i, mutate in enumerate([
            lambda p: p.update(errors=[{"detail": "omit-this"}]),
            lambda p: p["includes"]["users"][0].update(protected=True),
            lambda p: p["includes"]["users"][0].pop("protected"),
            lambda p: p["includes"]["users"][0].update(username="Other"),
            lambda p: p["data"][0].update(withheld={}),
            lambda p: p["data"][0].update(author_id="123"),
            lambda p: p["data"][0].update(created_at="2026-01-02T00:00:00Z"),
            lambda p: p["data"][0].update(created_at="2026-01-01T12:00:00"),
            lambda p: p["data"][0].update(community_id="123"),
            lambda p: p["data"][0].update(referenced_posts=[{"type": "retweeted"}]),
            lambda p: p["meta"].update(result_count=0),
        ]):
            with self.subTest(i=i):
                page = self.page()
                mutate(page["response"])
                self.load(str(i), [page], 1)

    def test_strict_clock_and_account(self):
        self.cli("--plan", code=2, window=["--start", "2026-01-01T00:00:00"] + self.window[2:])
        self.args[-1] = "not-allowed"
        self.cli("--plan", code=2)
