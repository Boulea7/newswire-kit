"""Short, attributed extracts from saved wire pages aligned with an independent feed receipt."""

from __future__ import annotations

import re
from datetime import timedelta, timezone
from urllib.parse import urlsplit

from . import article
from .model import parse_time, public_url

_CST = timezone(timedelta(hours=8))
_ROUTES = {
    "www.cls.cn": r"/detail/[0-9]{1,15}",
    "www.yicai.com": r"/news/[0-9]{1,15}\.html",
    "www.chinaflashmarket.com": r"/a/[0-9]{1,15}",
    "www.thelec.net": r"/news/articleView\.html\?idxno=[0-9]{1,15}",
}
_LOCK = re.compile(
    r"(?:^|[\s_-])(?:paywall|members?-only|premium-only|locked)(?:$|[\s_-])", re.IGNORECASE
)
_WALL = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}) ([0-9]{2}:[0-9]{2}(?::[0-9]{2})?)(?: 星期[一二三四五六日])?"
)
_CLOCK_KEYS = (("datePublished", "published"), ("dateModified", "modified"))


def _field(host, tag, a):
    classes = set(a.get("class", "").split())
    if host == "www.cls.cn":
        if tag == "div" and {"f-s-40", "l-h-125", "f-w-b"} <= classes:
            return "heading"
        if tag == "div" and {"m-b-15", "f-s-20", "l-h-34p"} <= classes:
            return "brief"
        if tag == "span" and {"f-s-24", "l-h-1375", "f-w-b"} <= classes:
            return "wall"
        if tag == "div" and "article-title" in classes:
            return "heading"
        if tag == "div" and {"f-l", "m-r-10"} <= classes:
            return "wall"
        if tag == "div" and "detail-content" in classes:
            return "body"
    elif tag == "h1":
        return "heading"
    elif host == "www.yicai.com":
        if tag == "em" and "f-fl" in classes:
            return "wall"
        if tag == "div" and a.get("id") == "multi-text":
            return "body"
    elif host == "www.chinaflashmarket.com":
        if tag == "span" and "add-time" in classes:
            return "wall"
        if tag == "div" and "text-div" in classes:
            return "body"
    elif tag == "article" and a.get("id") == "article-view-content-div":
        return "body"
    return None


class _Wire(article._Page):
    """Retain the original source and byte spans, even for div-only sites."""

    def __init__(self, source, host):
        super().__init__(source)
        self.host = host
        self.canonical = []
        self.labels = {}
        self.readings = {"wall": [], "heading": []}
        self.bodies = []
        self.briefs = []
        self.open_body = None

    def _passage_length(self, text):
        return super()._passage_length(text) or (4 <= len(text) < 16 and bool(_BOUNDARY.search(text)))

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        a = {k: v or "" for k, v in attrs}
        if tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical.append(a.get("href"))
        if tag in article._VOID:
            return
        frame = self.stack[-1]
        field = _field(self.host, tag, a)
        if _LOCK.search(a.get("class", "")) or _LOCK.search(a.get("id", "")):
            frame.skip = True
            if field or any(frame.scope is scope for scope in self.bodies):
                self.blocked = True
        if field and len(attrs) != len(a):
            self.blocked = True
        if not field or frame.skip:
            return
        if field == "brief":
            self.briefs.append(frame)
        if field == "body":
            # The Korean edition wraps unrelated navigation in other article elements.
            frame.scope = article._Scope(tag)
            self.bodies.append(frame.scope)
            self.open_body = frame
        elif self.capture is None or self.capture is frame:
            self.labels[id(frame)] = (frame, field)
            self.capture = frame
            frame.parts = []

    def handle_endtag(self, tag):
        if self.stack[-1].tag == tag:
            if self.open_body is self.stack[-1]:
                self.open_body = None
            label = self.labels.pop(id(self.stack[-1]), None)
            if label:
                frame, field = label
                if frame.parts:
                    text = " ".join("".join(frame.parts).split())
                    if field == "brief":
                        pos = self._pos()
                        end = self.source.find(">", pos) + 1
                        if (
                            16 <= len(text) <= 900
                            and article._safe(text)
                            and re.fullmatch(r"</div\s*>", self.source[pos:end], re.IGNORECASE)
                        ):
                            self.bodies.append(
                                article._Scope("brief", passages=[(frame.start, end, text)])
                            )
                    else:
                        if field == "wall" and self.host == "www.cls.cn":
                            text = re.sub(r"^([0-9]{4})年([0-9]{2})月([0-9]{2})日 ", r"\1-\2-\3 ", text)
                        self.readings[field].append(text)
        super().handle_endtag(tag)


