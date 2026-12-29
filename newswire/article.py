"""Extract reviewable passages from one already-fetched, untrusted HTML page."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser

from .files import decode
from .model import CONTROL, parse_time, public_url

_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_SKIP = set(("aside footer nav form button select textarea template noscript iframe object "
             "svg canvas style pre code dialog audio video").split())
_NOISE = re.compile(
    r"(?:^|[\W_])(?:related|recommend\w*|comments?|share|advert\w*|ads?|promo|sidebar|"
    r"newsletter|subscribe|social|author|profile|account|login|paywall|hidden|sr-only)(?:[\W_]|$)", re.I)
_GATE = re.compile(
    r"just a moment|access denied|checking your browser|verify (?:you|that you)|captcha|request blocked|"
    r"(?:sign in|log in|subscribe) to (?:read|continue|access|view)|"
    r"登录后|请先登录|登录.{0,30}继续阅读|安全验证|访问受限|人机验证|订阅后|enable javascript and cookies", re.I)
_UNSAFE = re.compile(
    r"[<>@]|://|\b(?:bearer|password|passwd|credentials?|authorization|sessionid|"
    r"api[-_ ]?key|access[-_ ]?token|private key|signed in as|my account|log out)\b|"
    r"(?:cookie|token|secret|session|username|account)\s*[:=]|\b(?:sk-|ghp_)\w{8,}|"
    r"账号|帐号|密码|验证码|手机号|身份证|个人中心|退出登录|(?<!\d)1[3-9]\d{9}(?!\d)|"
    r"(?:ignore|disregard|override).{0,60}(?:instructions?|prompt|previous|above)|system prompt|"
    r"(?:system|assistant|developer|user)\s*:|(?:忽略|无视).{0,40}(?:指令|提示|之前|以上)|"
    r"系统提示|执行命令|相关阅读|相关推荐|延伸阅读|read more|related articles", re.I)
_TYPES = {"article", "newsarticle", "techarticle", "blogposting", "reportagenewsarticle"}
_META = {prefix + key: kind for prefix in ("article:", "og:article:")
         for key, kind in (("published_time", "published"), ("modified_time", "modified"))}


def _safe(value):
    normalized = unicodedata.normalize("NFKC", value)
    return (not CONTROL.search(value) and not _UNSAFE.search(normalized)
            and not any(unicodedata.category(c) in {"Cf", "Cs"} for c in value))


def _key(s):
    return "".join(c for c in unicodedata.normalize("NFKC", s).casefold() if c.isalnum())


def _title_key(value):
    # Preserve case (Gb vs GB), decimals, signs, units, whitespace between numbers and ratios.
    text = unicodedata.normalize("NFKC", value).translate(str.maketrans("“”‘’−", "\"\"''-"))
    return re.sub(r"\s*\|\s*", "|", " ".join(text.split()))


def _matches(s, expected):
    return _title_key(s) == expected or _title_key(re.split(r"\s[–—|-]\s|[|｜]", s, maxsplit=1)[0]) == expected


def _articles(obj):
    items = obj if isinstance(obj, list) else [obj]
    for node in items:
        if not isinstance(node, dict):
            continue
        types = node.get("@type", [])
        for kind in types if isinstance(types, list) else [types]:
            if isinstance(kind, str) and kind.lower().removeprefix(
                    "https://schema.org/").removeprefix("http://schema.org/") in _TYPES:
                yield node
                break
        if "@graph" in node:
            yield from _articles(node["@graph"])


def _clock(values, kind, warnings):
    precise, days, local = {}, set(), set()
    for value in values:
        try:
            if not isinstance(value, str) or len(value) > 40:
                raise ValueError
            value = value.strip()
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                days.add(date.fromisoformat(value).isoformat())
            elif re.fullmatch(r".{10}T[0-9:]{5,8}(?:\.\d{1,6})?(?:-00:00)?", value):
                wall = value.removesuffix("-00:00")
                if len(wall) == 16:
                    wall += ":00"
                parse_time(wall + "Z")  # validate fields only
                local.add(wall[:10])
                warnings.add(kind + "_no_offset")
            else:
                precise.setdefault(parse_time(value), value)
        except ValueError:
            warnings.add(kind + "_invalid")
    stamp = next(iter(precise.values()), None)
    if len(precise) > 1 or len(days | local | ({stamp[:10]} if stamp else set())) > 1:
        warnings.add(kind + "_conflict")
        return None
    return stamp or next(iter(days), None)


@dataclass
class _Scope:
    tag: str
    headings: list = field(default_factory=list)
    passages: list = field(default_factory=list)


@dataclass
class _Frame:
    tag: str
    scope: _Scope
    skip: bool
    start: int
    parts: list | None = None


class _Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.root = _Scope("root")
        self.stack = [_Frame("", self.root, False, 0)]
        self.scopes = []
        self.titles = []
        self.nodes = []
        self.times = {"published": [], "modified": []}
        self.warnings = set()
        self.blocked = False
        self.capture = None

    def _passage_length(self, text):
        return 16 <= len(text) <= 900

    def _pos(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if len(self.stack) > 256:
            raise ValueError
        a = {k: v or "" for k, v in attrs}
        parent = self.stack[-1]
        scope = parent.scope
        skip = (parent.skip or tag in _SKIP or "hidden" in a or "inert" in a
                or a.get("aria-hidden", "").lower() == "true"
                or _NOISE.search(" ".join(a.get(k, "") for k in ("class", "id", "role")))
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style", ""), re.I))
        if not skip and tag == "meta":
            key = a.get("property", a.get("name", "")).lower()
            if key in _META:
                self.times[_META[key]].append(a.get("content"))
            elif key == "og:title":
                self.titles.append(a.get("content", ""))
        if tag in _VOID:
            if tag == "br" and not skip:
                self.handle_data(" ")
            return
        if not skip and tag in ("main", "article"):
            scope = _Scope(tag)
            self.scopes.append(scope)
        ld = tag == "script" and a.get("type", "").split(";")[0].strip().lower() == "application/ld+json"
        if tag == "script" and not ld:
            skip = True
        if self.capture and (skip or tag in {"main", "article", "p", "h1", "script", "title"}):
            self.capture.parts = None
            self.capture = None
        frame = _Frame(tag, scope, bool(skip), self._pos())
        paragraph = tag == "p" and scope is not self.root and not any(
            f.tag in {"header", "figure", "table", "figcaption"} for f in self.stack)
        if not skip and (ld or tag in ("title", "h1") or paragraph):
            frame.parts = []
            self.capture = frame
        self.stack.append(frame)

    def handle_data(self, data):
        if self.capture:
            self.capture.parts.append(data)
        elif not self.stack[-1].skip and _GATE.search(data[:500]):
            self.blocked = True

    def handle_endtag(self, tag):
        if not tag or tag in _VOID:
            return
        i = len(self.stack) - 1
        while i and self.stack[i].tag != tag:
            i -= 1
        if not i:
            return
        frame = self.stack[i]
        if self.capture and any(f is self.capture for f in self.stack[i:]):
            self.capture = None
        del self.stack[i:]
        if frame.parts is None:
            return
        data = "".join(frame.parts)
        if tag == "script":
            try:
                self.nodes.extend(list(_articles(decode(data))))
            except (ValueError, RecursionError):
                self.warnings.add("invalid_jsonld")
            return
        text = " ".join(data.split())
        if _GATE.search(text[:900]) or (tag != "p" and re.fullmatch(
                r"(?:登录|sign in|log in|login)(?:\s*[|–—-].*)?", text, re.I)):
            self.blocked = True
        if tag == "title":
            self.titles.append(text)
        elif tag == "h1":
            frame.scope.headings.append(text)
        elif tag == "p" and self._passage_length(text) and _safe(text):
            end = self.source.find(">", self._pos()) + 1
            if end and re.fullmatch(r"</p\s*>", self.source[self._pos():end], re.I):
                frame.scope.passages.append((frame.start, end, text))


def _score(text):
    facts = re.findall(r"\d+(?:\.\d+)?%?|\b[A-Z]{2,}\b|发布|增加|支持|降低|提升|"
                       r"\b(?:released|added|supports|increased|reduced)\b", text)
    return 100 * len(set(facts)) // max(60, len(text))


def _pick(source, passages, url):
    chosen, seen, remaining = [], set(), 900
    for start, end, text in sorted(passages, key=lambda p: -_score(p[2])):
        if text in seen or len(text) > remaining:
            continue
        seen.add(text)
        remaining -= len(text)
        raw = source[start:end].encode()
        offset = len(source[:start].encode())
        chosen.append(dict(text=text, url=url, start=offset, end=offset + len(raw),
                           sha256=hashlib.sha256(raw).hexdigest(), score=_score(text)))
        if len(chosen) == 3:
            break
    return sorted(chosen, key=lambda p: p["start"])


def parse(body: bytes, *, url: str, title: str) -> dict:
    """No downloads, script execution, implicit clocks or fallback to body text."""
    url = public_url(url)
    result = dict(status="invalid", title=None, published=None, modified=None,
                  basis="unknown", paragraphs=[], warnings=[])
    if (not isinstance(body, bytes) or len(body) > 4_000_000 or not isinstance(title, str)
            or not 1 <= len(title) <= 300 or not _safe(title) or not _key(title)):
        return result
    try:
        source = body.decode("utf-8")
        page = _Page(source)
        page.feed(source)
        page.close()
    except (ValueError, AssertionError, RecursionError):
        return result
    if page.blocked:
        return dict(result, status="blocked")
    scopes = [s for s in page.scopes if s.tag == "article"] or page.scopes
    if not scopes:
        return dict(result, status="empty")
    key = _title_key(title)
    matches = []
    for scope in scopes:
        candidates = scope.headings
        if not candidates and len(scopes) == 1:
            outer = [t for s in page.scopes if s.tag == "main" for t in s.headings]
            candidates = outer or page.root.headings or page.titles
        valid = [t for t in candidates if 0 < len(t) <= 300 and _safe(t) and _matches(t, key)]
        if valid:
            matches.append((scope, valid[0]))
    if len(matches) != 1:
        return dict(result, status="mismatch")
    scope, heading = matches[0]
    passages = _pick(source, scope.passages, url)
    if not passages:
        return dict(result, status="empty")
    if len(scopes) != 1:
        page.times = {"published": [], "modified": []}
        page.warnings.add("multiple_articles")
    for node in page.nodes:
        headline = node.get("headline", node.get("name"))
        sole = headline is None and len(page.nodes) == 1 and len(scopes) == 1
        if not sole and (not isinstance(headline, str) or len(headline) > 300
                         or not _matches(headline, key)):
            page.warnings.add("unmatched_jsonld")
            continue
        for field_name, kind in (("datePublished", "published"), ("dateModified", "modified")):
            if field_name in node:
                page.times[kind].append(node[field_name])
    published = _clock(page.times["published"], "published", page.warnings)
    modified = _clock(page.times["modified"], "modified", page.warnings)
    basis = "unknown" if not published else "date" if len(published) == 10 else "explicit"
    return dict(status="ok", title=heading, published=published, modified=modified, basis=basis,
                paragraphs=passages, warnings=sorted(page.warnings))
