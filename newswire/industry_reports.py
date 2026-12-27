"""Read hardware industry reports from two fixed public feeds. Offline replay by default."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from . import fetch, files, ledger, parse
from .ledger import compact, stamp
from .model import CONTROL, normalize, parse_time

SOURCES = {
    "fusion": "https://info.fusionww.com/blog/tag/fusion-the-greensheet/rss.xml",
    "skhynix": "https://news.skhynix.com/feed/",
}
HOSTS = frozenset({"info.fusionww.com", "news.skhynix.com"})
MONTH = ("january february march april may june july august september october november december").split()
GS = re.compile(r"https://info\.fusionww\.com/blog/the-greensheet-(" + "|".join(MONTH) + r")-(20\d\d)")
SK = re.compile(r"https://news\.skhynix\.com/(?:en/)?[a-z0-9-]{2,144}/")
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
MARKETS = {
    "memory": r"memory|[rlu]?dimms?|(?:lp)?ddr\w*|dram\w*|hbm\w*",
    "storage": r"storage|hdds?|ssds?|nand|emmc|ufs|nvme",
    "compute": r"cpus?|gpus?|accelerators?|processors?|xeon|epyc|rtx|geforce|radeon",
    "network": r"network\w*|ethernet|switches|optical|transceivers?",
    "components": r"passives?|discretes?|integrated circuits|mlcc\w*|resistors?|capacitors?|mcu\w*",
}
LIMIT = 4_000_000
VERSION = 1


def check(condition, message):
    if not condition:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc)


def clean(s):
    return " ".join(CONTROL.sub(" ", s).split())


def decode_index(src, body):
    # Parse UTF-8 only. No external definitions, links or embedded XML directives.
    check(len(body) <= LIMIT, "oversized RSS")
    items = parse._xml("rss", body.decode("utf-8-sig"))
    check(1 <= len(items) <= 250, "no usable RSS index")
    found, omitted, seen = [], Counter(), set()
    for item in items:
        link = item.findtext("link", "").strip()
        title = clean(item.findtext("title", ""))
        if src == "skhynix" and {e.text for e in item.findall("category")} & {"Media", "Shorts"}:
            omitted["media"] += 1
            continue
        if len(item.findall("title")) != 1 or len(item.findall("link")) != 1:
            omitted["ambiguous_fields"] += 1
            continue
        if not (GS if src == "fusion" else SK).fullmatch(link):
            omitted["outside_report_paths"] += 1
            continue
        check(link not in seen, "ambiguous duplicate URL")
        seen.add(link)
        time_text = item.findtext("pubDate", "").strip()
        clock, basis = parse._published(time_text, True)
        if basis != "explicit" or len(item.findall("pubDate")) != 1:
            omitted["unverified_clock"] += 1
            continue
        published = stamp(parse_time(clock))
        if not 5 <= len(title) <= 300:
            omitted["invalid_title"] += 1
            continue
        found.append({"url": link, "title": title, "published": published, "rss_clock": time_text,
                      "content": item.findtext(CONTENT, "") if src == "skhynix" else ""})
    return sorted(found, key=lambda row: row["published"], reverse=True), dict(omitted)


def capture(folder, sources, count, get=None, wait=None, *, db=None):
    check(1 <= count <= 10 and sources and len(set(sources)) == len(sources)
          and set(sources) <= SOURCES.keys(), "invalid capture selection")
    if get is None:
        get = fetch.fetch
    if wait is None:
        wait = time.sleep
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    pages, errors = [], []
    for src in sources:
        index = SOURCES[src]
        policy = RobotFileParser()
        delay = 1
        previous = None

        def grab(url, role):
            nonlocal previous
            if previous is not None and (left := delay - (time.monotonic() - previous)) > 0:
                wait(left)
            status, reason, retry = None, None, None
            try:
                raw, hdr = get(url, trusted_hosts=HOSTS, max_bytes=LIMIT, timeout=18)
                status = hdr["status"]
                if status != 200:
                    raise fetch.FetchError("unexpected response", status)
            except fetch.FetchError as exc:
                status, reason, retry = exc.status, str(exc), exc.retry_after
                raw = b""
            previous = time.monotonic()
            entry = {"src": src, "role": role, "url": url, "received": stamp(now()), "status": status,
                     "reason": reason, "retry_after": retry, "digest": sha256(raw).hexdigest()}
            with (folder / f"{len(pages):03}.bin").open("xb") as stream:
                stream.write(raw)
            pages.append(entry)
            if reason and not (role == "robots" and status == 404):
                raise ValueError(reason)
            return raw

        try:
            robots = grab("https://" + urlsplit(index).netloc + "/robots.txt", "robots")
            policy.parse(robots.decode("utf-8-sig").splitlines())
            delay = max(1, policy.crawl_delay("newswire-kit") or 0)
            check(delay <= 30, "crawl delay exceeds fetch budget")
            check(policy.can_fetch("newswire-kit", index), "robots disallows index")
            entries, _ = decode_index(src, grab(index, "index"))
            if src == "fusion":
                for row in entries[:count]:
                    check(policy.can_fetch("newswire-kit", row["url"]), "robots disallows report")
                    grab(row["url"], "report")
        except ValueError as exc:
            errors.append({"src": src, "reason": str(exc)[:180]})
    receipt = folder / "receipt.json"
    files.save(receipt, {"version": VERSION, "count": count, "sources": list(sources),
                         "pages": pages, "errors": errors})
    files.save(folder / "seal.json", {"sha256": sha256(receipt.read_bytes()).hexdigest(),
                                      "available_at": stamp(now())})
    doc = replay(folder, now())
    if db:
        with ledger.connect(db, create=True) as connection:
            result = [_record(connection, doc, src) for src in sources]
        files.save(folder / "landed.json", result)
    return doc


def verified(folder):
    seal = files.read(folder / "seal.json")
    raw = (folder / "receipt.json").read_bytes()
    check(sha256(raw).hexdigest() == seal["sha256"], "receipt changed")
    doc = files.decode(raw.decode("utf-8"))
    check(doc["version"] == VERSION and 1 <= doc["count"] <= 10, "unknown receipt")
    upper = parse_time(seal["available_at"])
    check(upper <= now(), "receipt is from the future")
    check(doc["sources"] and set(doc["sources"]) <= SOURCES.keys()
          and len(set(doc["sources"])) == len(doc["sources"]), "unknown source set")
    pages, last = {}, None
    for i, entry in enumerate(doc["pages"]):
        src, role, url = (entry[k] for k in ("src", "role", "url"))
        check(src in doc["sources"], "unrequested source")
        index = SOURCES[src]
        expected = {"index": index, "robots": "https://" + urlsplit(index).netloc + "/robots.txt"}
        check((role in expected and expected[role] == url) or
              (role == "report" and src == "fusion" and GS.fullmatch(url)), "unexpected source")
        check(url not in pages, "repeated observation")
        received = parse_time(entry["received"])
        check((not last or last <= received) and received <= upper, "invalid receipt clocks")
        last = received
        path = folder / f"{i:03}.bin"
        check(not path.is_symlink() and path.stat().st_size <= LIMIT, "unexpected response file")
        body = path.read_bytes()
        check(sha256(body).hexdigest() == entry["digest"], "response changed")
        pages[url] = (entry, body)
    return seal, doc, pages
class Sections(HTMLParser):
    """Keep explicit product sections or newsroom paragraphs. Never flatten pricing tables."""

    def __init__(self, fusion):
        super().__init__(convert_charrefs=True)
        self.fusion = fusion
        self.heading = "Highlights"
        self.subtitle = ""
        self.in_div = []
        self.titles, self.times, self.blocks = [], [], []
        self.block = None
        self.skip = 0
        self.done = False

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "table", "iframe", "noscript", "svg"):
            self.skip += 1
        if self.skip or self.done:
            return
        a = dict(attrs)
        if self.fusion and tag == "time" and "blog-post__timestamp" in (a.get("class") or "").split():
            self.times.append(a.get("datetime"))
        if tag == "div":
            kinds = (a.get("class") or "").split()
            role = next((k for k in kinds if k in ("section-category", "section-content",
                                                   "section-subtitle", "section-browse")), None)
            self.in_div.append(role or (self.in_div[-1] if self.in_div else ""))
        role = self.in_div[-1] if self.in_div else ""
        if tag == "br":
            self.handle_data(" ")
        if self.block:
            return
        if self.fusion:
            if tag == "h1":
                purpose = "title"
            elif tag == "div" and role in ("section-category", "section-subtitle"):
                purpose = role
            elif role == "section-content" and tag in ("p", "li"):
                purpose = "body"
            else:
                return
        elif tag in ("p", "li", "h2", "h3", "h4"):
            purpose = "section-category" if tag.startswith("h") else "body"
        else:
            return
        self.block = tag, purpose, [], self.getpos()[0]

    def handle_data(self, data):
        if self.block and not self.skip:
            self.block[2].append(data)

    def handle_endtag(self, tag):
        if tag in ("style", "script", "table", "iframe", "noscript", "svg"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or self.done:
            return
        if tag == "div" and self.in_div:
            self.in_div.pop()
        if not self.block or tag != self.block[0]:
            return
        _, kind, parts, line = self.block
        self.block = None
        value = clean("".join(parts))
        if not value:
            return
        if kind == "title":
            self.titles.append(value)
        elif kind == "section-category":
            self.heading, self.subtitle = value, ""
        elif kind == "section-subtitle":
            self.subtitle = value
        elif not self.fusion and re.match(r"^(?:media contact|about sk hynix)\b", value, re.I):
            self.done = True
        elif len(value) >= 24 and "@" not in value:
            self.blocks.append((self.heading, self.subtitle, value, line))


def sections(src, report, html):
    p = Sections(src == "fusion")
    try:
        p.feed(html)
        p.close()
    except AssertionError as exc:
        raise ValueError("invalid markup") from exc
    if p.fusion:
        check(p.titles == [report["title"]], "title mismatch")
        # The RSS GMT time is authoritative. The HTML timestamp has no UTC offset.
        expected = parse_time(report["published"]).strftime("%Y-%m-%d %H:%M:%S")
        check(p.times == [expected], "RSS and page clocks disagree")
    check(0 < len(p.blocks) <= 512, "no usable product paragraphs")
    rows = []
    for index, (section, subtitle, text, line) in enumerate(p.blocks, 1):
        markets = [name for name, pattern in MARKETS.items()
                   if re.search(r"\b(?:" + pattern + r")\b", section + " " + text, re.I)]
        value = json.dumps([report["url"], report["published"], section, subtitle, text, index],
                           ensure_ascii=False)
        rows.append({"id": sha256(value.encode()).hexdigest()[:12], "section": section,
                     "subheading": subtitle, "markets": markets or ["other"],
                     "text": text, "paragraph": index, "line": line})
    return rows


def replay(folder, until, history=False):
    check(until.tzinfo is not None, "offset required")
    seal, doc, pages = verified(folder)
    start = until - timedelta(days=1)
    available = parse_time(seal["available_at"])
    check(history or available < until, "batch not sealed before cutoff; history only")
    reports, errors, omissions = [], doc["errors"].copy(), {}
    status = [{"src": v["src"], "role": v["role"], "status": v["status"], "retry_after": v["retry_after"]}
              for v, _ in pages.values() if v["status"] != 200]
    for src in doc["sources"]:
        url = SOURCES[src]
        if url not in pages or pages[url][0]["status"] != 200:
            continue
        entry, raw = pages[url]
        try:
            entries, omissions[src] = decode_index(src, raw)
        except ValueError as exc:
            if not any(r["src"] == src for r in errors):
                errors.append({"src": src, "reason": str(exc)[:180]})
            continue
        for item in entries[:doc["count"]]:
            published = parse_time(item["published"])
            if published >= until or published > parse_time(entry["received"]):
                omitted = omissions[src]
                omitted["future_or_at_cutoff"] = omitted.get("future_or_at_cutoff", 0) + 1
                continue
            try:
                body = item.pop("content")
                page = entry
                if src == "fusion":
                    check(item["url"] in pages, "not fetched")
                    page, html = pages[item["url"]]
                    check(page["status"] == 200, "report unavailable")
                    body = html.decode("utf-8-sig")
                cards = sections(src, item, body)
                lane = "in_window" if published >= start else "tracking"
                reports.append({**item, "src": src, "index": url, "lane": lane,
                                "late": available >= until, "received": page["received"],
                                "available_at": seal["available_at"], "index_hash": entry["digest"],
                                "raw_hash": page["digest"], "cards": cards})
            except ValueError as exc:
                errors.append({"src": src, "url": item["url"], "reason": str(exc)[:180]})
    return {"view": "history" if history else "live", "cutoff": stamp(until), "seal": seal,
            "omissions": omissions, "errors": errors, "responses_not_200": status,
            "open_window": until > now(), "reports": reports}


def index_rows(doc, markets, terms):
    for report in doc["reports"]:
        for card in report["cards"]:
            if markets and set(markets).isdisjoint(card["markets"]):
                continue
            haystack = card["section"] + " " + card["text"]
            if terms and not any(word.casefold() in haystack.casefold() for word in terms):
                continue
            yield report, card


def focus(report, card):
    meta = {k: v for k, v in report.items() if k != "cards"}
    neighbors = []
    for i in (card["paragraph"] - 2, card["paragraph"]):
        if 0 <= i < len(report["cards"]):
            adj = report["cards"][i]
            if adj["section"] == card["section"]:
                neighbors.append({"id": adj["id"], "paragraph": adj["paragraph"], "text": adj["text"]})
    return {**meta, **card, "neighbors": neighbors}
def brief(doc, markets=(), terms=(), limit=20, offset=0):
    rows = list(index_rows(doc, markets, terms))
    groups = {r["url"]: [] for r in doc["reports"]}
    for report, card in rows:
        groups[report["url"]].append(card)
    # Give each report one look per pass, newest first. No full-text dumps.
    ranked = sorted(doc["reports"], key=lambda r: r["published"], reverse=True)
    result = {k: v for k, v in doc.items() if k != "reports"}
    result["reports"] = [
        {k: v for k, v in r.items() if k in ("title", "src", "url", "published", "lane", "late")} |
        {"cards": len(r["cards"]), "matched": len(groups[r["url"]])} for r in ranked]
    index, skipped = [], 0
    for n in range(max(map(len, groups.values()), default=0)):
        for num, report in enumerate(ranked):
            group = groups[report["url"]]
            if n < len(group) and len(index) < limit:
                if skipped < offset:
                    skipped += 1
                    continue
                card = group[n]
                snippet = card["text"]
                index.append({"report": num, "id": card["id"], "section": card["section"][:80],
                              "preview": snippet[:92] + ("…" if len(snippet) > 92 else "")})
    result.update(matched=len(rows), offset=offset, remaining=len(rows) - skipped - len(index), index=index)
    return result


def select(doc, ids):
    selected = {card["id"]: (report, card) for report, card in index_rows(doc, [], [])}
    check(1 <= len(ids) <= 12 and len(ids) == len(set(ids)), "select 1-12 unique IDs")
    check(all(k in selected for k in ids), "unknown ID for this version or cutoff")
    return [focus(*selected[k]) for k in ids]


def observations(doc, cards):
    for c in cards:
        yield normalize(dict(
            desk="hardware", source="reports-" + c["src"], family=c["src"], topic=c["markets"][0],
            origin="report" if c["src"] == "fusion" else "primary",
            url=c["url"], title=c["title"], text=c["text"], basis="explicit",
            observed=c["available_at"], published=c["published"],
            mode="backfill" if doc["view"] == "history" else "captured"))


def _record(db, doc, src):
    """One link per publication. Store a compact lookup, not cross-topic claims."""
    reports = [r for r in doc["reports"] if r["src"] == src]
    problems = [e for e in doc["errors"] if e["src"] == src]
    observed = doc["seal"]["available_at"]
    source = "reports-" + src
    rows = []
    for r in reports:
        cards = r["cards"]
        if src == "fusion":
            headings = dict.fromkeys(c["section"] + " · " + c["subheading"] for c in cards)
            preview = " | ".join(headings)
        else:
            preview = " ".join(c["text"] for c in cards[:2])
        version = sha256(compact([c["id"] for c in cards]).encode()).hexdigest()[:16]
        rows.append(normalize(dict(
            desk="hardware", source=source, family=src,
            topic="industry" if src == "fusion" else "memory",
            origin="report" if src == "fusion" else "primary",
            url=r["url"], title=r["title"], basis="explicit", mode="captured",
            observed=observed, published=r["published"],
            text=f"Index only · {len(cards)} passages · {cards[0]['id']} · v{version} · " + preview[:1800])))
    status = "partial" if problems and rows else "failed" if problems else "ok" if rows else "empty"
    report = {"status": status, "future": doc["omissions"].get(src, {}).get("future_or_at_cutoff", 0),
              "snapshot": doc["seal"]["sha256"]}
    if problems:
        report["reason"] = problems[0]["reason"]
    return ledger.append(db, rows, channel="fetch", source=source, observed=observed, report=report)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    new = commands.add_parser("capture", help="fetch the public indexes and selected reports once")
    new.add_argument("folder", type=Path)
    new.add_argument("--db", type=Path, help="append one discovery record per report at capture only")
    new.add_argument("--source", action="append", choices=SOURCES)
    new.add_argument("--count", type=int, choices=range(1, 11), default=3, help="per source")
    read = commands.add_parser("replay", help="verify the receipt and produce a local evidence index")
    read.add_argument("folder", type=Path)
    read.add_argument("--until", type=parse_time, help="exclusive ISO timestamp with offset")
    read.add_argument("--history", action="store_true", help="allow late evidence, mark exports as backfill")
    read.add_argument("--market", choices=(*MARKETS, "other"), action="append", default=[])
    read.add_argument("--find", action="append", default=[], help="substring, OR when repeated")
    read.add_argument("--offset", type=int, default=0, help="skip previously reviewed previews")
    read.add_argument("--limit", type=int, default=20, help="preview 0-100 entries, default 20")
    read.add_argument("--open", nargs="+", metavar="ID", dest="ids", help="expand 1-12 paragraph IDs")
    read.add_argument("--ndjson", action="store_true", help="export only selected IDs for newswire import")
    args = parser.parse_args(argv)
    try:
        if args.action == "capture":
            doc = capture(args.folder, args.source or list(SOURCES), args.count, db=args.db)
            result = brief(doc, limit=0)
            if args.db:
                result["receipts"] = files.read(args.folder / "landed.json")
            print(compact(result))
            return
        elif args.ids:
            check(not args.market and not args.find, "use IDs alone for expansion")
        else:
            check(not args.ndjson, "NDJSON requires --open")
            check(len(args.find) <= 12 and all(s.strip() and len(s) <= 120 for s in args.find),
                  "use up to 12 non-empty search terms")
            check(0 <= args.limit <= 100 and args.offset >= 0, "limit outside 0-100 or negative offset")
        doc = replay(args.folder, args.until or now(), args.history)
        if args.ids:
            cards = select(doc, args.ids)
            if args.ndjson:
                for row in list(observations(doc, cards)):
                    print(compact(row))
                return
            result = {"view": doc["view"], "cutoff": doc["cutoff"], "open_window": doc["open_window"],
                      "evidence": cards}
        else:
            result = brief(doc, args.market, args.find, args.limit, args.offset)
        print(compact(result))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
