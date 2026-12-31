"""Discover up to 12 ZOL article leads from sealed lists, entirely offline."""
from __future__ import annotations

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from . import zol_promos as zol


def _article(href, source):
    """Resolve only literal article links. Never repair a questionable URL."""
    if not href or len(href) > 160:
        return None
    if href.startswith("//"):
        href = "https:" + href
    elif href.startswith("/"):
        href = "https://" + zol._SOURCE.fullmatch(source)[1] + href
    match = zol._SOURCE.fullmatch(href)
    if match and re.fullmatch(r"[1-9][0-9]*/[1-9][0-9]*(?:_all)?\.html", match[2]):
        return href


def _key(url):
    return url.removesuffix(".html").removesuffix("_all")


_MEDIA = re.compile(r"视频|直播|录播|回放|重播|点击播放|\b(?:video|live|replay)\b", re.I)


class _List(HTMLParser):
    """Read the main list's visible headline and first description only."""
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.stack = []
        self.rows = []
        self.item = None

    def handle_starttag(self, tag, attrs):
        if tag in {"img", "br", "input", "hr", "meta", "link", "source", "wbr", "base",
                   "area", "embed", "param", "col", "track"}:
            return
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        parent = self.stack[-1][1] if self.stack else None
        state = None
        media = tag == "video" or _MEDIA.search((a.get("class") or "").replace("_", "-"))
        if self.item is not None and media:
            self.item["links"].append(None)
        if (parent == "skip" or tag in {"nav", "aside", "script", "style", "footer", "template",
                                       "noscript", "video", "iframe", "audio"}
                or "hidden" in a or a.get("aria-hidden") == "true"
                or media or {"ad", "advert"} & set(classes)):
            state = "skip"
        elif tag == "ul" and "content-list" in classes and self.item is None:
            state = "list"
        elif parent == "list" and tag == "li":
            state = "item"
            self.item = {"links": [], "title": [], "summary": []}
        elif parent == "item" and tag == "div" and "info-mod" in classes:
            state = "article"
        elif parent == "article" and tag == "div" and "info-head" in classes:
            state = "head"
        elif parent == "head" and tag == "a":
            links = [v for k, v in attrs if k == "href"]
            link = _article(links[0], self.source) if len(links) == 1 else None
            if "onclick" in a or _MEDIA.search(a.get("title") or ""):
                link = None
            self.item["links"].append(link)
            state = "title"
        elif parent == "article" and tag == "p" and not self.item["summary"]:
            state = "summary"
        elif parent in ("title", "summary") and tag in {"em", "span", "b", "strong", "i"}:
            state = parent
        elif parent == "title":
            self.item["links"].append(None)
        self.stack.append((tag, state))

    def handle_data(self, data):
        if self.stack and self.stack[-1][1] == "head" and _MEDIA.search(data):
            self.item["links"].append(None)
        if self.stack and self.stack[-1][1] in ("title", "summary"):
            self.item[self.stack[-1][1]].append(data)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            return
        _, state = self.stack.pop()
        if state == "item":
            links = self.item["links"]
            if len(links) == 1 and links[0]:
                self.rows.append((links[0], zol._clean(self.item["title"]),
                                  zol._clean(self.item["summary"])[:300]))
            self.item = None


# First matching category wins. An external drive or dock is not an internal part.
_PARTS = {
    "external": r"移动硬盘|移动固态|移动SSD|扩展坞|硬盘盒|私有云|NAS\b",
    "cooling": r"散热器|水冷|风冷",
    "board": r"主板|板U套装",
    "gpu": r"显卡|RTX\s*\d{4}|RX\s*\d{4}",
    "cpu": r"处理器|CPU|锐龙|酷睿",
    "memory": r"内存|DDR[345]",
    "ssd": r"固态|SSD|NVMe",
    "hdd": r"机械硬盘|台式机硬盘|HDD",
    "psu": r"电源",
    "case": r"机箱",
    "display": r"显示器",
    "input": r"键盘|鼠标",
}
_SECONDARY = {"display", "input", "external"}
_SKIP = re.compile(r"广告|图集|排行|榜单|热卖榜|指南|推荐|选购|盘点|"
                   r"发布|年推|前瞻|评测|预算|哪款|清单|笔记本电脑|一体机|手机|充电宝|移动电源|"
                   r"https?[:：]|www\.|[\x00-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", re.I)
