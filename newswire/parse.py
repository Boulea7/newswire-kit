"""Offline adapters. Source metadata always comes from the trusted registry."""

import re
import xml.etree.ElementTree as ET
from datetime import date
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser

from .files import decode
from .model import CONTROL, parse_time, public_url

MAX_BYTES = 4 * 1024 * 1024
_ATOM = "{http://www.w3.org/2005/Atom}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_RSS1 = "{http://purl.org/rss/1.0/}"
_DC = "{http://purl.org/dc/elements/1.1/}"
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
_NO_PRIORS = "https://feeds.megaphone.fm/nopriors"
_EPISODE_ID = re.compile(r"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}", re.I | re.ASCII)
_RSS_TIME = re.compile(
    r"(?:[a-z]{3},\s*)?\d{1,2}\s+[a-z]{3}\s+(?P<year>\d{2}|\d{4})\s+"
    r"\d{1,2}:\d{2}(?::\d{2})?\s+(?:GMT|UTC|[+-](?:[01]\d|2[0-3])[0-5]\d)",
    re.ASCII | re.I,
)


def _published(value, rss, source_url=""):
    if isinstance(value, str):
        value = value.strip()
        try:
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                return date.fromisoformat(value).isoformat(), "date"
            # The US developer newsroom spells out Pacific time in its RSS.
            # Avoid silently inferring the same meaning for other publishers.
            if (rss and source_url == "https://developer.apple.com/news/rss/"
                    and value.endswith((" PST", " PDT"))):
                value = value[:-4] + (" -0800" if value.endswith(" PST") else " -0700")
            if rss and (match := _RSS_TIME.fullmatch(value)):
                # RFC 5322 §4.3. email.utils uses a different pivot for 50–68.
                year = match["year"]
                if len(year) == 2:
                    full = (2000 if int(year) < 50 else 1900) + int(year)
                    value = value[:match.start("year")] + str(full) + value[match.end("year"):]
                elif int(year) < 1900:
                    return None, "unknown"
                value = parsedate_to_datetime(value).isoformat()
            if not value.endswith("-00:00"):
                parse_time(value)
                return value, "explicit"
        except (ValueError, OverflowError):
            pass
    return None, "unknown"


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _plain(value, limit):
    if not isinstance(value, str):
        return ""
    parser = _Text()
    try:
        parser.feed(unescape(value[:limit * 3]))
        parser.close()
    except AssertionError as exc:  # HTMLParser can assert on bad marked sections.
        raise ValueError("invalid markup") from exc
    result = " ".join(CONTROL.sub(" ", " ".join(parser.parts)).split())[:limit]
    result.encode("utf-8")  # Reject lone surrogates from JSON escapes.
    return result.replace("<", "＜").replace(">", "＞")


class _Tree(ET.TreeBuilder):
    depth = count = 0

    def doctype(self, name, pubid, system):
        raise ValueError("DTD forbidden")

    def start_ns(self, prefix, uri):
        if len(uri) > 512:
            raise ValueError("oversized namespace")

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        if self.depth > 64 or self.count > 50000:
            raise ValueError("XML exceeds structural limits")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _xml_root(text):
    if "\x00" in text:
        raise ValueError("expected UTF-8 XML")
    try:
        return ET.fromstring(text.lstrip(" \r\n\t"), parser=ET.XMLParser(target=_Tree()))
    except ET.ParseError as exc:
        raise ValueError("invalid XML") from exc


def _xml(kind, text):
    root = _xml_root(text)
    if kind == "rss" and root.tag == "rss" and len(root.findall("channel")) == 1:
        return root.findall("channel/item")
    if kind == "rss" and root.tag == _RDF + "RDF" and len(root.findall(_RSS1 + "channel")) == 1:
        return root.findall(_RSS1 + "item")
    if kind == "atom" and root.tag == _ATOM + "feed":
        return root.findall(_ATOM + "entry")
    raise ValueError("wrong XML feed type")


def _field(item, key):
    element = item.find(key)
    if element is None:
        return ""

    def visible(node):
        if node.tag.rsplit("}", 1)[-1].lower() in ("script", "style"):
            return
        yield node.text or ""
        for child in node:
            yield from visible(child)
            yield child.tail or ""

    return " ".join(visible(element)).strip()


def _events(text, strict):
    recognized = False
    data = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")[:-1]:
        if not line:
            if data:
                try:
                    yield decode("\n".join(data))
                except (ValueError, RecursionError):
                    if strict:
                        raise ValueError("invalid SSE data") from None
                data.clear()
            continue
        field, _, value = line.partition(":")
        if field in ("", "id", "event", "retry", "data"):
            recognized = True
        if field == "data":
            data.append(value.removeprefix(" "))
    if not recognized:
        raise ValueError("expected SSE stream")


def _items(kind, text, strict):
    if kind in ("atom", "rss"):
        return _xml(kind, text)
    if kind == "sse":
        return _events(text, strict)
    try:
        doc = decode(text)
    except RecursionError as exc:
        raise ValueError("JSON too deep") from exc
    if kind == "github" and isinstance(doc, list):
        return doc
    if (kind == "jsonfeed" and isinstance(doc, dict)
            and doc.get("version") in ("https://jsonfeed.org/version/1", "https://jsonfeed.org/version/1.1")
            and isinstance(doc.get("items"), list)):
        return doc["items"]
    raise ValueError("wrong JSON feed type")


def _rss_time(item, ns):
    pub = None if ns else item.findtext("pubDate")
    dc = item.findtext(_DC + "date")
    if not pub or not dc:
        return pub or dc
    # RSS mail dates lack fractional seconds. Accept a finer clock only
    # when the Dublin Core timestamp agrees on the entire UTC second.
    primary, basis = _published(pub, True)
    precise, other = _published(dc, True)
    if basis == other == "explicit":
        first, second = parse_time(primary), parse_time(precise)
        if first.microsecond == 0 and second.replace(microsecond=0) == first:
            return precise
    return pub


def _fields(kind, item, desk):
    if kind == "rss":
        ns = _RSS1 if item.tag == _RSS1 + "item" else ""
        return (
            _field(item, ns + "title"), item.findtext(ns + "link"),
            _field(item, ns + "description") or _field(item, _CONTENT + "encoded"),
            _rss_time(item, ns),
        )
    if kind == "atom":
        link = next((node.get("href") for node in item.findall(_ATOM + "link")
                     if node.get("rel", "alternate") == "alternate"
                     and node.get("type", "text/html") in ("text/html", "application/xhtml+xml")
                     and node.get("href")), None)
        return (
            _field(item, _ATOM + "title"), link,
            _field(item, _ATOM + "summary") or _field(item, _ATOM + "content"),
            item.findtext(_ATOM + "published"),
        )
    if not isinstance(item, dict):
        return None
    if kind == "sse":
        if (item.get("desk") != desk or not isinstance(item.get("summary"), str)
                or not isinstance(item.get("id"), str) or not item["id"].strip()):
            return None
        return item.get("title"), item.get("url"), item["summary"], item.get("published")
    if kind == "github":
        if item.get("draft"):
            return None
        return (
            item.get("name") or item.get("tag_name"), item.get("html_url"),
            item.get("body"), item.get("published_at"),
        )
    return (
        item.get("title"), item.get("url"),
        item.get("summary") or item.get("content_text") or item.get("content_html"),
        item.get("date_published"),
    )


def parse_items(source: dict, body: bytes, *, observed: str, mode: str = "captured",
                strict_stream: bool = False) -> list[dict]:
    """Return unpersisted observations from one finite UTF-8 response."""
    parse_time(observed)
    if mode not in ("captured", "backfill"):
        raise ValueError("invalid capture mode")
    if not isinstance(body, bytes) or len(body) > MAX_BYTES:
        raise ValueError("expected at most 4 MiB of bytes")
    kind = source["kind"]
    records = []
    strict = kind == "sse" and strict_stream
    for item in _items(kind, body.decode("utf-8-sig"), strict):
        fields = _fields(kind, item, source["desk"])
        if not fields:
            if strict and (not isinstance(item, dict) or item.get("desk") not in ("ai", "hardware")
                           or item["desk"] == source["desk"]):
                raise ValueError("invalid SSE event")
            continue
        title, url, text, timestamp = fields
        if kind == "rss" and source.get("url") == _NO_PRIORS:
            # Most episodes have no link. A fragment identifies the item in the
            # saved RSS, without following a media enclosure or claiming a permalink.
            guid = _field(item, "guid")
            if (url or "").strip() in ("", "https://no-priors.com/", "https://no-priors.com"):
                if not _EPISODE_ID.fullmatch(guid):
                    continue
                url = _NO_PRIORS + "#" + guid.lower()
            # In this feed the RFC 5322 §3.3 -0000 gives the UTC instant
            # but no local zone. Keep the ordinary parser conservative.
            if (isinstance(timestamp, str) and timestamp.strip().endswith(" -0000")
                    and _RSS_TIME.fullmatch(timestamp.strip())):
                timestamp = timestamp.strip()[:-5] + "+0000"
        try:
            if not isinstance(url, str):
                raise ValueError("missing URL")
            url.encode("utf-8")
            url = public_url(url.strip())
            title = _plain(title, 300)
            text = _plain(text, 3000)
            if not title:
                raise ValueError("missing title")
        except ValueError:
            if strict:
                raise
            continue
        published, basis = _published(timestamp, kind == "rss", source.get("url", ""))
        records.append({
            "source": source["id"], "desk": source["desk"], "family": source["family"],
            "origin": source["origin"], "topic": source["topic"], "mode": mode,
            "observed": observed, "title": title, "text": text, "url": url,
            "published": published, "basis": basis,
        })
    return records
