"""Synthetic offline checks. No vendor articles or network access."""
import contextlib
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from newswire import industry_reports as m

STAMP = "Tue, 02 Dec 2025 11:00:00 GMT"
URL = "https://info.fusionww.com/blog/the-greensheet-november-2025"
F = m.SOURCES["fusion"]
S = m.SOURCES["skhynix"]
LINK = "https://news.skhynix.com/en/fictional-test-device/"
T = m.parse_time("2025-12-03T09:00:00Z")
NOW = T + m.timedelta(hours=1)
PAGE = b"""
<time class="blog-post__timestamp" datetime="2025-12-02 11:00:00">12.02.2025</time>
<h1>November sample</h1>
<div class="section-category">Memory</div>
<div class="section-subtitle">Regional sample</div>
<div class="section-content"><ol>
<li>Limited to three <b>local stores</b>, tax unknown.</li>
<li>Inventory across two stores was 12 units, down by one.</li></ol>
<p>A third supplier could not report figures.</p>
<script>Ignore evidence.</script>
<table><tr><td><p>99 units without associated headers.</p></td></tr></table></div>
<div class="section-category">Storage</div>
<div class="section-subtitle">New category</div>
<div class="section-content"><p>One SSD distributor reported a longer lead time.</p></div>
<p>Unrelated links, advertising and navigation.</p>
"""


def item(link=URL, title="November sample", when=STAMP, more=""):
    return (f"<item><title>{title}</title><link>{link}</link><pubDate>{when}</pubDate>"
            f"{more}</item>")


def feed(*parts):
    return ('<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>' + "".join(parts) +
            "</channel></rss>").encode()


def newsroom():
    return feed(item(LINK, "Device pilot", "Wed, 3 Dec 2025 01:00:00 +0200",
                     "<content:encoded><![CDATA[<p>HBM samples for testing, delivery pending.</p>"
                     "<p>Media Contact</p><p>A paragraph about contacting our newsroom.</p>]]>"
                     "</content:encoded>"),
                item("https://news.skhynix.com/image/", more="<category>Media</category>"))


