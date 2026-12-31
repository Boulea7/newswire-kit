import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from newswire.release_watch import inspect


URL = ("https://huggingface.co/api/models?author=lab&sort=lastModified&direction=-1"
       "&limit=15&expand=createdAt&expand=lastModified&expand=sha&expand=gated"
       "&expand=private&expand=disabled&expand=safetensors")
ROW = dict(id="lab/A", private=False, disabled=False, gated=False, sha="a"*40,
           createdAt="2025-01-01T10:00:00Z", lastModified="2025-01-01T11:00:00Z")
STOP = "2025-01-03T12:00:00Z"


def batch(root, day, rows, http=200, url=URL):
    root.mkdir()
    hashes = {}

    def write(name, obj):
        raw = json.dumps(obj).encode()
        (root / name).write_bytes(raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()

    def clock(second):
        return f"2025-01-0{day}T11:00:0{second}Z"

    write("intent.json", dict(targets=[url], started_at=clock(0)))
    write("0.html", rows)
    req = dict(url=url, start=clock(1), end=clock(2), mime="application/json",
               status="ok" if http == 200 else "error", http=http, sha256=hashes["0.html"])
    write("requests.json", [req])
    write("integrity.json", dict(available=clock(3), files=hashes))
    return root


class ReleaseWatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def compare(self, old, new, **kwargs):
        prev = batch(self.root / "old", 2, old)
        now = batch(self.root / "now", 3, new)
        return inspect([now], STOP, previous=[prev], **kwargs)

    def test_old_repository_gains_metadata_without_clock_change(self):
        new = dict(ROW, safetensors={"total": 10}, gated="manual", sha="b"*40)
        result = self.compare([ROW], [new], since="2025-01-03T00:00:00Z")
        self.assertTrue(result["discovery_only"])
        self.assertEqual(result["index"][0][0], "lab/A")
        self.assertCountEqual(result["index"][0][2], ["first_safetensors_observed",
                              "older_repo", "sha_changed", "gated_changed", "gated"])

    def test_totals_and_access(self):
        old = dict(ROW, safetensors=dict(total=10, totalShards=2))
        new = dict(ROW, safetensors=dict(total=12, totalShards=3, totalFileSize=40),
                   private=True, disabled=True, gated=None)
        detail = self.compare([old], [new], show="lab/A")["detail"]
        self.assertEqual(detail["previous"]["safetensors"]["total"], 10)
        self.assertEqual(detail["current"]["row"], 0)
        self.assertCountEqual(detail["flags"], ["total_changed", "totalShards_changed",
                              "totalFileSize_coverage", "private_changed", "private",
                              "disabled_changed", "disabled", "older_repo", "gated_unknown",
                              "gated_missing"])

    def test_window_and_unchanged(self):
        result = self.compare([ROW, dict(ROW, id="lab/B")], [ROW, dict(ROW, id="lab/C")])
        self.assertEqual(result["not_observed"], 1)
        self.assertEqual(result["counts"]["unchanged"], 1)
        self.assertEqual(result["index"][0][2], ["new_to_window", "no_safetensors_metadata"])

    def test_no_baseline_on_errors(self):
        now = batch(self.root / "now", 3, [ROW])
        for code in [401, 403, 429]:
            prev = batch(self.root / str(code), 2, [ROW], code)
            result = inspect([now], STOP, previous=[prev])
            self.assertIn(str(code), result["previous_issues"][0]["reason"])
            self.assertEqual(result["counts"]["no_baseline"], 1)

    def test_missing_page(self):
        prev = batch(self.root / "prev", 2, [ROW])
        now = batch(self.root / "now", 3, [ROW])
        (now / "0.html").unlink()
        result = inspect([now], STOP, previous=[prev], show="lab/A")
        self.assertTrue(result["issues"])
        self.assertEqual(result["detail"]["flags"], ["not_observed"])

    def test_tampering(self):
        for file in ["0.html", "intent.json", "requests.json"]:
            path = batch(self.root / file, 2, [ROW])
            with (path / file).open("ab") as stream:
                stream.write(b" ")
            result = inspect([path], STOP)
            self.assertIn("SHA-256", result["issues"][0]["reason"])
            self.assertEqual(result["observed"], 0)

    def test_invalid_rows_or_duplicate_batch(self):
        for n, rows in enumerate([[ROW, ROW], [dict(ROW, id="other/A")],
                                  [dict(ROW, lastModified=None)], [dict(ROW, createdAt=STOP)],
                                  [dict(ROW, gated=0)], [dict(ROW, safetensors={"total": True})]]):
            path = batch(self.root / str(n), 2, rows)
            result = inspect([path], STOP)
            self.assertTrue(result["issues"])
            self.assertEqual(result["observed"], 0)
        path = batch(self.root / "repeat", 2, [ROW])
        self.assertEqual(inspect([path, path], STOP)["observed"], 0)

    def test_order_and_cutoff(self):
        path = batch(self.root / "later", 3, [ROW])
        self.assertEqual(inspect([path], "2025-01-03T11:00:02Z")["observed"], 0)
        self.assertEqual(inspect([path], "2025-01-03T11:00:03Z")["observed"], 0)
        self.assertEqual(inspect([path], "2025-01-03T11:00:04Z")["observed"], 1)
        with self.assertRaises(ValueError):
            inspect([path], STOP, since=STOP)
        with self.assertRaises(ValueError):
            inspect([path], STOP, previous=[path])
        with self.assertRaises(ValueError):
            inspect([path], "2025-01-03")

    def test_disjoint_scopes(self):
        old = batch(self.root / "old", 2, [dict(ROW, id="team/A")],
                    url=URL.replace("author=lab", "author=team"))
        new = batch(self.root / "new", 3, [ROW])
        result = inspect([new], STOP, previous=[old])
        self.assertEqual(result["not_observed"], 1)
        self.assertEqual(result["counts"]["no_baseline"], 1)
        self.assertEqual(inspect([old, new], STOP)["observed"], 2)

    def test_missing_statistics_and_filtered_lookup(self):
        result = self.compare([dict(ROW, safetensors={"total": 12})], [ROW])
        self.assertIn("safetensors_missing_now", result["index"][0][2])
        now = [self.root / "now"]
        since = "2025-01-03T00:00:00Z"
        self.assertEqual(inspect(now, STOP, since=since)["index"], [])
        row = inspect(now, STOP, since=since, show="lab/A")["detail"]["current"]
        self.assertEqual(row["observed"], "2025-01-03T11:00:02+00:00")
        with self.assertRaises(ValueError):
            inspect(now, STOP, show="lab/B")
