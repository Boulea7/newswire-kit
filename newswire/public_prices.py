"""One public RM search pass with explicit pagination and pinned, offline replay."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
from html.parser import HTMLParser
import http.client
import json
from pathlib import Path
import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import article, display_cards as dc, fetch, part_queue, price_screen, quote_http
from .display_cards import BASE, instant, need, unique

RULES = BASE + "/robots.txt"
GPU = ("RTX 5090", "RTX 5090D", "RTX 5090D V2", "RTX 5080", "RTX 5070 Ti", "RTX 5070",
       "RTX 5060 Ti", "RTX 5060", "RTX 5050", "RX 9070 XT", "RX 9070", "RX 9070 GRE",
       "RX 9060 XT", "Arc B580", "Arc B570")
CPU = ("270K Plus", "265K", "265KF", "250K Plus", "250KF Plus", "245K", "245KF", "14900K",
       "14900KF", "14700K", "14700KF", "14600K", "14600KF", "9950X", "9700X", "9600X", "9500F",
       "9950X3D", "9850X3D", "9800X3D", "7800X3D", "7500F")
SSD = ("990 PRO", "SN850X", "SN7100", "GM7", "9100 PRO", "980 PRO")
RAM = ((4, 16), (4, 32), (5, 32), (5, 48), (5, 64), (5, 96))
PILOT = ("RTX 5070", "RTX 5060 Ti", "14600KF", (5, 32), (5, 48), "990 PRO")
SETS = dict(pilot=PILOT, gpu=GPU, cpu=CPU, ram=RAM, ssd=SSD, all=GPU+CPU+RAM+SSD)
PLATFORMS = ("all", "jd", "tb", "pdd")


def plan(group, platform):
    need(group in SETS and platform in PLATFORMS, "unknown search group or platform")
    queries = []
    for name in SETS[group]:
        if isinstance(name, tuple):
            gen, total = name
            fields = dict(category="memory", p_ddr=gen, p_capacity=total, p_count=2)
        else:
            kind = "gpu" if name in GPU else "cpu" if name in CPU else "ssd"
            fields = dict(category=kind, kw=name)
        if platform != "all":
            fields["platform"] = platform
        queries.append(urlencode(dict(**fields, sort="updated")))
    return queries


class Filters:
    """Match the search form shown by the publisher, including the default platform."""
    def __init__(self):
        self.active = False
        self.count = 0
        self.values = {}
        self.select = None
        self.options = []

    def start(self, tag, attrs):
        if tag == "form":
            need(not self.active, "nested search form")
            a = unique(attrs)
            self.active = (a.get("action") == "/deals" and a.get("method") == "get"
                           and "search-tools" in (a.get("class") or "").split())
            self.count += int(self.active)
        elif self.active and tag in ("input", "select", "option"):
            a = unique(attrs)
            if tag == "option":
                if self.select:
                    self.options.append((a.get("value"), "selected" in a))
                return
            name = a.get("name")
            need(self.select is None and name and name not in self.values, "duplicate or unknown control")
            if tag == "select":
                self.select, self.options = name, []
            elif a.get("type") != "checkbox" or "checked" in a:
                self.values[name] = a.get("value")

    def end(self, tag):
        if self.active and tag == "select":
            need(self.select and self.options, "invalid selector")
            selected = [val for val, marked in self.options if marked]
            need(len(selected) <= 1, "multiple selected values")
            self.values[self.select] = selected[0] if selected else self.options[0][0]
            self.select = None
        if self.active and tag == "form":
            need(not self.select, "incomplete selector")
            self.active = False

    def validate(self, q):
        need(not self.active and self.count == 1, "missing or repeated search form")
        expected = {"kw": "", "platform": "", **q}
        expected.pop("page", None)
        need(all(self.values.get(k) == v for k, v in expected.items()), "filter mismatch")
        need(not any(self.values.get(k) for k in ("min", "max", "fresh")), "unexpected price filter")
        return {k: v for k, v in self.values.items() if v and k not in expected}


class Pager(HTMLParser):
    """Accept only the site's main next button. Never fetch the returned href itself."""
    def __init__(self):
        super().__init__()
        self.active = False
        self.skip = None
        self.links = []
        self.label = None
        self.sections = 0
        self.positions = []
        self.filters = Filters()

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        self.filters.start(tag, attrs)
        if tag in ("style", "script", "noscript", "template"):
            self.skip = tag
        elif tag == "nav":
            need(not self.active, "nested pagination")
            a = unique(attrs)
            self.active = ("pager" in (a.get("class") or "").split()
                           and a.get("aria-label") == "搜索结果翻页")
            self.sections += int(self.active)
        elif self.active and tag == "a":
            a = unique(attrs)
            need(self.label is None and "hidden" not in a and a.get("aria-hidden") != "true"
                 and not a.get("style") and a.get("href"), "invalid next link")
            self.href = a["href"]
            self.label = []

    def handle_endtag(self, tag):
        if not self.skip:
            self.filters.end(tag)
        if self.skip:
            if self.skip == tag:
                self.skip = None
        elif self.active and tag == "nav":
            need(self.label is None, "incomplete link")
            self.active = False
        elif self.active and tag == "a":
            need(self.label is not None, "broken link")
            if "".join(self.label).strip() in ("下一页", "下一页 →"):
                self.links.append(self.href)
            self.label = None

    def handle_data(self, data):
        if self.label is not None and not self.skip:
            self.label.append(data)
        elif self.active and not self.skip and data.strip():
            self.positions.append(data.strip())


