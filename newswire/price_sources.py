"""Group public hardware-price leads offline. Never visit, echo, trust or price a link."""
import argparse
from collections import Counter, defaultdict
import json
import re
import sys
from urllib.parse import urlsplit

# These are reading queues, never network permissions or a claim of availability.
# Keep named reporting families together even when the curated sources have different hosts.
ROUTES = {
    "cdgpu.cn": (r"/market/(?:[a-z0-9-]+/)?", "cdgpu", "listed_or_rolling", "market_quotes"),
    "diannaobaojia.com": (r"/(?:p/[a-z0-9-]+\.html|news/)?", "diannaobaojia", "untaxed", "wholesale"),
    "baojia.xinde8.com": (r"/news/", "diannaobaojia", "reprint", "check_origin"),
    "compare.fenxianglife.com": (r"/[cp]/[a-z0-9_-]{1,149}\.html", "fenxiang", "display", "public_offers"),
    "rmperday.com": (r"/deals", "rmperday", "display", "display_cards"),
    "www.smzdm.com": (r"/p/[1-9][0-9]{0,14}/", "smzdm", "promotion", "deal_leads"),
    "rog.asus.com.cn": (r"/graphics-cards/graphics-cards/[a-z0-9-]+/[a-z0-9-]+/spec/", "asus",
                        "manufacturer", "brand_store"),
    "vramglass.com": (r"/(?:zh/)?(?:index)?", "vramglass", "asking", "check_venue"),
    "yjjy.club": (r"/gpu/?", "vramglass", "reprint", "check_origin"),
    "www.aistest.cn": (r"/.*", "aistest", "estimate", "skip_hardware_prices"),
    "gpuprice.cn": (r"/.*", "gpuprice", "compute_service", "skip_hardware_prices"),
    "shukaplanet.com": (r"/.*", "shukaplanet", "subscription", "skip_hardware_prices"),
    "tool.manmanbuy.com": (r"/(?:historylowest|m/history)\.aspx", "manmanbuy", "history_tool", "check_sku"),
    "www.chinaflashmarket.com": (r"/price/(?:ddr|ssd)channel", "cfm", "weekly_usd", "weekly_memory"),
}
DETAILS = {
    "item.jd.com": ("jd", r"/[1-9][0-9]{0,23}\.html", None),
    "item.m.jd.com": ("jd", r"/product/[1-9][0-9]{0,23}\.html", None),
    "item.taobao.com": ("taobao", r"/item\.htm", "id"),
    "detail.tmall.com": ("tmall", r"/item\.htm", "id"),
    "mobile.yangkeduo.com": ("pdd", r"/goods\.html", "goods_id"),
    "haohuo.jinritemai.com": ("douyin", r"/views/product/(?:detail|item2)", "id"),
}
UNKNOWN = ("unclassified", "unknown", "manual_scope")
INVALID = ("invalid", "unknown", "discard")


def classify(url):
    """Return family, possible basis and the next review. Do not normalize personal URLs."""
    if (not isinstance(url, str) or not re.fullmatch(r"https://[!-~]{1,4088}", url)
            or re.search(r"[\\#]|(?:^|/)\.\.?(?:/|$)", url)):
        return INVALID
    try:
        p = urlsplit(url)
    except ValueError:
        return INVALID
    if (not re.fullmatch(r"[a-z0-9.-]+", p.netloc) or "%" in p.path
            or "//" in p.path or p.netloc.startswith(".") or ".." in p.netloc or p.netloc.endswith(".")):
        return INVALID
    path = p.path or "/"
    if p.netloc in DETAILS:
        family, pattern, key = DETAILS[p.netloc]
        if re.fullmatch(pattern, path):
            if key and not re.fullmatch(key + r"=[1-9][0-9]{0,23}", p.query):
                return UNKNOWN
            if not key and p.query:
                return UNKNOWN
            return family, "product_lead", "inspect_visible_sku"
    if p.netloc == "www.jinyingpc.com":
        if path == "/index/pathway":
            return "jinying", "channel", "pathway"
        if path == "/index/gcard":
            return "jinying", "dealer", "dealer_table"
    rule = ROUTES.get(p.netloc)
    if rule and re.fullmatch(rule[0], path):
        return rule[1:]
    return UNKNOWN


def group(lines, counts_only=False):
    groups = defaultdict(list)
    counts = Counter()
    for i, value in enumerate(lines, 1):
        if i > 10000:
            raise ValueError("maximum 10000 public links")
        family, basis, review = classify(value)
        groups[family, basis, review].append(i)
        counts[basis] += 1
    result = []
    for (family, basis, review), items in sorted(groups.items()):
        rec = dict(family=family, possible_basis=basis, review=review, n=len(items))
        if not counts_only:
            rec["lines"] = items
        result.append(rec)
    leads = {k for k, b, _ in groups if b == "product_lead"}
    return dict(lines=sum(counts.values()), article_or_url_only=True, verified_checkouts=0,
                platforms_without_product_link=sorted({x[0] for x in DETAILS.values()} - leads),
                by_basis=dict(sorted(counts.items())), groups=result)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--counts-only", action="store_true", help="omit line numbers")
    arg = cli.parse_args(argv)
    try:
        rows = (line.rstrip("\n\r") for line in sys.stdin)
        data = group(rows, arg.counts_only)
    except (ValueError, UnicodeError):
        cli.error("use at most 10000 public links, UTF-8, one per line")
    print(json.dumps(data, separators=(",", ":")))


if __name__ == "__main__":
    main()
