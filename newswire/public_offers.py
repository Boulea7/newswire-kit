"""Offline, fail-closed reader for saved Fenxiang comparison tables."""
import argparse
import gzip
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://compare.fenxianglife.com"
CST = timezone(timedelta(hours=8))
PRODUCT = r"/p/[a-z0-9_-]{1,149}\.html"
CLOCK = r"([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2})"
LIMIT = 3_200_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def one(items, name):
    require(len(items) == 1, f"missing or duplicate {name}")
    return items[0]


def fen(value):
    m = re.fullmatch(r"[¥￥]([1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2}|0)(?:\.([0-9]{1,2}))?", value)
    require(m, "invalid displayed price")
    amount = int(m[1].replace(",", "")) * 100 + int((m[2] or "").ljust(2, "0"))
    require(amount > 0, "zero price")
    return amount


@dataclass
class Node:
    tag: str
    classes: list = field(default_factory=list)
    attr: str = ""
    children: list = field(default_factory=list)

    def find(self, tag, cls=None):
        found = []
        for node in self.children:
            if isinstance(node, Node):
                if node.tag == tag and (not cls or cls in node.classes):
                    found.append(node)
                found.extend(node.find(tag, cls))
        return found

    def text(self, direct=False):
        parts = [x if isinstance(x, str) else "" if direct else x.text() for x in self.children]
        return " ".join(" ".join(parts).split())


class Reader(HTMLParser):
    """Keep only public text and two whitelisted attributes."""
    void = set("area base br col embed hr img input link meta param source track wbr".split())
    skip = set("script style template noscript button form textarea select iframe svg".split())

    def __init__(self):
        super().__init__()
        self.root = Node("root")
        self.stack = [self.root]
        self.ignore = []

    def handle_starttag(self, tag, attrs):
        if tag in self.void:
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        product = tag == "a" and "tbl-n" in classes
        if (self.ignore or tag in self.skip or "c-act" in classes
                or "hidden" in attrs and not {"more-rows", "spec-panel"}.intersection(classes)
                or tag == "a" and not product):
            self.ignore.append(tag)
            return
        require(len(self.stack) < 100, "excessive nesting")
        attr = ""
        if product:
            attr = attrs.get("href") or ""
            require(re.fullmatch(PRODUCT, attr), "invalid product path")
        if tag == "tr":
            attr = attrs.get("data-price") or ""
        node = Node(tag, classes, attr)
        self.stack[-1].children.append(node)
        self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in self.void:
            return
        if self.ignore:
            require(self.ignore.pop() == tag, "unbalanced excluded markup")
        else:
            require(len(self.stack) > 1 and self.stack.pop().tag == tag, "unbalanced markup")

    def handle_data(self, data):
        if not self.ignore and data.strip():
            self.stack[-1].children.append(data.strip())

    def parse(self, html):
        self.feed(html)
        self.close()
        require(len(self.stack) == 1 and not self.ignore, "truncated page")
        return self.root


def rows(table, headers):
    head = one(table.find("thead"), "table header")
    require([n.text() for n in head.find("th")] == headers, "changed table header")
    result = [r for body in table.find("tbody") for r in body.find("tr")]
    require(result and len(result) + 1 == len(table.find("tr")), "invalid table rows")
    return result


def category(root):
    index = {}
    for table in root.find("table", "cmp-table"):
        for row in rows(table, ["型号与平台", "当前最低", "历史最低", "报价数"]):
            cells = row.find("td")
            require(len(cells) == 4 and "price" in cells[1].classes, "invalid index columns")
            link = one(cells[0].find("a", "tbl-n"), "product link")
            price = fen(cells[1].text())
            require(str(price) == row.attr, "index price disagrees with data-price")
            require(link.text() and BASE + link.attr not in index, "missing or duplicate index model")
            index[BASE + link.attr] = (link.text(), price)
    require(index, "empty category")
    return index


def update_day(value, clock):
    require(re.fullmatch(r"[0-9]{2}/[0-9]{2}", value), "invalid update day")
    for days in range(8):
        day = clock.date() - timedelta(days=days)
        if day.strftime("%m/%d") == value:
            return day
    raise ValueError("future, impossible or older than seven days")


def offer(row, variant, clock, received):
    cells = row.find("td")
    require(len(cells) == 3 and all(c in n.classes for c, n in
            zip(("c-shop", "c-price", "c-upd"), cells)), "invalid offer columns")
    shop, amount, updated = cells
    divs = shop.find("div")
    label = divs[0].text(direct=True) if divs else ""
    match = re.fullmatch(r"(京东|淘宝|天猫|拼多多|抖音)(自营店|第三方店铺|官方店|旗舰店|专营店|专卖店)", label)
    require(match or label in {"", "未知", "第三方店铺", "平台未知"}, "unsupported store label")
    day = update_day(updated.text(), clock)
    age = (received.date() - day).days
    risks = ["condition_unknown", "seller_unknown", "coupon_unverified", "stock_unknown"]
    if not match:
        risks.append("platform_unknown")
    if "/" in variant or "／" in variant:
        risks.append("merged_variants")
    if variant == "默认":
        risks.append("packaging_unknown")
    if age >= 3:
        risks.append("past_refresh_window" if age <= 7 else "expired_at_receipt")
    if day != received.date():
        risks.append("previous_day_or_older")
    if re.search(r"补贴|满|VIP|淘金币|券", shop.text()):
        risks.append("promotion_conditions")
    return dict(variant=variant, platform=match[1] if match else None, shop_label=label or None,
                shop_type=match[2] if match else label or None, seller=None, condition=None,
                price_fen=fen(amount.text()), stock="unknown", delivered_total_fen=None,
                updated_on=day.isoformat(), age_days=age, risks=risks)