def successor(body, query, page=None):
    pager = Pager()
    pager.feed(body.decode("utf8"))
    pager.close()
    need(pager.sections <= 1 and not pager.active and not pager.skip and len(pager.links) <= 1,
         "uncertain result pagination")
    q = unique(parse_qsl(query, strict_parsing=True, max_num_fields=10))
    current = int(q.get("page", "1"))
    if page is not None:
        extra = pager.filters.validate(q)
        if extra:
            page["automatic_filters"] = extra
        need("platform" not in q or all(card["platform"] == q["platform"] for card in page["cards"]),
             "platform mismatch")
    if pager.sections:
        need(len(pager.positions) == 1, "missing page marker")
        m = re.fullmatch(r"([1-9]\d*)\s*/\s*([1-9]\d*)", pager.positions[0])
        need(m and int(m[1]) == current <= int(m[2]) and bool(pager.links) == (current < int(m[2])),
             "wrong result page")
    else:
        need(current == 1, "unconfirmed later page")
    if not pager.links:
        return None
    q["page"] = str(int(q.get("page", "1")) + 1)
    target = urlsplit(pager.links[0])
    need(target.path == "/deals" and not (target.scheme or target.netloc or target.fragment)
         and pager.links[0].startswith("/deals?")
         and unique(parse_qsl(target.query, strict_parsing=True, max_num_fields=10)) == q,
         "unexpected next result page")
    return urlencode(q)


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def save(path, raw):
    with path.open("xb") as out:
        out.write(raw)
    return hashlib.sha256(raw).hexdigest()


def read_page(blob, entry, cutoff):
    text = blob.decode("utf8")
    titles = re.findall(r"(?is)<title\b[^>]*>(.*?)</title\s*>", text)
    need(len(titles) == 1 and not article._GATE.search(titles[0])
         and not re.search(r"""(?i)<meta\b[^>]*http-equiv\s*=\s*["']?refresh""", text),
         "challenge or unknown page")
    page = dc.extract(blob, entry["url"], entry["received_utc"], entry["available"], cutoff)
    nxt = successor(blob, entry["query"], page)
    need(not nxt or page["page_cards"], "empty page with next link")
    return page, nxt


def check_limits(depth, cutoff):
    need(type(depth) is int and 1 <= depth <= 3, "depth must be 1..3")
    return instant(cutoff)


def visit(group, platform, depth, cutoff, callback):
    """Visit every first page before page two. Replay follows exactly the same route."""
    deadline = check_limits(depth, cutoff)
    targets = plan(group, platform)
    policy = None
    wait = 0
    pages, ledger = [], {q: [] for q in targets}
    pending = [(q, q) for q in targets]
    last = None

    def get(query):
        nonlocal last
        url = RULES if query is None else BASE + "/deals?" + query
        if policy:
            need(policy.can_fetch(quote_http.BOT, url), "robots disallow")
        proof, blob = callback(query, url, wait)
        begin, received, done = map(instant, (proof["start_utc"], proof["received_utc"], proof["available"]))
        need(begin <= received <= done < deadline and (deadline - begin).total_seconds() <= 86400
             and (last is None or (begin - last).total_seconds() >= wait), "invalid timing or cadence")
        last = done
        return proof, blob

    _, rules = get(None)
    policy, delay = quote_http.rules(rules)
    wait = max(delay, 5)
    for level in range(depth):
        following = []
        for first, q in pending:
            entry, blob = get(q)
            page, nxt = read_page(blob, entry, cutoff)
            ledger[first].append((len(pages), bool(nxt)))
            pages.append(page)
            if nxt:
                following.append((first, nxt))
        pending = following
    return pages, ledger