def _times(page, feed, heading):
    for node in page.nodes:
        name = node.get("headline", node.get("name"))
        if not isinstance(name, str) or article._title_key(name) != article._title_key(heading):
            page.warnings.add("unmatched_jsonld")
            continue
        if str(node.get("isAccessibleForFree", True)).lower() == "false":
            raise PermissionError
        for src, dest in _CLOCK_KEYS:
            if src in node:
                page.times[dest].append(node[src])
    precision = "explicit"
    if page.host != "www.thelec.net":
        readings = [
            t for t in page.readings["wall"] if re.search(r"[0-9]{4}[-./年]|[0-9]{1,2}:[0-9]{2}", t)
        ]
        if len(readings) != 1 or not (match := _WALL.fullmatch(readings[0])):
            raise ValueError
        # A minute-only newspaper clock never supplies the seconds. Those stay
        # explicitly attributed to the captured, offset-qualified feed.
        visible = match[1] + " " + match[2]
        if feed.astimezone(_CST).strftime("%Y-%m-%d %H:%M:%S")[: len(visible)] != visible:
            raise ValueError
        precision = "feed+local_minute" if len(match[2]) == 5 else "feed+local_second"
        page.times["published"].append(feed.isoformat())
    # Date-only metadata is a local calendar constraint. It is never an instant.
    local = timezone(timedelta(hours=9)) if page.host == "www.thelec.net" else _CST
    for values in page.times.values():
        for i, value in enumerate(values):
            if isinstance(value, str) and len(value) > 10:
                values[i] = parse_time(value).astimezone(local).isoformat()
    published = article._clock(page.times["published"], "published", page.warnings)
    modified = article._clock(page.times["modified"], "modified", page.warnings)
    if (
        not published
        or parse_time(published) != feed
        or page.warnings
        or (modified is not None and parse_time(modified) < feed)
    ):
        raise ValueError
    return published, modified, precision


# Economic and hardware headlines often omit a denial, product stage or comparison base.
_BOUNDARY = re.compile(
    r"不代表|不等于|不意味|并不|并非|不影响|不适用|不包括|排除|相互独立|仍受|仍需|"
    r"仅限|只限|限于|尚未|未确认|未获|未能|未回应|未披露|未指明|未透露|拒绝|拒评|"
    r"不予置评|没有.{0,8}(?:证实|公布|回应|订单)|取决于|前提|条件是|除非|禁止|禁令|"
    r"\b(?:only|unless|yet to|not yet|not include|not mean|not disclose[ds]?|denied|"
    r"subject to|pending|cautioned|depends on|did not|has not|no longer|cannot|"
    r"does not|rather than|refers? to|without|declined to|limited to)\b",
    re.IGNORECASE,
)
_STAGE = re.compile(
    r"客户验证|送样|试产|量产|出货|签约|投产|计划|有待|上限|下限|预计|预估|同比|环比|"
    r"返利|补贴|折扣|采购量|合约价|零售价|评级|下调|分化|未经|传闻|消息人士|"
    r"\b(?:sampling|samples?|validation|qualification|testing|production|commercial|"
    r"shipment[s]?|forecast|estimates?|projected|reportedly|rebates?|year-on-year)\b",
    re.IGNORECASE,
)
_CONTRAST = re.compile(
    r"不过|但是|然而|值得注意|尽管|虽然|但仍|相比|事实上|另据|澄清|"
    r"\b(?:however|although|instead|nevertheless|by contrast|whereas|despite)\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-zA-Z0-9]+(?:[.][0-9]+)?%?|[\u3400-\u9fff]{2,}")