def detail(root, clock, received):
    heading = one(root.find("h1"), "model").text()
    require(heading.endswith(" 价格"), "invalid model")
    primary = one(re.findall(r"首屏价格按主规格「([^」]+)」统计", root.text()), "primary variant")
    groups = {}
    offers = []
    for table in root.find("table", "offers"):
        caption = one(table.find("caption"), "caption").text()
        m = re.fullmatch(r"([^·]+) · 该规格共 ([1-9][0-9]*) 个在售报价(?:（券后价）|，按券后价由低到高展示最低的 ([1-9][0-9]*) 个)", caption)
        require(m, "invalid offer caption")
        variant = m[1].strip()
        require(variant and variant not in groups and variant not in {"-", "未知"}, "invalid variant")
        records = [offer(row, variant, clock, received)
                   for row in rows(table, ["平台 / 店铺", "券后价", "更新", "操作"])]
        require(len(records) == int(m[3] or m[2]) <= int(m[2]), "offer count mismatch")
        groups[variant] = dict(total=int(m[2]), shown=len(records),
                               min_fen=min(r["price_fen"] for r in records))
        offers.extend(records)
    require(primary in groups, "primary variant not found")
    return dict(model=heading[:-3], primary_variant=primary, variants=groups, offers=offers,
                primary_min_fen=groups[primary]["min_fen"], min_fen=min(r["price_fen"] for r in offers))


def read_page(path):
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
    url = meta["url"]
    require(re.fullmatch(re.escape(BASE) + r"/[cp]/[a-z0-9_-]{1,149}\.html", url), "invalid page URL")
    require(meta["status"] == 200, f"HTTP {meta['status']}")
    times = [datetime.fromisoformat(meta[k]) for k in ("start", "received", "available")]
    require(all(t.utcoffset() is not None for t in times) and times == sorted(times), "invalid capture timeline")
    received = times[1].astimezone(CST)
    with gzip.open(path) as stream:
        body = stream.read(LIMIT + 1)
    require(len(body) == meta["bytes"] <= LIMIT and hashlib.sha256(body).hexdigest() == meta["sha256"],
            "body size or sha256 mismatch")
    root = Reader().parse(body.decode("utf8"))
    is_index = url.startswith(BASE + "/c/")
    node = one(root.find("p", "hero-sub") if is_index else root.find("section", "source"), "data source")
    prefix = "截至 " if is_index else "本页数据更新于 "
    stamp = one(re.findall(prefix + CLOCK, node.text()), "page clock")
    clock = datetime.strptime(stamp, "%Y-%m-%d %H:%M").replace(tzinfo=CST)
    require(clock <= received, "future page clock")
    evidence = dict(url=url, sha256=meta["sha256"], observed_at=times[0].isoformat(),
                    received_at=times[1].isoformat(), available_at=times[2].isoformat(),
                    data_at=clock.isoformat(), attribution=f"据粉象比价监测，截至{clock.date()}（{url}）")
    return evidence, category(root) if is_index else detail(root, clock, received)


def check_variants(item, category_url):
    for variant in item["variants"]:
        if category_url.endswith("/neicun.html"):
            for part in variant.split(" / "):
                m = re.fullmatch(r"([1-9][0-9]*)GB(?:\(([1-9][0-9]*)GB[*×]([1-9][0-9]*)\))?(?: [黑白]色)?", part)
                require(m and (not m[2] or int(m[1]) == int(m[2]) * int(m[3])), "invalid memory variant")
            for row in item["offers"]:
                if row["variant"] == variant:
                    row["risks"].append("kit_origin_unverified")
        elif category_url.endswith("/gutai-yingpan.html"):
            require(re.fullmatch(r"[1-9][0-9]*[GT]B", variant), "invalid SSD variant")
        elif category_url.endswith("/xianka.html"):
            require(variant.casefold() in item["model"].casefold(), "GPU variant mismatch")


def report(folder):
    index, products, categories = {}, {}, []
    files = sorted(folder.glob("*.gz"))
    require({p.stem for p in files} == {p.stem for p in folder.glob("*.json")}, "unpaired snapshot")
    for path in files:
        evidence, data = read_page(path)
        url = evidence["url"]
        if url.startswith(BASE + "/c/"):
            categories.append(dict(**evidence, entries=len(data)))
            for key, (name, price) in data.items():
                require(key not in index, "ambiguous category match")
                index[key] = dict(url=url, model=name, price_fen=price)
        else:
            require(url not in products, "duplicate product")
            products[url] = dict(**evidence, **data)
    require(products, "no details")
    for url, item in products.items():
        entry = index.get(url)
        if entry is None:
            item["comparison"] = dict(status="missing")
            continue
        check_variants(item, entry["url"])
        if entry["model"] != item["model"]:
            status = "model_mismatch"
        elif len(item["variants"]) > 1:
            status = "consistent_with_primary" if entry["price_fen"] == item["primary_min_fen"] else "variant_uncertain"
        else:
            status = "match" if entry["price_fen"] == item["min_fen"] else "conflict"
        item["comparison"] = dict(**entry, status=status)
    return dict(price_basis="public_coupon_display_only", categories=categories, products=list(products.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="directory of paired .gz and .json snapshots")
    args = parser.parse_args()
    try:
        result = report(args.folder)
    except (ValueError, OSError, EOFError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