def capture(folder, group, platform, depth, cutoff):
    stop = check_limits(depth, cutoff)
    plan(group, platform)
    start = now()
    need(0 < (stop - instant(start)).total_seconds() <= 86400, "cutoff outside current collection window")
    folder.mkdir(mode=0o700, parents=True)
    manifest = dict(group=group, platform=platform, depth=depth, cutoff=cutoff, created=start,
                    queries=[], entries=[], state="partial", format=1)
    last = None

    def acquire(q, url, wait):
        nonlocal last
        if last is not None:
            time.sleep(max(0, last + wait - time.monotonic()))
        begin = now()
        need(instant(begin) < stop, "past cutoff")
        manifest["attempt"] = {"query": q, "start_utc": begin}
        blob, mime, server = quote_http._get_checked(
            RULES if q is None else BASE + "/deals", result_query=q)
        received = now()
        need(mime == ("text/html" if q else "text/plain") and blob, "unexpected content type")
        i = len(manifest["entries"])
        entry = dict(query=q, url=url, start_utc=begin, received_utc=received, available=received,
                     status=200, http_date=server, sha256=hashlib.sha256(blob).hexdigest(), file=f"{i:02d}.gz")
        # Never save a challenge or unrecognized page.
        if q:
            entry["cards"] = read_page(blob, entry, cutoff)[0]["page_cards"]
        else:
            quote_http.rules(blob)
        save(folder / entry["file"], gzip.compress(blob, compresslevel=3, mtime=0))
        entry["available"] = now()
        last = time.monotonic()
        manifest["entries"].append(entry)
        manifest["queries"].append(q)
        del manifest["attempt"]
        return entry, blob

    try:
        visit(group, platform, depth, cutoff, acquire)
        manifest["state"] = "complete"
    except fetch.FetchError as exc:
        manifest["error"] = dict(http=exc.status, retry_after=exc.retry_after, reason="request stopped")
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        manifest["error"] = dict(reason=type(exc).__name__)
    except ValueError as exc:
        manifest["error"] = dict(reason=str(exc)[:120])
    finally:
        manifest["finished"] = now()
        if instant(manifest["finished"]) >= stop:
            manifest["state"] = "partial"
            manifest["error"] = dict(reason="past cutoff")
        pin = save(folder / "manifest.json", encode(manifest))
    return dict(sha256=pin, state=manifest["state"], pages=max(0, len(manifest["entries"])-1),
                error=manifest.get("error"), verified_checkout=0)


def replay(folder, pin):
    pages, ledger, _ = replay_window(folder, pin)
    return pages, ledger


def replay_window(folder, pin):
    """Return the verified collection interval and search scope alongside replayed pages."""
    path = folder / "manifest.json"
    need(not path.is_symlink() and path.stat().st_size < 500_000, "unsafe manifest")
    raw = path.read_bytes()
    need(hashlib.sha256(raw).hexdigest() == pin, "unexpected manifest")
    meta = json.loads(raw, object_pairs_hook=unique)
    entries = meta["entries"]
    need(meta["state"] == "complete" and meta["format"] == 1 and not meta.get("error") and entries
         and meta["queries"] == [r["query"] for r in entries], "incomplete manifest")
    count = 0

    def stored(q, url, wait):
        nonlocal count
        need(count < len(entries), "missing page")
        row, file = entries[count], f"{count:02d}.gz"
        f = folder / file
        need(row["url"] == url and row["query"] == q and row["file"] == file and row["status"] == 200
             and not f.is_symlink() and f.is_file() and f.stat().st_size <= dc.MAX, "unexpected page")
        blob = dc.read_path(f)
        need(0 < len(blob) <= dc.MAX and row["sha256"] == hashlib.sha256(blob).hexdigest(), "changed page")
        count += 1
        return row, blob

    pages, ledger = visit(meta["group"], meta["platform"], meta["depth"], meta["cutoff"], stored)
    need(count == len(entries) and all(e["cards"] == p["page_cards"]
         for e, p in zip(entries[1:], pages, strict=True)), "unexpected extra pages or changed card count")
    need(instant(meta["created"]) <= instant(entries[0]["start_utc"])
         and instant(entries[-1]["available"]) <= instant(meta["finished"]) < instant(meta["cutoff"]),
         "manifest chronology")
    window = {k: meta[k] for k in ("created", "finished", "cutoff", "group", "platform", "depth")}
    return pages, ledger, window


