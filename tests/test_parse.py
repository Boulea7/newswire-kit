import json
import unittest

from newswire.parse import MAX_BYTES, parse_items


NOW = "2026-01-02T08:00:00+08:00"
SOURCE = dict(id="demo", desk="ai", family="demo", origin="primary", topic="dev")
ITEM = dict(id="one", url="https://example.org/post", title="标题", desk="ai",
            published=NOW, summary="<p>摘要</p>")


def parse(kind, data, **kwargs):
    if isinstance(data, str):
        data = data.encode()
    return parse_items(dict(SOURCE, kind=kind), data, observed=NOW, **kwargs)


def feed(*items):
    return json.dumps(dict(version="https://jsonfeed.org/version/1.1", items=items))


class ParseTests(unittest.TestCase):
    def test_rss(self):
        rows = parse("rss", """<rss><channel>
          <item><title>坏链接</title><link>file:///bad</link></item>
          <item><title> 标题
          新 </title><link>https://example.org/post</link>
          <description><![CDATA[<style>x</style>one<br>two<script>bad</script>]]></description>
          <pubDate>Fri, 02 Jan 2026 00:00:00 GMT</pubDate></item>
          </channel></rss>""", mode="backfill")
        self.assertEqual(rows, [dict(source="demo", desk="ai", family="demo", origin="primary",
                                     topic="dev", observed=NOW, title="标题 新", text="one two",
                                     url=ITEM["url"], basis="explicit", mode="backfill",
                                     published="2026-01-02T00:00:00+00:00")])

    def test_rss_clock(self):
        for suffix, basis in [("+0800", "explicit"), ("", "unknown"), ("-0000", "unknown"),
                              ("+0860", "unknown"), ("CST", "unknown")]:
            [row] = parse("rss", f"""<rss><channel><item><title>x</title>
                <link>https://example.org/post</link>
                <pubDate>02 Jan 2026 08:00:00 {suffix}</pubDate></item></channel></rss>""")
            self.assertEqual(row["basis"], basis)
            if basis == "explicit":
                self.assertEqual(row["published"], NOW)

    def test_atom(self):
        [row] = parse("atom", """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>标题</title><link rel="self" href="https://example.org/internal"/>
          <link href="https://example.org/post"/>
          <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">
          <p>描述</p><script>隐藏</script></div></content>
          <updated>2026-01-01T00:00:00Z</updated></entry></feed>""")
        self.assertEqual((row["url"], row["text"]), (ITEM["url"], "描述"))
        self.assertEqual((row["basis"], row["published"]), ("unknown", None))

    def test_jsonfeed(self):
        data = feed(None, dict(ITEM, title=[]), dict(ITEM, url="http://example.org"),
                    dict(ITEM, title="\udaaa"), dict(ITEM, source="other", date_published=NOW),
                    dict(ITEM, title="x" * 301, summary="y" * 3001, date_published="2026-01-01"),
                    dict(ITEM, date_published="2026-01-01T01:00:00"),
                    dict(ITEM, date_published="2026-02-30"))
        rows = parse("jsonfeed", data)
        self.assertEqual([r["basis"] for r in rows], ["explicit", "date", "unknown", "unknown"])
        self.assertEqual(rows[0]["source"], "demo")
        self.assertEqual(rows[0]["published"], NOW)
        self.assertEqual(rows[0]["text"], "摘要")
        self.assertEqual((len(rows[1]["title"]), len(rows[1]["text"])), (300, 3000))

    def test_bad_markup_and_controls(self):
        data = feed(dict(ITEM, title="<![bogus]>"), dict(ITEM, url=ITEM["url"] + "\udabc"),
                    dict(ITEM, title="a\u202eb", summary="x\x00y"))
        rows = parse("jsonfeed", data)
        self.assertEqual((rows[-1]["title"], rows[-1]["text"]), ("a b", "x y"))
        self.assertTrue(all(row["url"] == ITEM["url"] for row in rows))

    def test_github(self):
        item = dict(tag_name="v1", name=None, html_url=ITEM["url"], body=None, created_at=NOW)
        rows = parse("github", json.dumps([dict(item, draft=True), item,
                                           dict(item, published_at=NOW)]))
        self.assertEqual([(r["title"], r["published"]) for r in rows], [("v1", None), ("v1", NOW)])

    def test_sse(self):
        payload = json.dumps(ITEM, ensure_ascii=False)
        multi = payload.replace(", ", ",\r\ndata: ")
        other = json.dumps(dict(ITEM, desk="hardware"))
        rows = parse("sse", f"\ufeff: pulse\n\ndata: broken\n\ndata: {other}\n\n"
                     f"id: one\r\ndata: {multi}\r\n\r\ndata: {payload}\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["title"], rows[0]["published"]), ("标题", NOW))
        self.assertEqual(parse("sse", ": pulse\n\n"), [])

    def test_rejected_responses(self):
        for kind, data in [
            ("atom", "<rss><channel/></rss>"), ("rss", "<rss/>"), ("rss", "<rss>"),
            ("rss", '<!DOCTYPE rss [<!ENTITY x "boom">]><rss><channel/></rss>'),
            ("rss", "<rss><channel/></rss>".encode("utf-16")),
            ("rss", "<rss><channel>" + "<z>" * 70 + "</z>" * 70 + "</channel></rss>"),
            ("github", "[NaN]"), ("github", feed(ITEM)), ("jsonfeed", "[]"), ("jsonfeed", '{"items":[]}'),
            ("jsonfeed", " " * (MAX_BYTES + 1)), ("sse", feed(ITEM) + "\n\n"),
            ("manual", "[]"), ("github", b"\xff"),
        ]:
            with self.subTest(kind=kind, size=len(data)), self.assertRaises(ValueError):
                parse(kind, data)

class RssCalendarTest(unittest.TestCase):
    def test_two_digit_years_and_unknown_zone(self):
        from newswire.parse import _published
        for y,expected in (("26",2026),("00",2000),("49",2049),("50",1950),("68",1968),("99",1999),("2026",2026)):
            raw=f"08 Dec {y} 16:05:00 -0500"
            self.assertEqual(_published(raw,True),(f"{expected}-12-08T16:05:00-05:00","explicit"))
        for raw in ("08 Dec 26 16:05 -0000","08 Dec 26 16:05", "08 Dec 0050 16:05 GMT"):
            self.assertEqual(_published(raw,True),(None,"unknown"))

    def test_public_feed_with_numeric_publisher_query(self):
        from newswire.fetch import _target,FetchError
        base="https://example.org/updates?company_id="
        self.assertEqual(_target(base+"0012")[2],"/updates?company_id=0012")
        for bad in ("opaque","12345678901","01&token=123","12#12"):
            with self.assertRaises(FetchError):
                _target(base+bad)

