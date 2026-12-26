import unittest

from newswire.parse import parse_items


SOURCE = dict(kind="rss", id="demo", desk="hardware", family="demo", origin="report", topic="pc")
NOW = "2026-01-03T12:00:00+09:00"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RSS = "http://purl.org/rss/1.0/"
DC = "http://purl.org/dc/elements/1.1/"


def parse(xml):
    return parse_items(SOURCE, xml.encode(), observed=NOW)


class RdfTests(unittest.TestCase):
    def test_root_items_in_document_order(self):
        rows = parse(f"""<rdf:RDF xmlns:rdf="{RDF}" xmlns="{RSS}" xmlns:dc="{DC}">
          <channel rdf:about="https://example.org/">
            <dc:date>{NOW}</dc:date>
            <items><rdf:Seq>
              <rdf:li rdf:resource="https://example.org/new"/>
              <rdf:li rdf:resource="https://example.org/old"/>
            </rdf:Seq></items>
            <item><title>nested</title><link>https://example.org/nested</link></item>
          </channel>
          <item rdf:about="https://example.org/old">
            <dc:date>2026-01-01T08:00:00+09:00</dc:date>
            <description><![CDATA[<p>新製品</p>]]></description>
            <link>https://example.org/old</link><title>秋葉原</title>
          </item>
          <item rdf:about="https://example.org/new">
            <title>PC</title><link>https://example.org/new</link>
            <dc:date>2026-01-02T08:00:00+09:00</dc:date>
          </item>
          <item><title>undated</title><link>https://example.org/extra</link></item>
          <item rdf:about="https://example.org/missing"><title>missing link</title></item>
        </rdf:RDF>""")
        self.assertEqual([(r["title"], r["published"], r["basis"]) for r in rows], [
            ("秋葉原", "2026-01-01T08:00:00+09:00", "explicit"),
            ("PC", "2026-01-02T08:00:00+09:00", "explicit"),
            ("undated", None, "unknown"),
        ])
        self.assertEqual((rows[0]["url"], rows[0]["text"]), ("https://example.org/old", "新製品"))

    def test_namespace_uris(self):
        [row] = parse(f"""<r:RDF xmlns:r="{RDF}" xmlns:s="{RSS}" xmlns:d="{DC}">
          <s:channel/>
          <item><title>wrong</title><link>https://example.org/no</link></item>
          <s:item><title>wrong</title><s:title>right</s:title>
            <link>https://example.org/no</link><s:link>https://example.org/yes</s:link>
            <pubDate>{NOW}</pubDate><d:date>2026-01-02</d:date>
          </s:item>
        </r:RDF>""")
        self.assertEqual((row["title"], row["url"], row["published"], row["basis"]),
                         ("right", "https://example.org/yes", "2026-01-02", "date"))

    def test_requires_rdf_root_and_one_rss_channel(self):
        for root, channel in [("urn:other", "<channel/>"), (RDF, ""), (RDF, "<channel/><channel/>"),
                              (RDF, '<channel xmlns="urn:other"/>')]:
            with self.subTest(root=root, channel=channel), self.assertRaises(ValueError):
                parse(f'<r:RDF xmlns:r="{root}" xmlns="{RSS}">{channel}</r:RDF>')
