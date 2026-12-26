"""Offline review of two successful captures of the same public documentation page."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from .model import CONTROL, parse_time, public_url

MAX_BYTES = 8 * 1024 * 1024
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"li", "p", "tr", "pre", "blockquote", "dt", "dd", "caption", "title"}
IGNORE = {"script", "style", "noscript", "template", "nav", "aside", "footer", "button",
          "svg", "form", "iframe", "canvas", "dialog"}
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
NOISE = re.compile(r"^(?:last updated(?: on)?|最后更新(?:于|时间)?|上次更新)(?:[：:\s]|$)", re.I)
FAILURE = re.compile(r"access denied|bad gateway|just a moment|captcha|verify you are human|"
                     r"enable javascript|service unavailable|加载失败|正在加载|访问受限|"
                     r"^(?:loading[. …]*|404\b.*|not found|page not found|请登录)$", re.I)
DAY = re.compile(r"^(?:(?:时间|日期|公告日期)\s*[:：]\s*)?(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?(?!\d)")


class Review(ValueError):
    """Do not compare or promote this capture."""


class Page(HTMLParser):
    """Read visible block text only. Never follow links or interpret script data."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.blocks = []
        self.parts = []
        self.title = ""
        self.closed = False
        self.scope = 0
        self.badge = None
        self.column_header = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in VOID:
            if tag == "br":
                self.handle_data(" ")
            return
        if len(self.stack) >= 256:
            raise Review("excessive nesting")
        _, hidden, scope, block = self.stack[-1] if self.stack else ("", False, 0, "")
        hidden = (hidden or tag in IGNORE or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                  or attrs.get("role") == "navigation"
                  or bool({"hash-link", "header-anchor", "table-of-contents", "breadcrumbs"}
                          & set((attrs.get("class") or "").split())))
        if not hidden:
            if tag == "main" or attrs.get("role") == "main":
                scope = max(scope, 1)
            if tag == "article" or attrs.get("id") == "content-area":
                scope = 2
            self.scope = max(scope, self.scope)
            if tag in BLOCKS and not block:
                block = tag
            if tag == "tr":
                self.column_header = False
            if tag in {"td", "th"} and block == "tr":
                self.column_header |= tag == "th"
                self.parts.append(" | ")
                for span in ("colspan", "rowspan"):
                    if attrs.get(span, "1") != "1":
                        self.parts.append(f"[{span}={attrs.get(span)}] ")
            if block and tag in {"s", "del", "strike"}:
                self.parts.append("[删除线]")
        self.stack.append((tag, hidden, scope, block))

    def handle_data(self, data):
        if not self.stack or self.stack[-1][1]:
            return
        tag, _, scope, block = self.stack[-1]
        if block:
            self.parts.append(data)
        elif data.strip():
            # Some timelines put a separate date badge just before each entry heading.
            self.badge = (scope, data.strip()) if tag in {"div", "time"} and DAY.fullmatch(data.strip()) else None

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not any(frame[0] == tag for frame in reversed(self.stack)):
            return
        # Ignore optional inline closing tags but reject unfinished content blocks.
        while self.stack and self.stack[-1][0] != tag:
            if self.stack[-1][0] in BLOCKS | {"main", "article"}:
                raise Review("incomplete markup")
            self.stack.pop()
        if not self.stack:
            return
        _, hidden, scope, block = self.stack.pop()
        if hidden:
            return
        if tag == "html":
            self.closed = True
        if block and not (self.stack and self.stack[-1][3]):
            value = " ".join("".join(self.parts).replace("\u200b", "").split())
            self.parts.clear()
            if tag == "tr":
                value = value.removeprefix("| ")
                if self.column_header:
                    tag = "header_row"
            if CONTROL.search(value) or "\ufffd" in value:
                raise Review("invalid text")
            if tag == "title":
                self.title = value
            elif value and not NOISE.search(value):
                if tag in HEADINGS - {"h1"} and self.badge and self.badge[0] == scope:
                    value = self.badge[1] + " " + value
                self.badge = None
                self.blocks.append((scope, tag, value))

    def sections(self, html):
        if len(html.encode()) > MAX_BYTES:
            raise Review("oversize page")
        self.feed(html)
        self.close()
        if not self.closed or self.stack or not self.blocks or self.rawdata:
            raise Review("incomplete or empty page")
        content = [(tag, s) for level, tag, s in self.blocks if level == self.scope]
        headings = [s for tag, s in content if tag == "h1"]
        if len(headings) > 1:
            raise Review("ambiguous page title")
        title = headings[0] if headings else self.title
        if not title or len(title) > 300 or FAILURE.search(title) or FAILURE.search(self.title):
            raise Review("missing or failed page title")
        path = {}
        sections = defaultdict(list)
        for tag, value in content:
            if FAILURE.search(value):
                raise Review("possible error or loading page")
            if tag in HEADINGS:
                if len(value) > 500:
                    raise Review("oversize heading")
                path = {k: v for k, v in path.items() if k < tag}
                if tag != "h1":
                    path[tag] = value
            else:
                row = tag if tag in {"tr", "header_row"} else ""
                sections[tuple(path.values())].append((row, value))
        if not sections or not any(tag not in HEADINGS | {"caption"} for tag, _ in content):
            raise Review("no static body")
        return title, sections