_AMOUNT = re.compile(r"[0-9]+(?:\.[0-9]+)?\s*元|[￥¥]\s*[0-9]+")
_DISCOUNT = re.compile(r"(?:降|减|省|补贴|立返|优惠|券)\s*[￥¥]?\s*[0-9]+(?:\.[0-9]+)?\s*元?")
_OFFER = re.compile(r"特惠|优惠|限时|低至|折扣|促销|到手|好价|秒杀|直降|手慢无|国补|[0-9]折")
_SPEC = re.compile(r"[A-Z]+[- ]?[0-9]{2,}|[0-9]+\s*(?:GB|TB|G内存|MHz|W\b)", re.I)


def _lead(url, title, summary, page):
    if (not 1 <= len(title) <= 180 or _SKIP.search(title) or zol._SYSTEM.search(title)
            or _MEDIA.search(title) or _MEDIA.search(summary)):
        return None
    part = next((name for name, pattern in _PARTS.items() if re.search(pattern, title, re.I)), None)
    if not part:
        return None
    if _AMOUNT.search(_DISCOUNT.sub("", title)):
        signal = "headline_amount"
    elif _OFFER.search(title) or _DISCOUNT.search(title):
        signal = "promotion"
    elif _AMOUNT.search(summary) or _OFFER.search(summary):
        signal = "summary_hint"
    else:
        return None
    spec = bool(_SPEC.search(title + " " + summary))
    return dict(url=url, title=title, part=part, signal=signal, spec_hint=spec, listing=page)


def _priority(row):
    return (not row["spec_hint"], ["headline_amount", "promotion", "summary_hint"].index(row["signal"]),
            row["url"].endswith("_all.html"))


def discover(archives, limit=12):
    if type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("expected a limit of 1..12")
    listings, leads, captured = [], {}, set()
    for root in archives:
        # Exhaust every generator, including trailing robots receipts, before returning.
        for meta, body in zol._pages(root):
            source = meta["source"]
            path = zol._SOURCE.fullmatch(source)[2]
            if path != "list.html" and not path.startswith("more/"):
                captured.add(_key(source))
                continue
            parser = _List(source)
            parser.feed(body)
            parser.close()
            page = len(listings)
            listings.append(dict(source=source, sha256=meta["sha256"], available=meta["available"],
                                 headline_links=len(parser.rows)))
            for url, title, summary in parser.rows:
                row = _lead(url, title, summary, page)
                key = _key(url)
                if row and (key not in leads or _priority(row) < _priority(leads[key])):
                    leads[key] = row
    if not listings:
        raise ValueError("no listing")
    for key in captured:
        leads.pop(key, None)
    ranked, counts = [], {}
    for row in sorted(leads.values(), key=_priority):
        part = row["part"]
        # Two rounds of core parts before peripherals join the rotation.
        turn = counts.get(part, 0)
        counts[part] = turn + 1
        ranked.append((turn + 2 * (part in _SECONDARY), row))
    selected = [row for _, row in sorted(ranked, key=lambda pair: pair[0])[:limit]]
    return dict(evidence="listing_only", verified_retail=False, listings=listings, candidates=selected)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archives", type=Path, nargs="+")
    cli.add_argument("--limit", type=int, default=12)
    cli.add_argument("--urls", action="store_true", help="only selected article URLs, one per line")
    args = cli.parse_args(argv)
    try:
        data = discover(args.archives, args.limit)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, AssertionError,
            OverflowError, IndexError):
        cli.error("expected sealed local ZOL lists and limit 1..12")
    if args.urls:
        for row in data["candidates"]:
            print(row["url"])
    else:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
