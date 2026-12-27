"""Offline review of single-model ROG China specification page receipts."""

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement

HOST = "https://rog.asus.com.cn"
STORE = "https://www.asus.com.cn/store/goods/detail?productId="
# Bind each public product to its own store link. No prices are pinned here.
PRODUCTS = {
    "rog-strix-rtx5070-o12g-gaming": ("ROG-STRIX-RTX5070-O12G-GAMING", "5070", 12, "42246411799082"),
    "rog-strix-rtx5070ti-o16g-gaming": ("ROG-STRIX-RTX5070TI-O16G-GAMING", "5070 Ti", 16, "42246178600605"),
    "rog-astral-rtx5080-o16g-gaming": ("ROG ASTRAL 夜神 RTX5080 O16G GAMING", "5080", 16, "42243237024628"),
}
PAGES = {
    f"{HOST}/graphics-cards/graphics-cards/{slug.split('-rtx')[0]}/{slug}/spec/": item
    for slug, item in PRODUCTS.items()
}


class Rejected(ValueError):
    pass


def check(condition, reason):
    if not condition:
        raise Rejected(reason)


class Page(HTMLParser):
    """Retain markup for field scoping. Never run scripts or infer computed CSS."""

    VOID = set("area base br col embed hr img input link meta param source track wbr".split())
    SKIP = {"script", "style", "noscript", "template", "iframe", "svg"}

    def __init__(self):
        super().__init__()
        self.root = Element("document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        css = re.sub(r"\s+", "", attrs.get("style") or "").lower()
        skip = (tag in self.SKIP or "hidden" in attrs or "inert" in attrs
                or (attrs.get("aria-hidden") or "").lower() == "true"
                or re.search(r"(?:display:none|visibility:hidden|opacity:0(?:;|$))", css))
        if skip:
            node = Element(tag)
        else:
            node = SubElement(self.stack[-1], tag, attrs)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data.strip():
            SubElement(self.stack[-1], "text").text = data


def content(node):
    return " ".join("".join(node.itertext()).split())


def has_class(node, prefix):
    return any(c.startswith(prefix + "__") for c in (node.get("class") or "").split())


def fields(root, prefix):
    return [node for node in root.iter() if has_class(node, prefix)]


def one(items, label):
    items = list(items)
    check(len(items) == 1, f"missing or ambiguous {label}")
    return items[0]


def extract(url, body):
    check(url in PAGES, "unsupported product URL")
    model, gpu, gb, pid = PAGES[url]
    parser = Page()
    parser.feed(body.decode("utf-8"))
    parser.close()
    root = parser.root
    links = [a.get("href") for a in root.iter("link") if a.get("rel") == "canonical"]
    check(links == [url], "canonical mismatch")
    bar = one((e for e in root.iter() if e.get("id") == "productTabBarContainer"), "product bar")
    product = one(fields(bar, "ProductTabBar__productName"), "model link")
    check(product.get("href") == url.removesuffix("spec/"), "model URL mismatch")
    check(content(one(root.iter("h1"), "title")) == model
          and content(one(product.iter("h1"), "product heading")) == model, "model mismatch")
    names = [content(n) for n in fields(root, "ProductSpecSingle__specProductName") if content(n)]
    check(names == [model], "specification model mismatch")
    rows = fields(root, "ProductSpecSingle__productSpecItemRow")
    for key, expected in (("显示核心", f"NVIDIA® GeForce RTX™ {gpu}"), ("显存大小", f"{gb}GB GDDR7")):
        row = one((r for r in rows if any(content(h) == key for h in r.iter("h2"))), key)
        value = one(fields(row, "ProductSpecSingle__descriptionItemValue"), key)
        check(content(value) == expected, f"{key} mismatch")

    check(not re.search(r"会员|登录|专享|券|满[0-9减]|补贴|预售|定金|起价|限时|限购|到手|以旧换新|预约|秒杀|抢购|分期"
                        r"|售罄|缺货|无货|限量|学生|教育价|认证|搭售|套装|加购|返现|立减|优惠|限地区",
                        content(bar)), "conditional price or availability")
    buy = one(fields(bar, "ProductTabBar__productTabBarBuyNow"), "buy panel")
    store_links = [a for a in bar.iter("a") if "productId=" in (a.get("href") or "")]
    link = one(store_links, "store link")
    check(link in buy.iter("a") and link.get("href") == STORE + pid
          and content(link) == "立即购买", "store productId mismatch")
    panels = fields(bar, "ProductTabBar__productBuyPrice")
    check(panels and len(fields(buy, "ProductTabBar__productBuyPrice")) == 1, "missing purchase price")
    amounts = set()
    for panel in panels:
        label = one(fields(panel, "ProductTabBar__productStartingAt"), "estore label")
        value = one(fields(panel, "ProductTabBar__productMoney"), "estore value")
        check(content(label) == "ASUS estore 价格"
              and content(panel).replace(" ", "") == "ASUSestore价格" + content(value).replace(" ", ""),
              "unexpected price label or condition")
        match = re.fullmatch(r"[￥¥]\s*([1-9][0-9]{0,7}(?:\.[0-9]{1,2})?)", content(value))
        check(match, "invalid CNY price")
        amounts.add(Decimal(match[1]))
    check(len(amounts) == 1
          and len(re.findall("[￥¥]", content(bar))) == len(panels)
          and len(fields(bar, "ProductTabBar__productMoney")) == len(panels),
          "conflicting price fields")
    return {
        "kind": "brand_reference_html", "url": url, "model": model,
        "gpu": f"RTX {gpu}", "vram": f"{gb}GB GDDR7", "productId": pid, "store_url": STORE + pid,
        "price_cny": format(amounts.pop(), ".2f"), "price_fields": len(panels),
        "no_price_class": has_class(bar, "ProductTabBar__noPrice"),
        "rendered": None, "stock": None, "membership_required": None, "checkout_price_cny": None,
    }


def instant(value):
    try:
        result = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise Rejected("invalid timestamp") from None
    check(result.tzinfo is not None, "timestamp missing timezone")
    return result


def read(folder, name):
    path = folder / name
    check(not path.is_symlink() and path.is_file(), f"missing or invalid {name}")
    return path.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    values = dict(pairs)
    check(len(values) == len(pairs), "duplicate receipt key")
    return values


def review(folder, cutoff):
    manifest = json.loads(read(folder, "integrity.json"), object_pairs_hook=unique_object)
    available = instant(manifest["available"])
    check(available <= instant(cutoff) and available <= datetime.now(timezone.utc),
          "receipt unavailable by cutoff or in future")
    files = manifest["files"]
    raw = read(folder, "requests.json")
    check(digest(raw) == files.get("requests.json"), "request digest mismatch")
    requests = json.loads(raw, object_pairs_hook=unique_object)
    check(isinstance(requests, list) and requests, "empty request log")
    observations, failures, notices = [], [], []
    seen = set()
    previous = None
    index = 0
    for i, entry in enumerate(requests):
        start, end = instant(entry.get("start")), instant(entry.get("end"))
        check(start <= end <= available and (previous is None or previous <= start),
              "request chronology mismatch")
        previous = end
        url = entry["url"]
        status = entry["http"]
        check(type(status) is int and 100 <= status <= 599, "invalid HTTP status")
        if i == 0 and url == HOST + "/robots.txt" and status == 404:
            notices.append("robots.txt HTTP 404")
            continue
        check(url in PAGES and url not in seen, "unsupported or duplicate product URL")
        seen.add(url)
        if status != 200:
            failures.append({"url": url, "reason": f"HTTP {status}"})
            continue
        name = f"{index}.html"
        index += 1
        try:
            check(entry.get("status") == "ok" and entry.get("mime") == "text/html", "invalid response")
            server = parsedate_to_datetime(entry["server_date"])
            check(server.tzinfo is not None and format_datetime(server, usegmt=True) == entry["server_date"]
                  and start.replace(microsecond=0) <= server <= end, "server clock mismatch")
            body = read(folder, name)
            check(digest(body) == entry.get("sha256") == files.get(name), "page digest mismatch")
            result = extract(url, body)
            result.update(observed_at=entry["end"], sha256=entry["sha256"], file=name)
            observations.append(result)
        except Rejected as exc:
            failures.append({"url": url, "reason": str(exc)})
        except (ValueError, TypeError, KeyError, OSError, OverflowError):
            failures.append({"url": url, "reason": "invalid page or response metadata"})
    check(seen and set(files) == {"requests.json", *(f"{n}.html" for n in range(index))},
          "receipt file set mismatch")
    return {"available": manifest["available"], "cutoff": cutoff, "observations": observations,
            "failures": failures, "notices": notices}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="local receipt directory")
    parser.add_argument("--cutoff", required=True, help="ISO 8601 timestamp with UTC offset")
    args = parser.parse_args()
    try:
        result = review(args.folder, args.cutoff)
    except Rejected as exc:
        result = {"observations": [], "failures": [{"reason": str(exc)}]}
    except (ValueError, TypeError, AttributeError, KeyError, OSError, OverflowError):
        result = {"observations": [], "failures": [{"reason": "invalid receipt"}]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