def allocate(pages, stats, limit=2):
    """Return the same review queue to both the collector and offline reader."""
    need(type(limit) is int and 1 <= limit <= 20, "limit must be 1..20")
    review, records, screen = price_screen.classify(pages)
    # Keep the pool's platform, capacity and shop rotation. A duplicate description
    # does not get another slot, even when another shop shows a different amount.
    pools, clusters, paused, conditional = {}, {}, [], []
    omitted = Counter()
    amounts = {}
    review["ordinary_notes"] = []
    for row in records:
        r = row["observation"]
        market, family = row["bucket"][:2]
        ref = r["refs"][0]
        if row["pause"] or row["terms"]:
            group = paused if row["pause"] else conditional
            group.append(dict(ref=ref, group=row["bucket"], signals=sorted(row["signals"])))
            continue
        if row["signals"]:
            review["ordinary_notes"].append(dict(ref=ref, warnings=sorted(row["signals"])))
        key = (row["bucket"], row["description"])
        amounts.setdefault(key, set()).add(r["display_fen"])
        if key in clusters:
            clusters[key].append(ref)
            continue
        clusters[key] = [ref]
        picks = pools.setdefault(family, [])
        if len(picks) == limit:
            omitted[family] += 1
            continue
        picks.append(dict(platform=market, hint=r["capacity_hint"], display_fen=r["display_fen"],
                          observed=r["observed"], ref=ref, signals=sorted(row["signals"])))
    copies = [refs for refs in clusters.values() if len(refs) > 1]
    selected = sum(map(len, pools.values()))
    repeated = sum(len(refs) - 1 for refs in copies)
    need(len(paused) + len(conditional) + selected + repeated + sum(omitted.values())
         == review["candidates"], "review counts disagree")
    same_date = sum("different_day" not in r["hold"] for r in stats["rows"])
    screen.update(same_date=same_date, page_held_on_date=same_date - review["same_day_display"],
                  filtered=review["same_day_display"] - review["candidates"],
                  selected=selected, repeated=repeated, limited=sum(omitted.values()),
                  conditional=len(conditional), description_groups=len(clusters))
    result = dict(picks=pools, omitted=dict(omitted), screening=screen, paused=paused,
                  conditional=conditional, duplicate_refs=copies,
                  second_look=price_screen.second_look(pages, review["held"]))
    varied = [refs for key, refs in clusters.items() if len(amounts[key]) > 1]
    if varied:
        result["different_display_refs"] = varied
    return review, result


def summarize(pages, ledger, limit=2):
    stats = dc.report(pages)
    review, result = allocate(pages, stats, limit)
    queries = []
    for q, refs in ledger.items():
        chunk = [pages[i] for i, _ in refs]
        counts = [p["reported_hits"] for p in chunk]
        cards = [c for p in chunk for c in p["cards"]]
        distinct = len({c["link_fingerprint"] for c in cards})
        held = sorted({p["hold"] for p in chunk if p.get("hold")})
        out_of_scope = any(not p["url"].startswith(BASE + "/deals?") for p in chunk)
        need(not out_of_scope, "non-catalog page")
        issues = held.copy()
        filters = [p.get("automatic_filters", {}) for p in chunk]
        if any(v != filters[0] for v in filters):
            issues.append("automatic_filters_changed")
        if refs[-1][1]:
            issues.append("page_cap")
        if len(set(counts)) != 1:
            issues.append("hit_count_changed")
        if len(cards) != distinct:
            issues.append("overlap")
        if counts[0] is not None and (distinct != counts[0] or len(cards) != counts[0]):
            issues.append("incomplete_or_changed")
        queries.append(dict(query=q, hits=counts[0], pages=len(refs), seen=len(cards),
                            distinct_links=distinct, pending=chunk[0]["pending_spec"],
                            automatic_filters=filters[0], issues=issues))
    sources = {}
    for platform in (*PLATFORMS[1:], "dy"):
        subset = [r for r in stats["rows"] if r["platform"] == platform]
        sources[platform] = dict(distinct=len(subset), current=sum(not r["hold"] for r in subset),
                                 selected=sum(x["platform"] == platform for v in result["picks"].values() for x in v))
    return dict(kind="public_display_review", cutoff=review["cutoff"], cards=review["cards"],
                distinct=review["distinct"], same_day_display=review["same_day_display"],
                candidates=review["candidates"], verified_checkout=0, platforms=sources,
                holds=stats["exclusions"], filters=review["exclusions_among_same_day"],
                queries=queries, publishable_prices=0, **result)


