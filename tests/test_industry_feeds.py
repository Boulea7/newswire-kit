"""Offline checks for the optional industry registry."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import collect, ledger, parse


SOURCES = Path(__file__).resolve().parents[1] / "sources"
INDUSTRY = SOURCES / "industry.ndjson"
FEED = "https://feeds.megaphone.fm/nopriors"
OBSERVED = "2026-01-07T20:00:00Z"


def episode(guid, link=""):
    return f"""<item><title>Chip executive interview</title>
    <guid isPermaLink="false">{guid}</guid>{link}
    <pubDate>Fri, 02 Jan 2026 11:00:00 -0000</pubDate>
    <description>Factory capacity</description>
    <enclosure url="https://media.example/episode.mp3" type="audio/mpeg"/>
    </item>"""


def rss(*items):
    return ("<rss><channel>" + "".join(items) + "</channel></rss>").encode()


class IndustryFeedsTests(unittest.TestCase):
    def setUp(self):
        self.sources = {s["id"]: s for s in collect.registry([INDUSTRY])}
        self.podcast = self.sources["no-priors"]

    def test_registry(self):
        self.assertEqual(self.podcast["url"], FEED)
        self.assertEqual(self.sources["wallstreetcn"]["url"],
                         "https://dedicated.wallstreetcn.com/rss.xml")
        others = set(SOURCES.glob("*.ndjson")) - {INDUSTRY}
        entries = collect.registry([INDUSTRY, *sorted(others)])
        for src in self.sources.values():
            self.assertEqual((src["kind"], src["desk"]), ("rss", "hardware"))
            self.assertEqual(sum(e["url"] == src["url"] for e in entries), 1)

    def test_metadata_only_and_time_windows(self):
        first = "11111111-1111-4111-8111-111111111111"
        second = "22222222-2222-4222-8222-222222222222"
        body = rss(episode(first), episode(second, "<link>https://no-priors.com/</link>"),
                   episode("not-an-id"), episode(""))
        with TemporaryDirectory() as tmp, ledger.connect(Path(tmp) / "db", create=True) as db:
            with patch.object(collect, "fetch", return_value=(body, {"status": 200})) as get, \
                    patch.object(collect, "now", return_value=OBSERVED), \
                    patch.object(ledger, "now", return_value="2026-01-07T20:00:01Z"):
                result, = collect.collect(db, [self.podcast])
            get.assert_called_once()
            self.assertEqual(get.call_args.args, (FEED,))
            self.assertEqual(result["clocks"], {"explicit": 2})
            cutoff = "2026-01-08T00:00:00Z"
            self.assertFalse(ledger.window(db, "hardware", cutoff, hours=24))
            self.assertFalse(ledger.window(db, "hardware", OBSERVED, hours=168))
            week = ledger.window(db, "hardware", cutoff, hours=168)
            self.assertEqual({item["url"] for item in week}, {FEED + "#" + g for g in (first, second)})
            for item in week:
                self.assertEqual(item["published"], "2026-01-02T11:00:00+00:00")
                self.assertEqual(item["text"], "Factory capacity")

    def test_other_feed_does_not_inherit_exception(self):
        guid = "33333333-3333-4333-8333-333333333333"
        body = rss(episode(guid), episode(guid, "<link>https://other.example/show</link>"))
        other = dict(self.podcast, url=FEED + "-other")
        row, = parse.parse_items(other, body, observed=OBSERVED)
        self.assertEqual(row["url"], "https://other.example/show")
        self.assertEqual((row["published"], row["basis"]), (None, "unknown"))

    def test_report_preserves_attribution_in_description(self):
        article = rss("""<item><title>Supply update</title><link>https://news.example/report</link>
          <pubDate>Tue, 06 Jan 2026 18:00:00 +0800</pubDate>
          <description><![CDATA[<p>某券商预计 NAND 库存下降。</p>]]></description></item>""")
        row, = parse.parse_items(self.sources["wallstreetcn"], article, observed=OBSERVED)
        self.assertEqual((row["text"], row["origin"]), ("某券商预计 NAND 库存下降。", "report"))
        self.assertEqual(row["published"], "2026-01-06T18:00:00+08:00")
