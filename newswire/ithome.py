"""Match a saved IT Home article to a witnessed feed title. No network or JavaScript."""
from array import array
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import re

from . import article, desk_index, ledger, model, worker

URL = re.compile(r"https://www\.ithome\.com/(?:[0-9]{1,9}/){1,3}[0-9]{1,9}\.htm")
_CLOCK = timezone(timedelta(hours=8))
_OMIT = re.compile(r"^(?:广告声明|感谢\s*IT之家|相关阅读[：:]?$|延伸阅读[：:]?$|友情提示[：:]|京东直达)")
_EDIT = re.compile(r"更新于|补充更新|勘误|本文有更新|更正声明|本文.{0,10}编辑于")
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0*)?(?![.0-9]))", re.I)
_FORBIDDEN = {"script", "noscript", "template", "form", "iframe", "style", "input", "button"}
# A threshold may be typeset with angle brackets. Only allow a bounded decimal
# adjacent to a quantity and known unit, and only in the derived display field.
_THRESHOLD = re.compile(
    r"(?P<term>数量|产量|成本|功耗|延迟|速度|电压|时长|频率|良率|错误率|流出率|比例|占比)"
    r" *(?P<op>[＞＜<>]) *(?=[0-9]{1,9}(?:\.[0-9]{1,6})? *(?:[%％个台件颗片秒元]|[mkMGT]?(?:W|V|Hz|s)\b))")
_PHRASE = re.compile(
    r"(?i:\b(?:CPU|GPU|SIMD|AVX2?|AVX-512|x86|RISC-V|ARM) *(?:原生|向量|扩展)?指令(?:集)?)|"
    r"(?:处理器|向量|机器)指令集|指令序列(?=[（(](?:Ruby|字节码|译码))")
_TIMES = {"article:modified_time", "og:updated_time", "last-modified", "datemodified"}
_MONITOR = {"h1", "span", "p", "li", "h2", "h3", "blockquote", "figcaption"}
_CALENDAR = re.compile(
    r'<iframe src="https://img\.ithome\.com/app/calendar/event_card\.html\?id=[1-9][0-9]{0,9}" frameborder="no">')
_PLAYER = re.compile(
    r'<iframe src="https://player\.bilibili\.com/player\.html\?bvid=BV[0-9A-Za-z]{10}&amp;autoplay=0&amp;page=1" '
    r'class="ithome_video bilibili" frameborder="no" width="100%" allowfullscreen="true">')


def _collapse(value):
    return " ".join(value.split())