_SERIES = re.compile(r"^(?:第[0-9]+[项条段][：: ]?|[（(][0-9]+[)）]|[0-9]+[、])\s*")


# A headline quantity needs its own supporting passage. Unit and case are significant.
_MEASURE = re.compile(
    r"(?:[+\-−]?[0-9]+(?:\.[0-9]+)?[万亿千百]?|[一二三四五六七八九十百千万亿两]+)\s*"
    r"(?:%|％|元|美元|台|张|卡|支|颗|倍|片|套|条|万亿|[TGMK][Bb](?:/s)?|[MGT]Hz|[kM]?W|[TPE]FLOPS?)"
)
_ACTION = re.compile(
    r"建成|已.{0,3}(?:部署|交付|上市|投入|通过|达成|完成)|投运|投入使用|首批|出货|"
    r"交付|提交|披露|签订|获批|调价|结算|验收|公告|"
    r"\b(?:deployed|shipped|signed|approved|delivered|filing|disclosed|confirmed)\b",
    re.IGNORECASE,
)
_FORWARD = re.compile(
    r"拟|计划|预计|预期|将于|有望|预测|目标|方案|"
    r"\b(?:plans?|planned|expected|will|estimate[sd]?|targets?|forecast)\b",
    re.IGNORECASE,
)


def _quantities(text):
    return {re.sub(r"\s+", "", part) for part in _MEASURE.findall(text)}


def _words(text):
    words = set()
    for token in _WORD.findall(text):
        if token.isascii():
            words.add(token)
        else:
            words.update(token[i : i + 2] for i in range(len(token) - 1))
    return words


def _context(page, scope, url):
    """At most three whole, verbatim passages. Strong qualifications can outrank large numbers."""
    items = scope.passages
    if not items or len(items) > 2000:
        return []
    lead = items[0]
    topic = _words(page.readings["heading"][0])
    claims = _quantities(page.readings["heading"][0]) - _quantities(lead[2])
    anchors = _words(lead[2]) - topic
    remaining = 900 - len(lead[2])
    selected = [lead]
    seen = {_SERIES.sub("", lead[2])}
    options = []
    for passage in items[1:]:
        text = passage[2]
        if len(text) > remaining:
            continue
        identity = _SERIES.sub("", text)
        if identity in seen:
            continue
        seen.add(identity)
        words = _words(text)
        alignment = min(5, len(topic & words)) * 2 + min(3, len(anchors & words))
        if claims and len(topic & words) >= 2 and claims & _quantities(text):
            alignment += 5 + 7 * bool(_ACTION.search(text))
        boundary = min(2, len(set(_BOUNDARY.findall(text))))
        stage = min(3, len(set(_STAGE.findall(text))))
        contrast = bool(_CONTRAST.search(text))
        qualification = 13 * boundary + 3 * stage + 4 * contrast
        facts = min(6, article._score(text))
        options.append((passage, words, qualification, alignment, facts))

    used = _words(lead[2])

    def score(candidate):
        p, words, qualification, alignment, facts = candidate
        overlap = len(used & words) / max(1, len(words))
        # Similar wording is a cost, not a ban. A single number can be a price correction.
        repeat = 16 if overlap > 0.78 else 0
        if len(selected) == 2:
            return alignment + facts * 2 + min(qualification, 16) - repeat, -p[0]
        return alignment + qualification + facts - repeat, -p[0]

    while options and len(selected) < 3:
        best = max(options, key=score)
        passage, words, *_ = best
        selected.append(passage)
        remaining -= len(passage[2])
        used |= words
        options = [q for q in options if q is not best and len(q[0][2]) <= remaining]
    return article._pick(page.source, selected, url)


