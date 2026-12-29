"""Read a few saved GPU promotion articles. Never follow store URLs or infer a discount."""
import argparse
from collections import defaultdict, Counter
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from unicodedata import normalize
from urllib.parse import urlsplit

from .display_cards import instant, money, need, unique

SITES = {
    "diy.zol.com.cn": (r"/[0-9]{1,6}/[0-9]{1,12}\.html", "gb18030"),
    "diy.yesky.com": (r"/[0-9]{1,6}/[0-9]{1,12}\.shtml", "gb18030"),
    "finance.sina.com.cn": (r"/roll/[0-9-]{10}/doc-[a-z0-9]{8,32}\.shtml", "utf-8"),
}
PLACES = {"京东": "jd", "抖音": "dy", "淘宝": "tb", "天猫": "tm", "拼多多": "pdd"}
LINKS = {"v.douyin.com": "dy", "item.jd.com": "jd", "detail.tmall.com": "tm",
         "item.taobao.com": "tb", "mobile.yangkeduo.com": "pdd"}
HEAD = re.compile(r"(京东|抖音|天猫|淘宝|拼多多)(?:旗舰店|商城)")
SECTION = re.compile(r"限时抢购时间[: ]+(\d{1,2})\.(\d{1,2})\s*[-~至]\s*(\d{1,2})\.(\d{1,2})")
MODEL = re.compile(r"(?:RTX|RX)\s*[0-9]{4}\s*(?:TI|GRE|XT|D V2)?", re.I)
MODEL_LINE = re.compile(r"((?:RTX|RX)\s*\d{4}\s*(?:TI|GRE|XT|D V2)?)\s*"
                        r"([A-Z]{1,4}\d?\s+)?([\u4e00-\u9fff]{0,9})\s*"
                        r"(4|6|8|10|12|16|18|20|24|32|48)\s*GB?\s*([\u4e00-\u9fff]{0,9})", re.I)
AMOUNT = r"([1-9]\d{0,6}(?:\.\d{1,2})?)"
PRICE = re.compile(r"原价:\s*" + AMOUNT + r"元(?:,\s*券后:?\s*(?:[xX]{2,}|待定|" + AMOUNT + r"元))?")
LINK = re.compile(r"链接:\s*(https://[^ \t]+)")
MARKET = re.compile(r"京东|抖音|拼多多|天猫|淘宝|限时抢购时间|用券时间|旗舰店|商城")
MAX = 2_000_000


def tidy(s):
    return " ".join(normalize("NFKC", s).split())


