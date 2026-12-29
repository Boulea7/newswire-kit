"""Capture a hardware RSS issue once. Read titles or short comparisons from its saved paragraphs."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import article, fetch, measure_review, paragraph_finder, parse, wire_page
from .article_cli import _read
from .corrections import correction_line
from .files import decode
from .ledger import compact
from .model import parse_time

_HOST = "rss.mydrivers.com"
_FEEDS = {
    "parts": ("快科技资讯_电脑配件", "https://rss.mydrivers.com/Rss.aspx?cid=2"),
    "pc": ("快科技资讯_品牌整机", "https://rss.mydrivers.com/Rss.aspx?cid=10"),
}
_ARTICLE = re.compile(r"https://news\.mydrivers\.com/1/[0-9]{1,8}/[0-9]{1,12}\.htm")


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _text(node, tag):
    children = node.findall(tag)
    if len(children) != 1 or len(children[0]) or not children[0].text:
        raise ValueError("missing or ambiguous field")
    return children[0].text


def _entry(node):
    url = _text(node, "link").strip()
    if not _ARTICLE.fullmatch(url) or _text(node, "guid").strip() != url:
        raise ValueError("unexpected article")
    title = " ".join(_text(node, "title").split())
    if not 1 <= len(title) <= 300 or not article._safe(title) or article._GATE.search(title):
        raise ValueError("unsafe title")
    wall = _text(node, "pubDate").strip()
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", wall):
        raise ValueError("unexpected publication field")
    datetime.strptime(wall, "%Y-%m-%d %H:%M:%S")
    html = _text(node, "description")
    if len(html) > 200_000:
        raise ValueError("oversized article")
    key = _sha(compact([url, title, wall, html]).encode())[:20]
    return dict(id=key, url=url, title=title, wall=wall, html=html)


def _items(data, channel):
    if type(data) is not bytes or not 1 <= len(data) <= 4_000_000:
        raise ValueError("invalid size")
    root = parse._xml_root(data.decode("utf-8-sig"))
    channels = root.findall("channel")
    if root.tag != "rss" or len(channels) != 1:
        raise ValueError("expected a single RSS channel")
    feed = channels[0]
    if (_text(feed, "title").strip() != _FEEDS[channel][0]
            or _text(feed, "link").strip() != "https://news.mydrivers.com"):
        raise ValueError("wrong feed")
    entries = feed.findall("item")
    if not 1 <= len(entries) <= 300:
        raise ValueError("unexpected item count")
    rows = []
    for item in entries:
        try:
            rows.append(_entry(item))
        except (ValueError, OverflowError):
            continue
    if not rows or len({x["url"] for x in rows}) != len(rows):
        raise ValueError("empty or ambiguous article set")
    return rows, len(entries) - len(rows)


def capture(channel, destination, approve_host=None):
    """Only fetch one of two publisher-advertised XML endpoints. Never follow article links."""
    if channel not in _FEEDS or approve_host not in (None, _HOST):
        raise ValueError("unsupported source")
    folder = Path(destination)
    folder.mkdir(mode=0o700, parents=False, exist_ok=False)
    url = _FEEDS[channel][1]
    allowed = frozenset({_HOST}) if approve_host == _HOST else frozenset()
    info = dict(channel=channel, url=url, started=_stamp(), ok=False)
    try:
        data, meta = fetch.fetch(url, trusted_hosts=allowed)
        info.update(observed=_stamp(), status=meta["status"])
        if meta["status"] != 200:
            raise ValueError("no new response body")
        rows, dropped = _items(data, channel)
        with (folder / "feed.xml").open("xb") as stream:
            stream.write(data)
        info.update(sha256=_sha(data), items=len(rows), skipped=dropped, ok=True)
    except fetch.FetchError as exc:
        info.update(status=exc.status, retry_after=exc.retry_after, error="fetch_failed")
    except (ValueError, OverflowError, RecursionError, AssertionError):
        info.update(error="wrong_or_unreadable_feed")
    info.update(available=_stamp())
    with (folder / "receipt.json").open("x", encoding="utf-8") as stream:
        stream.write(compact(info) + "\n")
    return info


def _open(path, stop):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        note = decode(_read(directory, "receipt.json", ".json").decode())
        if not isinstance(note, dict) or note.get("ok") is not True or note.get("status") != 200:
            raise ValueError("invalid receipt")
        channel = note.get("channel")
        if not isinstance(channel, str) or channel not in _FEEDS or note.get("url") != _FEEDS[channel][1]:
            raise ValueError("invalid channel")
        start, seen, ready = (parse_time(note.get(k)) for k in ("started", "observed", "available"))
        if not start <= seen <= ready < stop:
            raise ValueError("receipt outside cutoff")
        data = _read(directory, "feed.xml", ".xml")
    finally:
        os.close(directory)
    if _sha(data) != note.get("sha256"):
        raise ValueError("saved feed changed")
    rows, dropped = _items(data, channel)
    if note.get("items") != len(rows) or note.get("skipped") != dropped:
        raise ValueError("invalid item counts")
    return note, rows


def _next_passage(title, passages, choice, corrections):
    """Point to missing evidence without replacing a qualifier in the short read."""
    seen = {p["start"] for p in choice}
    keys = measure_review.measures(title)
    groups = set(keys.values())
    present, paired = set(), set()
    ranked = []
    for index, p in enumerate(passages):
        if p["start"] in corrections and p["start"] not in seen:
            return index
        values = measure_review.measures(p["text"])
        supports = values.keys() & keys.keys()
        peer = {keys[x] for x in supports} & {g for k, g in values.items() if k not in keys}
        if p["start"] in seen:
            present.update(supports)
            paired.update(peer)
        else:
            ranked.append((index, supports, peer, values))

    def rank(row):
        index, supports, peer, values = row
        score = 10 * len(supports - present) + 5 * len((peer & groups) - paired)
        # Catch test matrices where a headline offers no numbers for the workload itself.
        if (sum(k == "rate" for k in values.values()) >= 3
                and re.search("实测|测试|演示|性能|输入|读取|生成|推理", passages[index]["text"])):
            score += 2
        return score, -index

    if not ranked:
        return None
    best = max(ranked, key=rank)
    return best[0] if rank(best)[0] else None


def _lookup(passages, find, hit):
    """Return exactly one whole paragraph in source order, or an explicit miss."""
    if (not isinstance(find, str) or not find.strip() or len(find) > 60 or not article._safe(find)
            or type(hit) is not int or not 1 <= hit <= 500):
        raise ValueError("invalid literal paragraph search")

    def fold(value):
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())

    needle = fold(find)
    hits = [p for p in passages if needle in fold(p["text"])]
    return hits[hit - 1:hit], len(hits)


def _locate(passages, *, outline, pick, ask):
    texts = [p["text"] for p in passages]
    fields = dict(index_base=0, meaning_verified=False, has_follow=False)
    if outline is not None:
        if type(outline) is not int or not 0 <= outline < len(passages):
            raise ValueError("invalid outline offset")
        stop = min(outline + 32, len(texts))
        fields.update(read="outline", outline_start=outline,
                      outline=paragraph_finder.hints(texts)[outline:stop],
                      next_start=stop if stop < len(texts) else None)
        return fields, []
    if pick is not None:
        if type(pick) is not int or not 0 <= pick < len(passages):
            raise ValueError("invalid paragraph index")
        fields.update(read="pick", indices=[pick])
        return fields, [passages[pick]]
    if not isinstance(ask, str) or not ask.strip() or len(ask) > 120 or not article._safe(ask):
        raise ValueError("invalid question")
    order = paragraph_finder.rank(ask, texts)
    chosen = []
    left = 900
    for pos in order[:2]:
        size = len(texts[pos])
        if size <= left:
            chosen.append(pos)
            left -= size
    fields.update(read="ask", indices=chosen, ranked=len(order))
    return fields, [passages[i] for i in chosen]


def _detail(row, note, follow=False, *, find=None, hit=None, outline=None, pick=None, ask=None):
    modes = sum(x is not None for x in (note, find, outline, pick, ask)) + bool(follow)
    if modes > 1 or (hit is not None and find is None):
        raise ValueError("conflicting paragraph lookup modes")
    # Offsets refer to the XML-decoded description as UTF-8, not the XML transport.
    page = wire_page._Wire(row["html"], wire_page._DRIVE)
    scope = article._Scope("description")
    page.stack[0].scope = scope
    page.feed(page.source)
    page.close()
    if (page.blocked or page.scopes or page.bodies or page.labels or len(page.stack) != 1
            or page.readings["heading"] or not 1 <= len(scope.passages) <= 500):
        raise ValueError("unclear paragraph boundaries")
    page.readings["heading"] = [row["title"]]
    choice = wire_page._context(page, scope, row["url"])
    if not choice:
        raise ValueError("no usable paragraphs")
    # One linear pass over the description converts character offsets to UTF-8.
    passages, pos, offset = [], 0, 0
    for start, end, text in scope.passages:
        if not pos <= start < end:
            raise ValueError("overlapping paragraphs")
        left = offset + len(page.source[pos:start].encode())
        offset = left + len(page.source[start:end].encode())
        pos = end
        passages.append(dict(start=left, end=offset, text=text))
    corrections = {p["start"] for p in passages if correction_line(p["text"])}
    extra = _next_passage(row["title"], passages, choice, corrections)
    if follow and extra is None:
        raise ValueError("no supplementary passage")
    shown = {p["start"] for p in choice} if follow else set()
    if follow:
        choice = [passages[extra]]
    if note is not None and (not isinstance(note, str) or not 1 <= len(note) <= 1500
                            or not note.strip() or not article._safe(note)):
        raise ValueError("invalid note")
    out = dict(id=row["id"], url=row["url"], title=row["title"], publisher_wall=row["wall"],
               description_sha256=_sha(row["html"].encode()), eligible_paragraphs=len(passages),
               offsets="description_utf8", read="note" if note is not None else "follow" if follow else "first",
               has_follow=extra is not None and not follow and note is None)
    if note is not None:
        audit = measure_review.compare(note, passages)
        out["figures"] = dict(audit, scope="description", meaning_verified=False)
        flagged = {r["start"] for r in audit["review"]}
        if flagged:
            priority = [p for p in passages if p["start"] in flagged]
            picked = []
            remaining = 900
            for item in priority + choice:
                if len(picked) == 3:
                    break
                if item["start"] not in {x["start"] for x in picked} and len(item["text"]) <= remaining:
                    picked.append(item)
                    remaining -= len(item["text"])
            choice = picked
    if find is not None:
        target = 1 if hit is None else hit
        choice, hits = _lookup(passages, find, target)
        out.update(read="lookup", matched_paragraphs=hits, requested_hit=target, has_follow=False)
    if any(x is not None for x in (outline, pick, ask)):
        more, choice = _locate(passages, outline=outline, pick=pick, ask=ask)
        out.update(more)
    shown.update(p["start"] for p in choice)
    out.update(unread_candidates=len(passages) - len(shown), correction_candidates=len(corrections),
               unread_corrections=len(corrections - shown))
    out["excerpt"] = [{k: p[k] for k in ("start", "end", "text")} for p in choice]
    return out


def inspect(path, cutoff, *, previous=None, show=None, note=None, term=None, follow=False,
            find=None, hit=None, outline=None, pick=None, ask=None):
    stop = parse_time(cutoff)
    receipt, rows = _open(path, stop)
    meta = dict(channel=receipt["channel"], cutoff=cutoff, sha256=receipt["sha256"],
                observed=receipt["observed"], available=receipt["available"],
                verified_publish_time=False, scope="receipt_only", items=len(rows),
                skipped=receipt["skipped"])
    if show is not None:
        if term is not None or previous is not None:
            raise ValueError("show requires a single snapshot and article ID")
        selection = [q for q in rows if q["id"] == show]
        if len(selection) != 1:
            raise ValueError("missing article ID")
        return dict(meta, **_detail(selection[0], note, follow, find=find, hit=hit,
                                    outline=outline, pick=pick, ask=ask))
    if any(x is not None for x in (find, hit, outline, pick, ask)):
        raise ValueError("paragraph lookup requires an article ID")
    if note is not None or follow or (term is not None and (not term.strip() or len(term) > 120)):
        raise ValueError("invalid search")
    before = {}
    if previous is not None:
        prior, old = _open(previous, parse_time(receipt["started"]))
        if prior["channel"] != receipt["channel"]:
            raise ValueError("two different channels")
        before = {q["url"]: q for q in old}
        meta.update(previous=prior["sha256"], prior_items=len(old))
    counts = Counter()
    out = []
    revisions = {}
    needle = term.casefold() if term else None
    for row in rows:
        prior_row = before.get(row["url"])
        state = "listed" if previous is None else (
            "appeared" if prior_row is None else "same" if prior_row["id"] == row["id"] else "revised"
        )
        counts[state] += 1
        if state == "same":
            continue
        current = not needle or needle in row["title"].casefold()
        previous_match = prior_row is not None and needle and needle in prior_row["title"].casefold()
        if not current and not previous_match:
            continue
        if state == "revised":
            revision = dict(previous_id=prior_row["id"])
            if needle:
                revision["term_match"] = "both" if current and previous_match else (
                    "current" if current else "previous"
                )
            revisions[row["id"]] = revision
        out.append([row["id"], state, row["title"]])
    if revisions:
        meta["revisions"] = revisions
    return dict(meta, counts=counts, index=out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cmd = parser.add_subparsers(dest="command", required=True)
    get = cmd.add_parser("capture", allow_abbrev=False)
    get.add_argument("channel", choices=sorted(_FEEDS))
    get.add_argument("destination", help="new directory under a trusted existing parent")
    get.add_argument("--approve-host", choices=[_HOST], help="explicitly approve the publisher's RSS host")
    view = cmd.add_parser("inspect", allow_abbrev=False)
    view.add_argument("snapshot")
    view.add_argument("--cutoff", required=True)
    view.add_argument("--previous", help="prior snapshot of this channel, to skip unchanged items")
    view.add_argument("--term", help="literal title filter (either title for revisions)")
    view.add_argument("--show", help="open one exact story ID")
    view.add_argument("--note", help="short editorial draft without sensitive information")
    view.add_argument("--follow", action="store_true",
                      help="one extra correction or measurement passage after --show")
    view.add_argument("--find", help="return one paragraph containing a literal phrase with --show")
    view.add_argument("--hit", type=int, help="1-based matching paragraph to read with --find")
    view.add_argument("--outline", type=int, nargs="?", const=0, metavar="START",
                      help="up to 32 short search hints, starting at zero-based START (default 0)")
    view.add_argument("--pick", type=int, help="inspect one zero-based outline index")
    view.add_argument("--ask", help="locate up to two possible paragraphs using a short Chinese question")
    args = parser.parse_args(argv)
    try:
        if args.command == "capture":
            result = capture(args.channel, args.destination, args.approve_host)
            print(compact(result))
            return int(not result["ok"])
        print(compact(inspect(args.snapshot, args.cutoff, previous=args.previous,
                              show=args.show, term=args.term, note=args.note, follow=args.follow,
                              find=args.find, hit=args.hit, outline=args.outline,
                              pick=args.pick, ask=args.ask)))
        return 0
    except (OSError, ValueError, OverflowError, RecursionError, AssertionError):
        parser.error("verify the saved snapshot, article ID, clock order and file paths")


if __name__ == "__main__":
    raise SystemExit(main())