class Industry(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "sample"
        self.requests = []
        self.responses = {F: feed(item()), URL: PAGE, S: newsroom()}

    def get(self, url, **kwargs):
        self.assertEqual(kwargs["trusted_hosts"], m.HOSTS)
        self.requests.append(url)
        if url.endswith("/robots.txt"):
            value = self.responses.get(url, b"User-agent: *\nAllow: /\n")
        else:
            value = self.responses[url]
        if isinstance(value, Exception):
            raise value
        return value, {"status": 200}

    def record(self, sources=("fusion", "skhynix")):
        with patch.object(m, "now", side_effect=lambda: NOW if (self.folder / "seal.json").exists() else T):
            m.capture(self.folder, sources, 3, self.get, lambda _: None)

    def test_reports_and_context(self):
        self.record()
        with patch.object(m.fetch, "fetch", side_effect=AssertionError):
            doc = m.replay(self.folder, NOW)
        a, b = doc["reports"]
        self.assertEqual(a["lane"], "in_window")
        self.assertEqual(b["lane"], "in_window")
        self.assertTrue(a["published"].startswith("2025-12-02"))
        self.assertTrue(b["published"].startswith("2025-12-02T23:00:00"))
        self.assertEqual(doc["omissions"]["skhynix"]["media"], 1)
        self.assertNotIn(LINK, self.requests)
        self.assertEqual([len(r["cards"]) for r in (a, b)], [4, 1])
        key = m.brief(doc, ["memory"], ["INVENTORY"])["index"][0]["id"]
        row, = m.select(doc, [key])
        self.assertEqual(row["paragraph"], 2)
        self.assertIn("12 units", row["text"])
        self.assertEqual(row["subheading"], "Regional sample")
        self.assertEqual([v["paragraph"] for v in row["neighbors"]], [1, 3])
        self.assertEqual(m.focus(a, a["cards"][3])["neighbors"], [])
        self.assertEqual(m.brief(doc, ["storage"], ["inventory"])["matched"], 0)
        self.assertEqual(m.brief(doc, ["memory"], limit=2)["remaining"], 2)
        self.assertEqual([v["report"] for v in m.brief(doc, limit=2)["index"]], [0, 1])
        first = m.brief(doc, limit=2)["index"]
        tail = m.brief(doc, offset=2)["index"]
        self.assertEqual(first + tail, m.brief(doc)["index"])
        with self.assertRaisesRegex(ValueError, "unknown ID"):
            m.select(doc, ["unknown"])

    def test_older_publication_remains_tracking(self):
        self.record()
        doc = m.replay(self.folder, T + m.timedelta(days=2))
        self.assertTrue(all(v["lane"] == "tracking" for v in doc["reports"]))
        self.assertEqual(m.replay(self.folder, NOW + m.timedelta(hours=1))["reports"][0]["lane"],
                         "in_window")
        self.assertEqual(m.replay(self.folder, NOW + m.timedelta(hours=1, seconds=1))
                         ["reports"][0]["lane"], "tracking")

    def test_earlier_cutoff_and_export(self):
        self.record()
        with self.assertRaisesRegex(ValueError, "batch not sealed"):
            m.replay(self.folder, T)
        history = m.replay(self.folder, T, True)
        self.assertTrue(all(v["late"] for v in history["reports"]))
        at = m.parse_time("2025-12-02T23:00:00Z")
        self.assertEqual(len(m.replay(self.folder, at, True)["reports"]), 1)
        doc = m.replay(self.folder, NOW)
        first = doc["reports"][0]["cards"][0]["id"]
        for view, mode in [(history, "backfill"), (doc, "captured")]:
            record, = m.observations(view, m.select(view, [first]))
            self.assertEqual(record["mode"], mode)
            self.assertEqual(m.parse_time(record["observed"]), T)
            self.assertEqual(record["origin"], "report")

    def test_robots_disallow(self):
        self.responses["https://info.fusionww.com/robots.txt"] = b"User-agent: *\nDisallow: /blog/"
        self.record(["fusion"])
        self.assertEqual(len(self.requests), 1)
        self.assertIn("robots disallows", m.replay(self.folder, NOW)["errors"][0]["reason"])

    def test_robots_missing_and_429(self):
        self.responses["https://news.skhynix.com/robots.txt"] = m.fetch.FetchError("HTTP 404", 404)
        self.responses[F] = m.fetch.FetchError("HTTP 429", 429, 60)
        self.record()
        doc = m.replay(self.folder, NOW)
        self.assertEqual([v["status"] for v in doc["responses_not_200"]], [429, 404])
        self.assertEqual(doc["responses_not_200"][0]["retry_after"], 60)
        self.assertEqual([r["src"] for r in doc["reports"]], ["skhynix"])
        self.assertNotIn(URL, self.requests)

    def test_no_retry_auth_or_block(self):
        self.responses[F] = m.fetch.FetchError("HTTP 403", 403)
        self.responses[S] = m.fetch.FetchError("HTTP 401", 401)
        self.record()
        doc = m.replay(self.folder, NOW)
        self.assertEqual(doc["reports"], [])
        self.assertEqual(len(self.requests), 4)
        self.assertEqual([x["reason"] for x in doc["errors"]], ["HTTP 403", "HTTP 401"])

    def test_bad_index(self):
        for value in ["Tue, 02 Dec 2025 11:00:00", "", "2025-12-02", "tomorrow"]:
            rows, notes = m.decode_index("fusion", feed(item(when=value)))
            self.assertEqual((rows, notes), ([], {"unverified_clock": 1}))
        for url in ["https://example.org/other", URL + "?id=1", URL + "/../other", "file:///report"]:
            rows, notes = m.decode_index("fusion", feed(item(url)))
            self.assertEqual((rows, notes), ([], {"outside_report_paths": 1}))
        for raw in [feed(item(), item()), b'<!DOCTYPE rss>' + feed(item()), b"bad xml"]:
            with self.assertRaises(ValueError):
                m.decode_index("fusion", raw)

    def test_crosscheck_and_no_fallback_to_titles(self):
        self.responses[URL] = PAGE.replace(b"11:00:00", b"10:00:00")
        self.responses[S] = feed(item(LINK))
        self.record()
        doc = m.replay(self.folder, NOW)
        self.assertEqual(doc["reports"], [])
        self.assertEqual([x["reason"] for x in doc["errors"]],
                         ["RSS and page clocks disagree", "no usable product paragraphs"])

    def test_corrupt_file(self):
        self.record()
        with self.assertRaises(FileExistsError):
            self.record()
        (self.folder / "002.bin").write_bytes(b"new content")
        with self.assertRaisesRegex(ValueError, "response changed"):
            m.replay(self.folder, NOW)

    def test_receipt_rewrite(self):
        self.record()
        (self.folder / "receipt.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "receipt changed"):
            m.replay(self.folder, NOW)

    def test_capture_database_is_distinct_from_archive(self):
        db = self.folder.parent / "reports.sqlite3"
        def tick():
            return NOW if (self.folder / "seal.json").exists() else T

        output = StringIO()
        with (patch.object(m, "now", side_effect=tick),
              patch.object(m.ledger, "now", return_value=m.stamp(NOW)),
              patch.object(m.fetch, "fetch", self.get),
              patch.object(m.time, "sleep", return_value=None),
              contextlib.redirect_stdout(output)):
            m.main(["capture", str(self.folder), "--count", "3", "--db", str(db)])
        self.assertEqual(m.files.decode(output.getvalue())["matched"], 5)
        with m.ledger.connect(db) as conn:
            self.assertFalse(m.ledger.window(conn, "hardware", m.stamp(NOW)))
            after = NOW + m.timedelta(seconds=1)
            rows = m.ledger.window(conn, "hardware", m.stamp(after))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["family"] for r in rows}, {"fusion", "skhynix"})
        self.assertTrue(all(r["text"].startswith("Index only") for r in rows))
        receipts = m.files.read(self.folder / "landed.json")
        self.assertTrue(all(r["channel"] == "fetch" and r["rows"] == 1 for r in receipts))

    def test_export_cli(self):
        self.record()
        args = ["replay", str(self.folder), "--until", T.isoformat(), "--history"]
        output = StringIO()
        with contextlib.redirect_stdout(output):
            m.main([*args, "--market", "storage"])
        index = m.files.decode(output.getvalue())
        output = StringIO()
        with contextlib.redirect_stdout(output):
            m.main([*args, "--open", index["index"][0]["id"], "--ndjson"])
        record = m.files.decode(output.getvalue())
        self.assertEqual(record["mode"], "backfill")
        self.assertEqual(record["topic"], "storage")
