"""Compare third-party post references from local public snapshots. Never contact a site."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from . import files
from .ledger import compact
from .model import parse_time, public_url

STATUS = re.compile(r"https://(?:www\.)?(?:x|twitter)\.com/([a-zA-Z0-9_]{1,15})/status/([1-9][0-9]{0,19})")
MONTHS = "January February March April May June July August September October November December".split()
HTML_PAGES = {"digintoai.com": (r"/en/reset/?", "li"),
              "codex-reset.app": (r"/events/[0-9a-fA-F-]{36}", "article")}
MAX_BYTES = 4 * 1024 * 1024


def stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def expect(yes, note):
    if not yes:
        raise ValueError(note)


def post(value):
    url = public_url(value)
    parts = urlsplit(url)
    found = STATUS.fullmatch(url)
    expect(found and not parts.query and not parts.fragment, "unrecognized post permalink")
    return found[2], found[1].lower()


class Blocks(HTMLParser):
    """Keep references, clock labels and datetimes in the same visible block."""
    ignore = frozenset(("script", "header", "style", "template", "noscript", "svg", "footer", "nav"))

    def __init__(self, tag):
        super().__init__(convert_charrefs=True)
        self.tag = tag
        self.ignored = []
        self.part = None
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.ignore:
            self.ignored.append(tag)
        if self.ignored:
            return
        if tag == self.tag:
            if self.part is not None:
                raise ValueError("nested evidence blocks")
            if tag == "li" and not a.get("data-announcement-id"):
                return
            self.part = dict(text=[], links=[], clocks=[], bad=False,
                             locator=a["data-announcement-id"] if tag == "li" else f"article[{len(self.blocks)+1}]")
        if self.part is None:
            return
        q = self.part
        if ("hidden" in a or a.get("aria-hidden") == "true" or
                re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style") or "", re.I)
                or len(attrs) != len(a)):
            q["bad"] = True
        if tag == "a" and a.get("href"):
            if re.search(r"/status/", a["href"]):
                q["links"].append(a["href"])
        if tag == "time":
            label = " ".join(" ".join(q["text"][-9:]).split()).rstrip(" ·")
            q["clocks"].append((label[-90:], a.get("datetime")))
            q["text"].append("|")

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
            return
        if tag == self.tag and self.part is not None:
            self.blocks.append(self.part)
            self.part = None

    def handle_data(self, data):
        if not self.ignored and self.part is not None and data.strip():
            self.part["text"].append(data.strip())

    def items(self, raw):
        self.feed(raw)
        self.close()
        expect(not self.ignored and self.part is None and self.blocks, "missing or incomplete markup")
        return self.blocks


def target_time(text, around, *, flags=None):
    """Only accept an explicit month/day UTC estimate in a sentence about an expected finish."""
    short = re.sub(r"\b([ap])\.m\.", r"\1m", text)
    match = re.findall(r"\bexpected to finish by ([^.!?]{0,104}?)\b("
                       + "|".join(MONTHS) + r") (\d{1,2}) at (\d\d):(\d\d) UTC\b", short)
    if len(match) != 1:
        return None
    local, month, day, hour, minute = match[0]
    hits = []
    for year in (around.year - 1, around.year, around.year + 1):
        try:
            dt = datetime(year, MONTHS.index(month)+1, int(day), int(hour), int(minute),
                          tzinfo=timezone.utc)
        except ValueError:
            continue
        if abs((dt-around).total_seconds()) <= 86400:
            hits.append(dt)
    if len(hits) != 1:
        return None
    if estimate_conflict(local, hits[0]):
        if flags is not None:
            flags.append("estimate_zone_conflict")
        return None
    return stamp(hits[0])


def estimate_conflict(local, estimate):
    """Compare only explicit US zone abbreviations in the same estimate."""
    offsets = {"PST": -8, "PDT": -7, "EST": -5, "EDT": -4}
    for h, m, period, zone in re.findall(
            r"\b(\d{1,2})(?::(\d{2}))? ([ap]m) (PST|PDT|EST|EDT)\b", local):
        hour = int(h) % 12 + (12 if period == "pm" else 0)
        if not 1 <= int(h) <= 12 or ((hour - offsets[zone]) % 24, int(m or 0)) != (
                estimate.hour, estimate.minute):
            return True
    return False


def evidence(key, name, times, flags, details, url, locator, claims):
    row = key, name, times, flags
    if not details:
        return row
    return (*row, dict(post_url=url, locator=locator, claims=claims))


def block(row, tag, details=False):
    expect(not row["bad"] and len(row["links"]) == 1, "unclear reference")
    text = " ".join(" ".join(row["text"]).split())
    if tag == "li":
        expect(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", row["locator"]), "unclear announcement ID")
    target, author = post(row["links"][0])
    times = {}
    for before, value in row["clocks"]:
        options = (("Original publication", "source_claim"), ("First observed", "tracker_first_seen")) \
            if tag == "article" else (("Event time", "tracker_event"), ("Published", "tracker_published"))
        fields = [name for label, name in options if re.search(r"(?:^|[ |])"+label+r"$", before)]
        expect(len(fields) == 1 and fields[0] not in times, "unmatched or repeated clock")
        times[fields[0]] = stamp(parse_time(value))
    expect(len(times) == 2, "incomplete clocks")
    flags = []
    claims = {}
    if tag == "li":
        if "Time unconfirmed" in text and re.search(r"\b(?:is scheduled|already scheduled)\b", text):
            claims["status"] = "scheduled_time_unknown"
        if "no exact time or list of eligible plans" in text:
            claims["scope"] = "unspecified"
        if "publisher reports" in text and "has reached all Codex accounts" in text:
            claims.update(status="publisher_reports_complete", scope="all")
        if "timestamp here records when we received the report" in text.lower():
            times["tracker_received"] = times.pop("tracker_event")
        if "not specify the actual completion time" in text.lower():
            flags.append("completion_unspecified")
        if "tracker_received" in times:
            estimate = target_time(text, parse_time(times["tracker_received"]), flags=flags)
            if estimate:
                times["expected_utc_nearest_year"] = estimate
    return evidence(target, author, times, flags, details, row["links"][0], row["locator"], claims)


def whenreset(raw, path, details=False):
    if path == "/api/v1/latest.json":
        data = files.decode(raw)
        expect(data["schema"] == "whenreset/v1", "unsupported export")
        event = data["products"]["codex"]["latest_event"]
        key, name = post(event["url"])
        expect(key == event["id"] and name == event["source"].lower(), "inconsistent source")
        claims = {}
        if event.get("type") == "reset":
            claims["status"] = "reset_label"
        if event.get("scope") == "all":
            claims["scope"] = "all"
        clocks = {"tracker_timestamp": stamp(parse_time(event["ts"])),
                  "tracker_generated": stamp(parse_time(data["generated_at"]))}
        yield evidence(key, name, clocks, [], details, event["url"], "/products/codex/latest_event", claims)
        return
    expect(path == "/codex/feed.xml", "unsupported tracker")
    expect("<!DOCTYPE" not in raw.upper() and "<!ENTITY" not in raw.upper(), "unexpected XML declaration")
    root = ET.fromstring(raw)
    ns = "{http://www.w3.org/2005/Atom}"
    expect(root.tag == ns+"feed" and root.findtext(ns+"id") == "https://whenreset.app/codex/feed.xml",
           "unrecognized Atom source")
    for entry in root.findall(ns+"entry"):
        expect(all(len(entry.findall(ns+t)) == 1 for t in ("id","summary","published")), "unclear entry")
        summary = entry.findtext(ns+"summary")
        refs = re.findall(r"(?m)^原[帖贴][：:]\s*(https://[^\s]+)\s*$", summary)
        expect(len(refs) == 1, "expected one labeled reference")
        key, name = post(refs[0])
        expect(re.fullmatch(r"tag:whenreset\.app,\d{4}:codex/"+key, entry.findtext(ns+"id")),
               "mismatched feed and reference")
        claims = {}
        if (entry.findtext(ns+"title") or "").startswith("Codex 额度重置"):
            claims["status"] = "reset_label"
        if "适用对象：全部用户" in summary.splitlines():
            claims["scope"] = "all"
        clocks = {"feed_published": stamp(parse_time(entry.findtext(ns+"published")))}
        yield evidence(key, name, clocks, [], details, refs[0], entry.findtext(ns+"id"), claims)


def parse(raw, url, *, details=False):
    source = urlsplit(public_url(url))
    expect(not source.query and not source.fragment, "no query or hash allowed")
    host = source.netloc
    rejected = Counter()
    if host == "whenreset.app":
        try:
            rows = list(whenreset(raw, source.path, details))
        except (KeyError, TypeError, AttributeError, ET.ParseError, LookupError):
            raise ValueError("invalid tracker snapshot") from None
    else:
        expect(host in HTML_PAGES, "unrecognized tracker")
        path, tag = HTML_PAGES[host]
        expect(re.fullmatch(path, source.path), "unrecognized archive path")
        rows = []
        for b in Blocks(tag).items(raw):
            try:
                rows.append(block(b, tag, details))
            except ValueError:
                rejected["ambiguous_block"] += 1
    expect(0 < len(rows) <= 250, "no usable records or too many")
    return host, rows, dict(rejected)


def read_local(path, bound):
    expect(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= bound,
           "missing or oversized local record")
    with path.open("rb") as f:
        raw = f.read(bound+1)
    expect(0 < len(raw) <= bound, "unexpected record size")
    return raw


def group(key, records):
    authors = sorted(set(r["handle_claim"] for r in records))
    times = sorted({v for r in records for k, v in r["clocks"].items()
                    if k == "source_claim"}, key=parse_time)
    flags = {f for r in records for f in r["flags"]}
    for field in ("scope", "status"):
        values = {r["claims"][field] for r in records if field in r.get("claims", {})}
        if len(values) > 1:
            flags.add(field + "_disagreement")
    if len(authors) > 1:
        flags.add("author_conflict")
    if len(times) > 1:
        flags.add("source_clock_conflict")
    for r in records:
        clocks = r["clocks"]
        if times and "tracker_published" in clocks and parse_time(clocks["tracker_published"]) < parse_time(times[0]):
            flags.add("tracker_predates_source_claim")
        if times:
            for field in ("tracker_received", "tracker_first_seen"):
                if field in clocks and parse_time(clocks[field]) < parse_time(times[0]):
                    flags.add("observation_predates_source_claim")
    return dict(post_id=key, handles=authors, sources=sorted({r["host"] for r in records}),
                cited_posts=1, verified_original=False, completion=None,
                source_claims=times, flags=sorted(flags), records=sorted(records,key=compact))


def report(manifest, cutoff, pin):
    stop = parse_time(cutoff)
    raw = read_local(manifest, 65536)
    expect(sha256(raw).hexdigest() == pin, "manifest digest mismatch")
    listing = files.decode(raw.decode("utf-8-sig"))
    expect(isinstance(listing,list) and 1 <= len(listing) <= 32, "expected 1-32 receipts")
    groups, late, counts, unique = defaultdict(list), defaultdict(list), Counter(), set()
    for entry in listing:
        expect(isinstance(entry,dict) and set(entry) == {"file","sha256","url","observed","recorded"}
               and all(type(v) is str for v in entry.values()), "invalid receipt fields")
        name = entry["file"]
        expect(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", name), "local basename only")
        observed, recorded = parse_time(entry["observed"]), parse_time(entry["recorded"])
        expect(observed <= recorded, "invalid recording sequence")
        body = read_local(manifest.parent/name, MAX_BYTES)
        digest = sha256(body).hexdigest()
        expect(digest == entry["sha256"] and digest not in unique, "bad or repeated body")
        unique.add(digest)
        host, items, skipped = parse(body.decode("utf-8-sig"), entry["url"], details=True)
        counts.update(skipped)
        for key, handle, clocks, flags, detail in items:
            if any(parse_time(value) > observed for k,value in clocks.items()
                   if k not in ("expected_utc_nearest_year", "tracker_event")):
                flags = [*flags, "future_clock"]
            record = dict(host=host, handle_claim=handle, clocks=clocks, flags=flags,
                          observed=stamp(observed), recorded=stamp(recorded), snapshot=digest,
                          source_url=entry["url"], **detail)
            (groups if recorded < stop else late)[key].append(record)
    def results(items):
        return [group(key, values) for key, values in sorted(items.items())]
    return dict(schema=1, manifest=pin, cutoff=stamp(stop), kind="secondary_references_only",
                original_verified_count=0, personal_quota=None, issues=dict(counts),
                by_cutoff=results(groups), late=results(late))


def select(data, *, index=False, show=None):
    if not index and show is None:
        return data
    result = data.copy()
    for section in ("by_cutoff", "late"):
        rows = data[section]
        if index:
            result[section] = [[r["post_id"], len(r["sources"]), len(r["records"]), r["flags"]]
                               for r in rows]
        else:
            result[section] = [r for r in rows if r["post_id"] == show]
    if index:
        result["columns"] = ["post_id", "hosts", "references", "flags"]
    else:
        expect(result["by_cutoff"] or result["late"], "post not found")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--pin", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--index", action="store_true", help="list post IDs, host/reference counts and flags")
    mode.add_argument("--show", metavar="POST_ID", help="inspect one cited post on each side of cutoff")
    args = parser.parse_args(argv)
    try:
        data = report(args.manifest, args.cutoff, args.pin)
        print(compact(select(data, index=args.index, show=args.show)))
    except (ValueError, OSError, OverflowError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