class Body(HTMLParser):
    """Select visible article paragraphs only. Ignore script, image and navigation text."""
    def __init__(self, site):
        super().__init__()
        self.site = site
        self.blocks = []
        self.level = 0
        self.roots = 0
        self.p = None
        self.skip = None
        self.blocked = []
        self.date = []
        self.date_span = False
        self.title = []
        self.title_on = False

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in ("script", "style", "template", "noscript"):
            self.skip = tag
            return
        a = dict(attrs)
        cl = (a.get("class") or "").split()
        if tag == "title":
            self.title_on = True
        if tag == "span" and "date" in cl and self.site != "diy.zol.com.cn":
            self.date_span = True
        if tag == "meta" and a.get("property") == "article:published_time" and self.site == "diy.zol.com.cn":
            self.date.append(instant(a["content"]).date())
        if tag == "div":
            root = ((self.site == "diy.zol.com.cn" and a.get("itemprop") == "articleBody")
                    or (self.site == "diy.yesky.com" and "article_infor" in cl)
                    or (self.site == "finance.sina.com.cn" and a.get("id") == "artibody"))
            if root:
                self.roots += 1
            if root or self.level:
                self.level += 1
        if self.level and tag == "p":
            need(self.p is None, "nested paragraphs")
            self.p = []
        if self.level and ("hidden" in a or a.get("aria-hidden") == "true"
                           or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style") or "", re.I)):
            if self.p is not None:
                self.p.append("[hidden]")
            if tag == "div":
                self.blocked.append(self.level)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        if tag == "title":
            self.title_on = False
        if tag == "span":
            self.date_span = False
        if tag == "p" and self.p is not None:
            self.blocks.append(tidy("".join(self.p)) if not self.blocked else "[hidden]")
            self.p = None
        if self.level and tag == "div":
            if self.blocked and self.blocked[-1] == self.level:
                self.blocked.pop()
            self.level -= 1

    def handle_data(self, data):
        if self.skip:
            return
        if self.title_on:
            self.title.append(data)
        if self.date_span:
            m = re.fullmatch(r"(\d{4})[-年](\d{1,2})[-月](\d{1,2})日?\s+\d\d:\d\d(?::\d\d)?", tidy(data))
            if m:
                self.date.append(date(*map(int, m.groups())))
        if self.p is not None:
            self.p.append(data)


def terms(line, day):
    """Accept the same-year month.day notation only close to the article date."""
    m = SECTION.fullmatch(line)
    if not m:
        return None
    a, b, c, d = map(int, m.groups())
    try:
        start, end = date(day.year, a, b), date(day.year, c, d)
    except ValueError:
        return None
    if not (0 <= (end-start).days <= 31 and -14 <= (day-start).days <= 31):
        return None
    return start.isoformat(), end.isoformat()


def variant(line):
    m = MODEL_LINE.fullmatch(line)
    if not m or len(MODEL.findall(line)) != 1:
        return None
    suffix = ((m[2] or "").strip() + m[3] + m[5]).upper()
    if not suffix or re.search("多款|任选|可选|随机|联名款|赠|搭配|套装|起售|整机|[或与及]", suffix):
        return None
    return re.sub(r"\s+", "", m[1]).upper(), int(m[4]), suffix


def section_rows(blocks, published):
    platform, days = None, None
    rows, holds = [], Counter()
    for i, line in enumerate(blocks):
        head = HEAD.fullmatch(line)
        if head:
            platform, days = PLACES[head[1]], None
            continue
        if line.startswith("限时抢购时间"):
            days = terms(line, published)
            continue
        if MARKET.search(line) or line == "[hidden]":
            platform, days = None, None
        if not line.startswith("原价"):
            continue
        if not platform or not days:
            holds["no_scope"] += 1
            continue
        item = variant(blocks[i-1]) if i else None
        cost = PRICE.fullmatch(line)
        ref = LINK.fullmatch(blocks[i+1]) if i+1 < len(blocks) else None
        if not (item and cost and ref):
            holds["incomplete_or_mixed"] += 1
            continue
        target = urlsplit(ref[1])
        if (target.scheme != "https" or LINKS.get(target.netloc) != platform
                or not target.path.strip("/") or "\\" in ref[1] or "[hidden]" in ref[1]):
            holds["platform_conflict"] += 1
            continue
        gpu, capacity, suffix = item
        listed = money(cost[1])
        stated = money(cost[2]) if cost[2] else None
        if stated and stated > listed:
            holds["invalid_coupon"] += 1
            continue
        rows.append(dict(platform=platform, model=gpu, gb=capacity, edition=suffix,
                         starts=days[0], ends=days[1], list_fen=listed, advertised_after_fen=stated,
                         # HTML paragraph positions are 1-based. A short link never proves SKU or stock.
                         paragraphs=[i, i+1, i+2], checkout_fen=None, store_id=None))
    return rows, dict(holds)

def parse(raw, url, received, cutoff):
    route = urlsplit(url)
    need(route.scheme == "https" and route.netloc in SITES and not route.query and not route.fragment
         and url == "https://" + route.netloc + route.path, "public article required")
    pattern, encoding = SITES[route.netloc]
    need(re.fullmatch(pattern, route.path) and 0 < len(raw) <= MAX, "bad address or page size")
    when = instant(received)
    need(when < instant(cutoff), "late receipt")
    doc = Body(route.netloc)
    doc.feed(raw.decode(encoding))
    doc.close()
    need(doc.roots == 1 and doc.level == 0 and not doc.skip and doc.p is None and doc.blocks
         and len(doc.date) == 1 and doc.date[0] <= when.date(), "incomplete or undated article")
    title = tidy("".join(doc.title)).split("_")[0]
    need(title and len(title) < 256, "missing title")
    rows, holds = section_rows(doc.blocks, doc.date[0])
    return dict(site=route.netloc, day=doc.date[0].isoformat(), received=when.isoformat(),
                title_digest=sha256(title.encode()).hexdigest(), sha256=sha256(raw).hexdigest(),
                windowed_items=rows, holds=holds)


def review(pages):
    groups = defaultdict(list)
    for n, page in enumerate(pages):
        for row in page["windowed_items"]:
            key = tuple(row[k] for k in ("platform", "model", "gb", "edition", "starts", "ends"))
            groups[key].append((n, row))
    leads, conflicts = [], []
    for group in groups.values():
        refs = [dict(article=i, paragraphs=r["paragraphs"]) for i, r in group]
        if len({(r["list_fen"], r["advertised_after_fen"]) for _, r in group}) != 1:
            conflicts.append(refs)
            continue
        row = dict(group[0][1])
        del row["paragraphs"]
        row.update(refs=refs)
        leads.append(row)
    return dict(kind="promotion_review_only", verified_checkout=0, articles=len(pages),
                no_rows=[n for n, p in enumerate(pages) if not p["windowed_items"]],
                raw_rows=sum(map(len, groups.values())), conflicts=conflicts, leads=leads,
                holds=[p["holds"] for p in pages])


def read(manifest, cutoff):
    need(manifest.is_file() and not manifest.is_symlink() and manifest.stat().st_size < 80_000, "bad input")
    entries = json.loads(manifest.read_bytes(), object_pairs_hook=unique)
    need(type(entries) is list and 0 < len(entries) <= 30, "expected 1..30 articles")
    pages = []
    for i, x in enumerate(entries):
        need(type(x) is dict and set(x) == {"url", "received", "sha256"}, "unexpected manifest fields")
        path = manifest.parent / f"{i}.html"
        need(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= MAX, "bad article")
        raw = path.read_bytes()
        need(sha256(raw).hexdigest() == x["sha256"], "changed article")
        pages.append(parse(raw, x["url"], x["received"], cutoff))
    return pages


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("--cutoff", required=True)
    args = cli.parse_args()
    try:
        pages = read(args.manifest, args.cutoff)
        print(json.dumps(review(pages), ensure_ascii=False, separators=(",", ":")))
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        cli.error("invalid article, date or receipt — keep for manual review")


if __name__ == "__main__":
    main()
