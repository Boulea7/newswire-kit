from contextlib import redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import files, post_chain as chain

SOURCE = "https://codex-reset.app/events/00000000-0000-0000-0000-000000000001"
INDEX = "https://digintoai.com/en/reset"
API = "https://whenreset.app/api/v1/latest.json"
FEED = "https://whenreset.app/codex/feed.xml"
POST = "https://x.com/demo_lab/status/100001"
END = "2026-01-01T04:30:00Z"
LATER = "2026-01-01T05:00:00Z"


def trail():
    return f"""<article>
    <a href="{POST}">Public source</a>
    <p>Original publication · <time datetime="2026-01-01T00:30:00Z">00:30</time></p>
    <p>First observed · <time datetime="2026-01-01T00:34:00Z">00:34</time></p>
    </article>"""


def announcement():
    return f"""<li data-announcement-id="sample"><p>
    We expected to finish by 4:45 p.m. PST (January 1 at 00:45 UTC).
    The timestamp here records when we received the report.
    The publisher did not specify the actual completion time.</p>
    <dl><dt>Event time</dt><dd><time datetime="2026-01-01T08:43:00+08:00">08:43</time></dd>
    <dt>Published</dt><dd><time datetime="2025-12-31T23:57:12Z">23:57</time></dd></dl>
    <a href="{POST}">original</a></li>"""


def latest():
    return chain.compact(dict(schema="whenreset/v1", generated_at="2026-01-01T00:48:23Z",
            products={"codex": {"latest_event": {
                "id": "100001", "url": POST, "source": "Demo_Lab", "ts": "2026-01-01T00:30:00Z"}}}))


def feed():
    return f"""<feed xmlns="http://www.w3.org/2005/Atom"><id>{FEED}</id>
    <entry><id>tag:whenreset.app,2026:codex/100001</id><published>2026-01-01T00:32:00Z</published>
    <summary>虚构测试
原帖：{POST}</summary></entry></feed>"""


def fixture(folder):
    items = []
    for i, (url, body) in enumerate(((SOURCE, trail()), (INDEX, announcement()), (API, latest()), (FEED, feed()))):
        path = folder / f"{i}.data"
        path.write_text(body, encoding="utf-8")
        items.append(dict(file=path.name, sha256=sha256(path.read_bytes()).hexdigest(),
                          url=url, observed="2026-01-01T04:00:00Z", recorded=END if i == 3 else "2026-01-01T04:05:00Z"))
    name = folder/"input.json"
    files.save(name, items)
    return name, sha256(name.read_bytes()).hexdigest()


class PostChainTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(self.enterContext(TemporaryDirectory()))
        self.name, self.pin = fixture(self.d)

    def review(self, index, **update):
        rows = files.read(self.name)
        rows[index].update(update)
        files.save(self.name, rows)
        return chain.report(self.name, LATER, sha256(self.name.read_bytes()).hexdigest())

    def test_source_is_not_confirmed_and_duplicate_hosts_count_once(self):
        obj = chain.report(self.name, LATER, self.pin)
        group, = obj["by_cutoff"]
        self.assertEqual(len(group["records"]), 4)
        self.assertEqual((len(group["sources"]), group["cited_posts"]), (3, 1))
        self.assertEqual(group["source_claims"], ["2026-01-01T00:30:00Z"])
        self.assertEqual(group["flags"], ["completion_unspecified","tracker_predates_source_claim"])
        self.assertIsNone(group["completion"])
        self.assertFalse(group["verified_original"])
        self.assertIsNone(obj["personal_quota"])
        times, = [q["clocks"] for q in group["records"] if q["host"] == "digintoai.com"]
        self.assertEqual(times["expected_utc_nearest_year"], "2026-01-01T00:45:00Z")
        self.assertEqual(times["tracker_received"], "2026-01-01T00:43:00Z")
        self.assertNotIn("tracker_event", times)

    def test_no_mixing_after_deadline(self):
        data = chain.report(self.name, END, self.pin)
        self.assertEqual(len(data["by_cutoff"][0]["records"]), 3)
        self.assertEqual(len(data["late"][0]["records"]), 1)
        self.assertEqual(data["late"][0]["source_claims"], [])
        self.assertEqual(chain.report(self.name, "2026-01-01T04:02:00Z", self.pin)["by_cutoff"], [])

    def test_separate_posts_and_author_disagreement(self):
        other = announcement().replace("100001", "100002")
        diff_author = announcement().replace("demo_lab", "demo_lab_2")
        q = (other + diff_author).encode()
        (self.d/"1.data").write_bytes(q)
        data = self.review(1, sha256=sha256(q).hexdigest())
        one,two = data["by_cutoff"]
        self.assertIn("author_conflict", one["flags"])
        self.assertEqual(two["post_id"], "100002")
        self.assertEqual(two["source_claims"], [])

    def test_do_not_extract_an_unrelated_time_or_another_block(self):
        wrong = announcement().replace("4:45 p.m. PST (", "4 pm. Other news: (")
        rows = chain.parse(wrong, INDEX)[1]
        self.assertNotIn("expected_utc_nearest_year", rows[0][2])
        y = announcement().replace("when we received", "when we published")
        self.assertIn("tracker_event", chain.parse(y, INDEX)[1][0][2])
        z = announcement().replace("Event time", "Published")
        host, items, ignored = chain.parse("<script>"+announcement()+"</script>"+z+y, INDEX)
        self.assertEqual((len(items), ignored), (1, {"ambiguous_block": 1}))

    def test_expected_time_only_near_observation(self):
        around = datetime(2025, 12, 31, 23, 59, tzinfo=timezone.utc)
        words = "It was expected to finish by January 1 at 01:15 UTC"
        self.assertEqual(chain.target_time(words, around), "2026-01-01T01:15:00Z")
        self.assertIsNone(chain.target_time(words.replace("January", "March"), around))
        self.assertIsNone(chain.target_time(words + ". " + words, around))
        self.assertIsNone(chain.target_time(words.replace("UTC", "local time"), around))

    def test_explicit_zone_conflict_withholds_estimate(self):
        for other in ("4 p.m. PST", "4:45 p.m. PDT", "4:45 p.m. PST (7 p.m. EST,"):
            wrong = announcement().replace("4:45 p.m. PST", other)
            row, = chain.parse(wrong, INDEX)[1]
            self.assertIn("estimate_zone_conflict", row[3])
            self.assertNotIn("expected_utc_nearest_year", row[2])

    def test_claim_labels_and_sources_are_distinct(self):
        pending = announcement().replace("We expected", "Time unconfirmed. Another reset is scheduled."
                        " He gave no exact time or list of eligible plans. We expected")
        api = latest().replace('"id":', '"type":"reset","scope":"all","id":')
        for i, body in ((1, pending), (2, api)):
            raw = body.encode()
            (self.d/f"{i}.data").write_bytes(raw)
            data = self.review(i, sha256=sha256(raw).hexdigest())
        group, = data["by_cutoff"]
        self.assertTrue({"scope_disagreement", "status_disagreement"} <= set(group["flags"]))
        refs = {row["source_url"]: row for row in group["records"]}
        self.assertEqual(refs[INDEX]["claims"], {"scope":"unspecified", "status":"scheduled_time_unknown"})
        self.assertEqual(refs[API]["claims"], {"scope":"all", "status":"reset_label"})
        self.assertEqual(refs[INDEX]["locator"], "sample")
        self.assertEqual(refs[FEED]["locator"], "tag:whenreset.app,2026:codex/100001")
        self.assertTrue(all(row["post_url"] == POST for row in refs.values()))
        self.assertFalse(group["verified_original"])
        self.assertIsNone(group["completion"])

    def test_index_and_show_keep_cutoff(self):
        def cli(*options):
            out = StringIO()
            with redirect_stdout(out):
                chain.main([str(self.name), "--pin", self.pin, "--cutoff", END, *options])
            return files.decode(out.getvalue())
        index = cli("--index")
        self.assertEqual(index["by_cutoff"][0][:3], ["100001", 3, 3])
        self.assertEqual(index["late"], [["100001", 1, 1, []]])
        self.assertNotIn(POST, str(index))
        self.assertEqual(cli("--show", "100001"), cli())
        with self.assertRaisesRegex(ValueError, "post not found"):
            chain.select(cli(), show="100002")

    def test_reject_bad_html(self):
        for bad in [trail().replace("/status/", "/detail/"), trail().replace("<a ", "<a hidden "),
                    trail().replace("<a ", '<a href="' + POST + '"></a><a '),
                    trail().replace("00:30:00Z", "00:30:00"),
                    trail().replace("First observed", "First saved"),
                    trail().replace(POST, POST + "?s=20"),
                    trail().replace("</article>", "")]:
            with self.assertRaises(ValueError):
                chain.parse(bad, SOURCE)

    def test_malformed_feeds(self):
        for raw, url in [(feed().replace("codex/100001", "codex/100002"), FEED),
                         (feed().replace("原帖：", ""), FEED), ("<!DOCTYPE test>"+feed(), FEED),
                         (latest().replace("Demo_Lab", "Another"), API), ('{"x":0,"x":1}', API),
                         (feed(), API), (trail(), "https://example.org/events/123")]:
            with self.assertRaises(ValueError):
                chain.parse(raw, url)

    def test_receipts_and_pins(self):
        with self.assertRaises(ValueError):
            self.review(0, file="../0.data")
        with self.assertRaises(ValueError):
            self.review(0, file="0.data", observed=LATER)
        with self.assertRaises(ValueError):
            chain.report(self.name, LATER, self.pin)
        self.name, self.pin = fixture(self.d)
        (self.d/"0.data").write_text("new", encoding="utf-8")
        with self.assertRaises(ValueError):
            chain.report(self.name, LATER, self.pin)

    def test_alias_is_not_a_second_source(self):
        x = trail().replace("https://x.com", "https://twitter.com")
        self.assertEqual(chain.parse(x, SOURCE)[1], chain.parse(trail(), SOURCE)[1])
        with self.assertRaises(ValueError):
            self.review(0, file="1.data", sha256=sha256((self.d/"1.data").read_bytes()).hexdigest(), url=INDEX)

    def test_clock_later_than_receipt(self):
        item = self.review(0, observed="2026-01-01T00:31:00Z")
        self.assertIn("future_clock", item["by_cutoff"][0]["flags"])

    def test_cli_no_private_text_or_instructions(self):
        out = StringIO()
        with redirect_stdout(out):
            chain.main([str(self.name), "--pin", self.pin, "--cutoff", END])
        self.assertEqual(files.decode(out.getvalue()), chain.report(self.name, END, self.pin))
        self.assertNotIn("The publisher", out.getvalue())