def _visible(value):
    """Derive a safe explanation. The literal page text remains in the local record."""
    if not isinstance(value, str) or not value or model.CONTROL.search(value):
        raise ValueError("non-text passage")
    text = _THRESHOLD.sub(lambda m: m["term"] + ("大于" if m["op"] in "＞>" else "小于"), value)
    # Exempt only the grammatical CPU noun phrase while checking the remaining
    # text. Do not turn this into a general exception for imperative language.
    screened = _PHRASE.sub("技术术语", text)
    if (worker._unsafe(screened) or desk_index._hold({"title": "", "text": screened})
            or article._GATE.search(text) or _EDIT.search(text)):
        raise ValueError("passage requires local review")
    return text


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.titles = []
        self.stamps = []
        self.paragraphs = []
        self.depth = 0
        self.bodies = 0
        self.target = None
        self.data = []
        self.outside = []
        self.block = None
        self.inner = None
        self.expected = None
        self.commerce = 0
        self.media = []
        self.wrapper = None
        self.document = None

    def feed(self, document):
        if self.document is not None:
            raise ValueError("expected one complete document")
        self.document = document
        self.lines = array("I", [0])
        self.lines.extend(m.end() for m in re.finditer("\n", document))
        super().feed(document)

    def isolated_frame(self):
        """Accept only a literal empty embed occupying one whole paragraph."""
        if self.target != "p" or self.inner or self.depth != 1 or not self.wrapper:
            return False
        # parse() feeds one complete document. Check lexical adjacency as well
        # as tag names so comments, fallback copy and extra children stay held.
        end, attrs = self.wrapper
        line, col = self.getpos()
        if end != (line, col):
            return False
        opening = self.get_starttag_text()
        if not self.document.startswith(opening + "</iframe></p>", self.lines[line - 1] + col):
            return False
        if attrs.get("style") != "text-align: center;" or not re.fullmatch("[0-9a-f]{4}", attrs.get("data-vmark") or ""):
            return False
        if set(attrs) == {"style","data-vmark"} and _PLAYER.fullmatch(opening):
            self.media.append("player")
        elif (set(attrs) == {"style","data-vmark","class"}
              and attrs["class"] == "j_iframe_show ithome-content-placeholder"
              and _CALENDAR.fullmatch(opening)):
            self.media.append("calendar")
        else:
            return False
        return True

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if len(a) != len(attrs) and (self.depth or tag in {"h1", "span", "link", "div"}):
            raise ValueError("duplicate attribute")
        if self.block:
            if tag == self.block:
                raise ValueError("ambiguous markup")
            return
        if tag in _FORBIDDEN:
            if (self.depth or self.target) and not (tag == "iframe" and self.isolated_frame()):
                raise ValueError("active article content")
            if tag not in article._VOID:
                self.block = tag
            return
        if tag == "link" and "canonical" in (a.get("rel") or "").lower().split():
            self.urls.append(a.get("href"))
        if tag == "meta" and any((a.get(k) or "").lower() in _TIMES for k in ("property", "itemprop", "name")):
            raise ValueError("modification time requires review")
        start = a.get("id") == "paragraph"
        if start:
            if tag != "div" or self.bodies:
                raise ValueError("ambiguous article root")
            self.bodies += 1
            self.depth = 1
        elif tag == "div" and self.depth:
            self.depth += 1
        stamp = a.get("id") == "pubtime_baidu"
        if stamp and tag != "span":
            raise ValueError("ambiguous timestamp")
        ad = tag == "p" and self.depth and a.get("class") == "ad-tips"
        credit = tag == "div" and self.depth > 1 and a.get("class") == "tougao-user"
        if self.depth or self.target or stamp or tag == "h1":
            if ("hidden" in a or (a.get("aria-hidden") or "").lower() == "true"
                    or _HIDDEN.search(a.get("style") or "")
                    or (not ad and article._NOISE.search(a.get("class") or ""))):
                raise ValueError("hidden or mixed article")
        offer = (self.depth and not self.target and tag == "a" and
                 re.fullmatch(r"https://u\.jd\.com/[0-9A-Za-z_-]{1,80}", a.get("href") or ""))
        if tag in ("p", "h2", "h3") and self.target in ("li", "blockquote") and not self.inner and not ad:
            self.data.append(" ")
            self.inner = tag
        elif tag == "h1" or stamp or credit or offer or (self.depth and tag in _MONITOR - {"span", "h1"}):
            if self.target:
                raise ValueError("nested article block")
            self.target = tag
            self.data = []
            self.wrapper = None
            if tag == "p" and self.depth == 1 and "\n" not in self.get_starttag_text():
                line, col = self.getpos()
                self.wrapper = (line, col + len(self.get_starttag_text())), a
            self.expected = "广告声明" if ad else ("感谢" if credit else None)
        elif self.target and tag == "br":
            self.data.append(" ")

    def handle_endtag(self, tag):
        if self.block:
            if tag == self.block:
                self.block = None
            return
        if tag == self.inner:
            self.inner = None
            self.data.append(" ")
            return
        if tag == "div" and self.depth:
            self.depth -= 1
            if not self.depth and self.target:
                raise ValueError("open block at end of article")
        if self.target != tag:
            return
        if self.inner:
            raise ValueError("open nested paragraph")
        value = _collapse("".join(self.data))
        if self.expected and not value.startswith(self.expected):
            raise ValueError("unexpected credit or disclosure")
        self.target = None
        if tag == "a":
            if not value.startswith("京东") or not value.endswith("直达链接"):
                raise ValueError("unverified commerce block")
            self.commerce += 1
        elif tag == "span":
            self.stamps.append(value)
        elif tag == "h1":
            self.titles.append(value)
        elif value:
            self.paragraphs.append(value)

    def handle_data(self, data):
        if self.block:
            return
        if self.target:
            self.data.append(data)
        elif self.depth and _collapse(data):
            self.outside.append(data)


def parse(body, row):
    """Verify identity and parse visible paragraphs. Never mutate the original title row."""
    if type(body) is not bytes or not 1 <= len(body) <= 4_000_000:
        raise ValueError("article size")
    if not URL.fullmatch(row["url"]) or row["origin"] != "report":
        raise ValueError("unsupported article")
    page = _Page()
    page.feed(body.decode("utf-8-sig"))
    page.close()
    if (page.bodies != 1 or page.depth or page.target or page.block or page.outside
            or page.urls != [row["url"]] or len(page.titles) != 1 or len(page.stamps) != 1
            or not page.paragraphs):
        raise ValueError("unconfirmed article layout")
    if _collapse(row["title"]) != page.titles[0]:
        raise ValueError("mismatched title")
    when = datetime.strptime(page.stamps[0], "%Y/%m/%d %H:%M:%S").replace(tzinfo=_CLOCK)
    # The feed may include fractional seconds. Rounding across a second is not allowed.
    published = model.parse_time(row["published"])
    if row["basis"] != "explicit" or when != published.replace(microsecond=0):
        raise ValueError("mismatched publication second")
    if article._GATE.search(page.titles[0]) or desk_index._hold(dict(row, text="")):
        raise ValueError("held title")
    raw = page.paragraphs
    if any(_EDIT.search(s) or article._GATE.search(s) for s in raw):
        raise ValueError("amendment or access notice")
    # Preserve the raw extraction hash even when a courtesy credit or a trailing
    # related-story title is excluded. Do not label this extract a full transcript.
    end = len(raw)
    while end and re.fullmatch(r"《[^《》]{4,200}》[。]?", raw[end-1]):
        end -= 1
    rows = []
    for i, value in enumerate(raw[:end], 1):
        if _OMIT.search(value):
            continue
        text = _visible(value)
        rows.append(dict(n=i, text=text, normalized=text != value, sha256=sha256(value.encode()).hexdigest()))
    if sum(len(r["text"]) for r in rows) < 40:
        raise ValueError("no substantive text")
    result = dict(raw_sha256=sha256(body).hexdigest(), extraction_sha256=ledger.fingerprint(raw),
                printed=when.isoformat(), paragraphs=rows, omitted=len(raw)-len(rows),
                kind="article_extract", commerce_omitted=page.commerce,
                normalized=sum(r["normalized"] for r in rows))
    if page.media:
        result["embeds_omitted"] = page.media
    return result