def _second_read(page, chosen, url):
    """A bounded second read for long reports, separate from the default extract."""
    topic = _words(page.readings["heading"][0])
    seen = {_SERIES.sub("", p["text"]) for p in chosen}
    choices = []
    for entry in page.bodies[0].passages:
        text = entry[2]
        key = _SERIES.sub("", text)
        if key in seen:
            continue
        seen.add(key)
        evidence = min(3, len(set(_STAGE.findall(text))))
        boundary = min(2, len(set(_BOUNDARY.findall(text))))
        contrast = bool(_CONTRAST.search(text))
        subject = len(_words(text) & topic)
        if not (boundary or contrast or evidence or subject >= 3):
            continue
        transitions = bool(_FORWARD.search(text)) and bool(_quantities(text))
        priority = min(subject, 8) * 3 + boundary * 10 + evidence * 2 + 3 * contrast
        priority += 8 * transitions + 4 * bool(_ACTION.search(text))
        choices.append((entry, subject + 5 * transitions, priority))
    selected = []
    left = 900
    # Read an omitted competing qualification, then spend remaining space on the headline subject.
    order = sorted(choices, key=lambda c: -c[2])
    for candidate in order[:1] + sorted(choices, key=lambda c: (-c[1], -c[2])):
        p = candidate[0]
        if p not in selected and len(p[2]) <= left:
            selected.append(p)
            left -= len(p[2])
        if len(selected) == 3:
            break
    return len(choices), article._pick(page.source, selected, url)


def parse(
    body: bytes, *, url: str, title: str, feed_published: str, follow: bool = False, feed_text: str = ""
) -> dict:
    """Parse a known layout. Receipt order and cutoff are checked by article_cli."""
    out = {
        "status": "invalid",
        "title": None,
        "published": None,
        "modified": None,
        "basis": "unknown",
        "paragraphs": [],
        "warnings": [],
    }
    try:
        host = urlsplit(public_url(url)).netloc
        if host not in _ROUTES or not re.fullmatch("https://" + re.escape(host) + _ROUTES[host], url):
            return dict(out, status="unsupported")
        when = parse_time(feed_published)
        if (
            type(body) is not bytes
            or len(body) > 4_000_000
            or not isinstance(title, str)
            or not 1 <= len(title) <= 300
            or not article._safe(title)
            or not article._key(title)
        ):
            return out
        page = _Wire(body.decode("utf-8"), host)
        page.feed(page.source)
        page.close()
    except (ValueError, AssertionError, RecursionError):
        return out
    if page.blocked:
        return dict(out, status="blocked")
    if (
        (page.canonical and page.canonical != [url])
        or len(page.bodies) != 1
        or (page.briefs and (len(page.briefs) != 1 or page.bodies[0].tag != "brief"))
        or page.labels
        or page.open_body is not None
    ):
        return dict(out, status="ambiguous")
    headings = page.readings["heading"]
    brief = bool(page.briefs)
    if brief:
        bulletin = page.bodies[0].passages[0][2]
        if not headings and article._title_key(bulletin) == article._title_key(title):
            headings.append(bulletin)
    if (
        len(headings) != 1
        or not article._safe(headings[0])
        or len(headings[0]) > 300
        or article._title_key(headings[0]) != article._title_key(title)
    ):
        return dict(out, status="mismatch")
    try:
        published, modified, precision = _times(page, when, headings[0])
    except PermissionError:
        return dict(out, status="blocked")
    except (ValueError, OverflowError):
        return dict(out, status="time_mismatch", warnings=sorted(page.warnings))
    out["form"] = "bulletin" if brief else "article"
    if brief:
        if not isinstance(feed_text, str) or len(feed_text) > 3000:
            return out
        message = article._title_key(bulletin)
        if message == article._title_key(title) or message == article._title_key(feed_text):
            return dict(
                out, status="already_in_feed", basis=precision, published=published, modified=modified
            )
    passages = _context(page, page.bodies[0], url)
    if not passages:
        return dict(out, status="empty")
    count, extra = _second_read(page, passages, url)
    if follow and not extra:
        return dict(out, status="no_more_context")
    return dict(
        out,
        status="ok",
        read=2 if follow else 1,
        additional_candidates=count - len(extra) if follow else count,
        title=headings[0],
        published=published,
        modified=modified,
        basis=precision,
        paragraphs=extra if follow else passages,
    )