def heading_day(path):
    for heading in reversed(path):
        match = DAY.match(heading)
        if match:
            try:
                return date(*map(int, match.groups())).isoformat()
            except ValueError:
                return None
    return None


def compare(old: str, new: str, *, url: str, before: str, after: str, title: str | None = None):
    first, last = parse_time(before), parse_time(after)
    if first >= last:
        raise ValueError("captures must be chronological")
    result = dict(url=public_url(url), before=first.isoformat(), after=last.isoformat(),
                  published=None, basis="unknown", changes=[], review=[])
    try:
        original, left = Page().sections(old)
        current, right = Page().sections(new)
        if original != current or (title is not None and current != title):
            raise Review("page title mismatch")
        result["title"] = current
        if not left.keys() & right.keys():
            raise Review("no matching sections")
        sizes = [sum(map(len, sections.values())) for sections in (left, right)]
        if max(sizes) > 2 * min(sizes):
            raise Review("possible partial capture")
        changes = []
        budget = 10000
        for path in dict.fromkeys([*right, *left]):
            a, b = left.get(path, []), right.get(path, [])
            prior, present = Counter(a), Counter(b)
            removed, added = prior - present, present - prior
            table = any(row for row, _ in a + b)
            if not (removed or added):
                if table and a != b:
                    raise Review("check table order and column meanings")
                continue
            delta = dict(section=list(path), heading_date=heading_day(path),
                         kind="edited" if removed and added else "removed" if removed else "added",
                         old=[s for _, s in removed.elements()], new=[s for _, s in added.elements()])
            if table:
                # A column rename, row movement or note can change the meaning of every cell.
                delta["table"] = True
                # Keep nearby conditions and the first row as a guide, never infer cell prices.
                header = next((s for row, s in b if row), None)
                delta["context"] = [s for row, s in b if (row != "tr" or s == header or "[rowspan=" in s)
                                    and (row, s) not in added]
            changes.append(delta)
            budget -= len(json.dumps(delta, ensure_ascii=False))
            if len(changes) > 30 or budget < 0:
                raise Review("large change; inspect both pages")
        result["changes"] = changes
        if changes:
            result["review"].append("verify coverage, dates and conditions against both snapshots")
    except Review as exc:
        result["review"].append(str(exc))
        result["status"] = "unknown"
        return result
    result["status"] = "changed" if changes else "unchanged"
    return result


def read_html(path):
    if not path.is_file():
        raise ValueError("expected a regular file")
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("oversize page")
    return data.decode("utf-8-sig")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    for name in ("url", "before", "after"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--title")
    args = vars(parser.parse_args())
    try:
        for key in ("old", "new"):
            args[key] = read_html(args[key])
        report = compare(**args)
    except (ValueError, OSError, OverflowError):
        report = dict(status="unknown", changes=[], review=["check input files, URL and capture times"])
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    return 2 if report["status"] == "unknown" else 0


if __name__ == "__main__":
    raise SystemExit(main())
