import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from newswire.article_cli import main
from newswire.model import normalize


URL = "https://example.org/a"
TITLE = "开源框架增加导出选项"
PUBLISHED = "2026-01-01T11:00:00+08:00"
SEEN = "2026-01-01T04:00:00Z"
STOP = "2026-01-01T05:00:00Z"
TEXT = "该框架版本 3.0 增加了两项导出选项，支持离线使用。"


class ArticleCliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.job = dict(html="a.html", url=URL, title=TITLE, observed_at=SEEN)
        self.page()

    def page(self, published=PUBLISHED, modified=None, text=TEXT):
        body = f'<meta property="article:published_time" content="{published}">'
        if modified:
            body += f'<meta property="article:modified_time" content="{modified}">'
        body += f"<article><h1>{TITLE}</h1><p>{text}</p></article>"
        (self.root / "a.html").write_bytes(body.encode())

    def invoke(self, *args):
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            code = main(["--root", str(self.root), "--cutoff", STOP, *args])
        return code, [json.loads(line) for line in stdout.getvalue().splitlines()]

    def one(self, **kwargs):
        args = []
        for key, value in dict(self.job, **kwargs).items():
            args.extend(["--" + key.replace("_", "-"), value])
        code, (row,) = self.invoke(*args)
        self.assertEqual(code, int(not row["usable_before_cutoff"]))
        if code:
            self.assertFalse(row["excerpt"])
        return row

    def test_saved_excerpt(self):
        row = self.one()
        self.assertEqual(row["missing"], ["modified"])
        self.assertEqual(row["published"], PUBLISHED)
        self.assertEqual(row["observed_at"], SEEN)
        data = (self.root / "a.html").read_bytes()
        self.assertEqual(row["sha256"], hashlib.sha256(data).hexdigest())
        p, = row["excerpt"]
        self.assertEqual(data[p["start"]:p["end"]], f"<p>{TEXT}</p>".encode())
        self.assertEqual(p["text"], TEXT)
        self.assertNotIn("verified", row)
        self.assertNotIn("mode", row)

    def test_cutoff_and_clocks(self):
        self.page(modified="2026-01-01T03:45:00Z")
        self.assertTrue(self.one()["usable_before_cutoff"])
        self.page(modified=STOP)
        row = self.one()
        self.assertEqual(row["modified"], STOP)
        self.assertEqual(row["published"], PUBLISHED)
        self.assertIn("modified_at_or_after_cutoff", row["reasons"])
        self.page(modified="2026-01-01T12:00:00")
        self.assertIn("modified_no_offset", self.one()["reasons"])
        self.page(published="2026-01-01")
        self.assertIn("published_date_only", self.one()["reasons"])
        self.page(published="2026-01-01T11:00:00")
        self.assertIn("published_no_offset", self.one()["reasons"])
        self.page(published="2026-01-02T11:00:00+08:00")
        self.assertIn("published_at_or_after_cutoff", self.one()["reasons"])
        self.page()
        self.assertIn("observed_at_or_after_cutoff", self.one(observed_at=STOP)["reasons"])
        self.assertIn("invalid_observed_at", self.one(observed_at=SEEN[:-1])["reasons"])

    def test_invalid_inputs(self):
        self.assertEqual(self.one(url="http://example.org")["reasons"], ["invalid_url"])
        self.assertEqual(self.one(title="Another article")["reasons"], ["mismatch"])
        self.page(text="")
        self.assertEqual(self.one()["reasons"], ["empty"])
        with self.assertRaises(SystemExit):
            self.invoke("--ht", "a.html")

    def test_paths(self):
        (self.root / "link.html").symlink_to("a.html")
        os.mkfifo(self.root / "pipe.html")
        for name in ("../a.html", str(self.root / "a.html"), "link.html", "pipe.html", "key.txt"):
            self.assertEqual(self.one(html=name)["reasons"], ["invalid_html_file"])

    def test_focus_batch(self):
        item = normalize(dict(desk="ai", topic="model", source="sample", family="sample",
                              origin="primary", url=URL, title=TITLE, observed=PUBLISHED,
                              published=PUBLISHED, basis="explicit", mode="captured"))
        (self.root / "evidence.ndjson").write_text(json.dumps(item))
        job = dict(html="a.html", id=item["id"], observed_at=SEEN)
        jobs = [job, dict(job, url=URL + "b"), dict(job, title="other"), dict(job, id="1"*20)]
        (self.root / "jobs.ndjson").write_text("\n".join(map(json.dumps, jobs)) + "\n{")
        code, rows = self.invoke("--batch", "jobs.ndjson", "--evidence", "evidence.ndjson")
        self.assertEqual(code, 1)
        self.assertEqual(rows[0]["observed_at"], SEEN)
        self.assertEqual(rows[0]["url"], URL)
        self.assertEqual(rows[0]["id"], item["id"])
        self.assertEqual([r["reasons"] for r in rows],
                         [[], ["url_mismatch"], ["title_mismatch"], ["unknown_id"], ["invalid_job"]])