def short_index(data):
    """Bound first-pass reading to references. Don't turn display amounts into claims."""
    def addr(row):
        return "%d:%d" % tuple(row["ref"])

    def review(rows):
        # Keep every affected family visible, even when ALL its cards were paused.
        grouped = {}
        for item in rows:
            family = item["group"][1]
            grouped.setdefault(family, []).append(addr(item))
        return grouped

    stats = data["screening"]
    out = dict(kind="unverified_display_index", cutoff=data["cutoff"],
                platforms={k:v["current"] for k,v in data["platforms"].items()},
                issues=dict(Counter(k for row in data["queries"] for k in row["issues"])),
                counts={k:stats[k] for k in ("same_day", "candidates", "selected", "pause",
                                              "conditional", "limited", "repeated")},
                picks={family:[addr(x) for x in cards] for family,cards in data["picks"].items()},
                paused=review(data["paused"]), conditional=review(data["conditional"]),
                second_look=[addr(x) for x in data["second_look"]],
                verified_checkout=0, publishable_prices=0)
    if data.get("different_display_refs"):
        # These groups intersect picks. Keep each group even if its head missed the cap.
        out["different_display_refs"] = [["%d:%d" % tuple(ref) for ref in refs]
                                         for refs in data["different_display_refs"]]
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--group", choices=SETS, default="pilot")
    p.add_argument("--platform", choices=PLATFORMS, default="all")
    p.add_argument("--depth", type=int, choices=(1, 2, 3), default=2)
    p.add_argument("--cutoff", help="ISO datetime with offset, required for --live")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live", type=Path, metavar="FRESH_DIRECTORY")
    mode.add_argument("--replay", type=Path, metavar="DIRECTORY")
    p.add_argument("--sha256", help="manifest pin from capture, required for replay")
    size = p.add_mutually_exclusive_group()
    size.add_argument("--index", action="store_true", help="first pass: counts and card references only")
    size.add_argument("--brief", action="store_true", help="omit full query ledger and retain issue counts")
    args = p.parse_args(argv)
    try:
        if args.replay:
            need(args.sha256 and not args.cutoff, "provide --sha256, replay uses the recorded cutoff")
            summary = summarize(*replay(args.replay, args.sha256))
        elif args.live:
            need(args.cutoff and not args.sha256, "provide --cutoff")
            outcome = capture(args.live, args.group, args.platform, args.depth, args.cutoff)
            if outcome["state"] != "complete":
                print(encode(outcome).decode(), end="")
                return 2
            summary = dict(**outcome, summary=summarize(*replay(args.live, outcome["sha256"])))
        else:
            need(not args.sha256, "unexpected pin")
            planned = plan(args.group, args.platform)
            summary = dict(online=False, queries=planned, max_requests=1+len(planned)*args.depth,
                           robots=RULES, supported_platforms=PLATFORMS[1:])
        if args.index:
            need(args.live or args.replay, "--index requires --live or --replay")
            if args.live:
                summary["summary"] = short_index(summary["summary"])
            else:
                summary = short_index(summary)
        if args.brief and (args.live or args.replay):
            report = summary.get("summary", summary)
            queries = report.pop("queries")
            report["query_issues"] = dict(Counter(i for q in queries for i in q["issues"]))
            report["query_count"] = len(queries)
        print(encode(summary).decode(), end="")
        return 0
    except (ValueError, OSError, http.client.HTTPException, KeyError, TypeError, EOFError) as exc:
        p.error(str(exc)[:160])


if __name__ == "__main__":
    raise SystemExit(main())
