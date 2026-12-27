"""Inspect an offline bundle of public SMZDM deal pages. Local research leads only."""
import argparse
from collections import defaultdict
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from unicodedata import normalize

from .files import decode
from .model import parse_time

CN = timezone(timedelta(hours=8))
URL = re.compile(r"https://www\.smzdm\.com/p/[1-9][0-9]{0,14}/")
AMOUNT = r"([0-9]{1,7}(?:\.[0-9]{1,2})?)"
MARKETS = {"拼多多": "pdd", "抖音商城": "douyin", "京东": "jd", "淘宝": "taobao", "天猫": "tmall"}
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
HEADER, STEPS = "detail-product-header", "detail-buy-steps"


class InvalidLead(ValueError):
    """Only static reason codes may cross the reporting boundary."""


def require(ok, reason):
    if not ok:
        raise InvalidLead(reason)


def only(values, reason):
    require(len(values) == 1, reason)
    return values[0]


def fen(value):
    require(type(value) in (str, int) and re.fullmatch(AMOUNT, str(value)), "invalid_amount")
    whole, _, fraction = str(value).partition(".")
    result = int(whole) * 100 + int(fraction.ljust(2, "0"))
    require(result > 0, "invalid_amount")
    return result


def clean(text):
    return " ".join(normalize("NFKC", text).split())


class Page(HTMLParser):
    """Only collect scoped public text nodes and the primary structured metadata."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.fields = defaultdict(list)

    def handle_starttag(self, tag, attrs):
        require(len(self.stack) < 128, "html_depth")
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        scope, hidden = self.stack[-1][1:3] if self.stack else ("", False)
        hidden = (hidden or "hidden" in a or a.get("aria-hidden") == "true"
                  or tag in {"noscript", "style", "template", "svg", "iframe"}
                  or bool(re.search(r"display:none|visibility:hidden", re.sub(r"\s", "", a.get("style") or "").lower())))
        keys = []
        if not hidden:
            if tag == "meta" and a.get("name") in ("weibo:webpage:create_at", "weibo:webpage:update_at"):
                self.fields[a["name"]].append(a.get("content"))
            if tag == "link" and a.get("rel") == "canonical":
                self.fields["canonical"].append(a.get("href"))
            if tag == "script":
                if a.get("type") == "application/ld+json" and a.get("data-hid") == "haojia-detail-jsonld":
                    keys.append("graph")
                else:
                    hidden = True
            for root in (HEADER, STEPS, "baoliao-block"):
                if root in classes:
                    scope = root
                    keys.append(root)
            if scope in (HEADER, STEPS):
                keys.extend(k for k in classes if k.startswith(scope+"__"))
            if scope == "baoliao-block" and tag == "p" and a.get("itemprop") == "description":
                keys.append("body")
            if keys or scope or tag in ("link", "meta"):
                require(len(attrs) == len(a), "duplicate_attribute")
        if tag not in VOID:
            self.stack.append((tag, scope, hidden, keys, []))

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, -1, -1):
            if self.stack[i][0] == tag:
                _, _, _, keys, parts = self.stack[i]
                require(not any(e[3] for e in self.stack[i+1:]), "unclosed_field")
                del self.stack[i:]
                for key in keys:
                    value = "".join(parts)
                    self.fields[key].append(value if key == "graph" else clean(value))
                return

    def handle_data(self, data):
        if self.stack and not self.stack[-1][2]:
            for entry in self.stack:
                if entry[3]:
                    entry[4].append(data)

    def get(self, key):
        return only(self.fields[key], "missing_or_duplicate_field")


def article_time(value):
    """Return a lower bound and source precision without inventing an exact second."""
    require(isinstance(value, str), "missing_time")
    require(re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T", value), "incomplete_time")
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        return parse_time(value[:16]+":00"+value[16:]), "minute"
    return parse_time(value), "second"


def timestamps(page, article, end, flags):
    times = {}
    for key, field, meta in (("published", "datePublished", "create_at"),
                             ("modified", "dateModified", "update_at")):
        raw = article.get(field)
        instant, precision = article_time(raw)
        times[key] = instant
        times[key+"_source"] = raw
        times[key+"_day_cn"] = instant.astimezone(CN).date().isoformat()
        times[key+"_precision"] = precision
        values = page.fields["weibo:webpage:"+meta]
        if not values:
            times[meta] = None
            flags.add("missing_"+meta)
            continue
        stamp = only(values, "duplicate_time")
        require(re.fullmatch(r"[0-9-]{10} [0-9:]{8} [+-][0-9]{4}", stamp), "invalid_metadata_time")
        exact = parse_time(stamp[:10]+"T"+stamp[11:19]+stamp[20:23]+":"+stamp[23:])
        require(exact <= end, "future_metadata")
        times[meta] = exact.astimezone(CN).isoformat()
        if instant != (exact.replace(second=0) if precision == "minute" else exact):
            flags.add("conflicting_"+meta)
    published, modified = times.pop("published"), times.pop("modified")
    require(published <= modified <= end, "article_clock")
    header = page.get(HEADER+"__time")
    times["header_month_day"] = header if re.fullmatch("[0-9]{2}-[0-9]{2}", header) else None
    times["header_matches"] = [key for key, t in (("published", published), ("modified", modified))
                               if t.astimezone(CN).strftime("%m-%d") == header]
    if not times["header_matches"]:
        flags.add("header_date_unconfirmed")
    return times


def product_spec(title):
    # Emit a limited hardware vocabulary, never an arbitrary title or an identifier from a link.
    models = {re.sub(r"[- ]", "", model) for model in re.findall(
        r"(?<![A-Z0-9])(?:SN|VE|VD|DW|RTX|RX|GTX|EX|KC|NM|P)[ -]?[0-9]{2,5}"
        r"(?: ?(?:XTX|XT|TI|X))?(?![A-Z0-9])", title.upper())}
    sizes = re.findall(r"(?<![A-Z0-9.])([1-9][0-9]{0,3})\s*([GT])B(?:\s*[×X*]\s*([1-9][0-9]?))?", title.upper())
    totals = {(int(n)*int(count or 1), unit) for n, unit, count in sizes}
    require(len(models) <= 1 and len(totals) <= 1 and sum(bool(x[2]) for x in sizes) <= 1
            and not re.search(r"多款|任选|多规格|[0-9]\s*[/或]\s*[0-9]|[0-9]\s*[×*]\s*[0-9]+[GT]B", title, re.I),
            "mixed_variants")
    total, unit = next(iter(totals), (None, None))
    units = next((int(n) for _, _, n in sizes if n), None)
    return dict(model_hint=next(iter(models), None), capacity_total=total,
                capacity_each=total//units if units else None,
                capacity_unit=unit+"B" if unit else None, units_in_pack=units)


def amounts(page, offer, body, flags):
    require(offer.get("priceCurrency") == "CNY" and page.get(HEADER+"__price-unit") == "元", "currency")

    def read(pattern, text, optional=False):
        values = re.findall(pattern, text)
        if optional and not values:
            return None
        return fen(only(values, "ambiguous_amount"))

    prices = dict(structured=fen(offer["price"]), header=fen(page.get(HEADER+"__price-num")),
                  step=read("^实付"+AMOUNT+"元$", page.get(STEPS+"__pay-text")),
                  body=read("实付(?:低至)?"+AMOUNT+"元", body))
    if len(set(prices.values())) != 1:
        flags.add("price_conflict")
    base = read("售价"+AMOUNT+"元", body, True)
    rules = "满"+AMOUNT+"元?(?:减|-)"+AMOUNT+"元"
    body_rules = re.findall(rules, body)
    body_coupon = read("券"+AMOUNT+"元", body, True)
    step_coupon = threshold = body_threshold = None
    if body_rules:
        require(body_coupon is None, "ambiguous_coupon")
        body_threshold, body_coupon = map(fen, only(body_rules, "ambiguous_coupon"))
    links = page.fields[STEPS+"__link-text"]
    labels = page.fields[STEPS+"__label"]
    require(labels == (["领券"] if links else [])+["加购", "下单"] and
            page.fields[STEPS+"__num"] == [str(i+1) for i in range(len(labels))], "step_order")
    if links:
        text = only(links, "ambiguous_coupon")
        match = re.fullmatch(rules+"券?", text)
        if match:
            threshold, step_coupon = map(fen, match.groups())
        else:
            step_coupon = read("券"+AMOUNT+"元?$", text)
            flags.add("threshold_unknown")
            if not text.endswith("元"):
                flags.add("coupon_unit_inferred")
    if (body_coupon and step_coupon != body_coupon) or (body_threshold and threshold != body_threshold):
        flags.add("coupon_conflict")
    if base is None:
        flags.add("base_unknown")
    elif threshold and base < threshold:
        flags.add("below_threshold")
    if step_coupon and base and step_coupon >= base:
        flags.add("invalid_reduction")
    if base and base-(step_coupon or 0) != prices["step"]:
        flags.add("calculation_conflict")
    return dict(reads_fen=prices, base_fen=base, step_coupon_fen=step_coupon, body_coupon_fen=body_coupon,
                step_threshold_fen=threshold, body_threshold_fen=body_threshold,
                after_step_coupon_fen=base-step_coupon if base and step_coupon else None,
                after_body_coupon_fen=base-body_coupon if base and body_coupon else None)


def inspect_page(raw, url, end, cutoff):
    page = Page()
    page.feed(raw.decode("utf-8-sig"))
    page.close()
    require(not any(x[3] for x in page.stack), "unclosed_field")
    metadata = decode(page.get("graph"))
    require(metadata.get("@context") == "https://schema.org", "invalid_context")
    graph = metadata["@graph"]
    require(isinstance(graph, list) and all(isinstance(x, dict) for x in graph), "invalid_graph")
    product, article = [only([x for x in graph if x.get("@type") == kind], "ambiguous_graph")
                        for kind in ("Product", "Article")]
    offer = product["offers"]
    require(isinstance(offer, dict) and offer["@type"] == "Offer", "ambiguous_offer")
    require(URL.fullmatch(url) and offer["url"] == article["mainEntityOfPage"]["@id"]
            == page.get("canonical") == url, "url_conflict")
    flags = set()
    times = timestamps(page, article, end, flags)
    times["published_on_cutoff_day"] = times["published_day_cn"] == cutoff.astimezone(CN).date().isoformat()
    if "conflicting_create_at" in flags:
        times["published_on_cutoff_day"] = None
    valid = offer.get("priceValidUntil")
    if valid is not None:
        if article_time(valid)[0] <= cutoff:
            flags.add("structured_price_expired")
    else:
        flags.add("unknown_price_horizon")
    title = clean(product["name"])
    require(title and page.get(HEADER+"__title") == page.get(STEPS+"__jiagou-title") == title
            and clean(article["headline"]) in (title, title+" 好价爆料"), "title_conflict")
    spec = product_spec(title)
    body = page.get("body")
    blocks = [b for b in page.fields["baoliao-block"] if b]
    require(only(blocks, "ambiguous_body").replace(" ", "") == "爆料原文"+body.replace(" ", ""), "body_scope")
    header, steps = page.get(HEADER), page.get(STEPS)
    require(page.get(STEPS+"__title") == "购买步骤" and page.get(STEPS+"__jiagou-unit") == "1件"
            and re.findall(r"下单([0-9一二两三四五六七八九十]+)件", body) in (["1"], ["一"]), "order_quantity")
    market = page.get(HEADER+"__shop-name")
    require(market in MARKETS and market == offer["seller"]["name"]
            and {name for name in MARKETS if name in body} == {market}, "market_conflict")
    context = header+" "+steps+" "+body
    if spec["model_hint"] is None:
        flags.add("unrecognized_model")
    if re.search(r"多款|多规格|任选|搭配购买|凑单|拍[二两三四五六七八九0-9]+件", body):
        flags.add("ambiguous_order")
    body_spec = product_spec(body)
    for key in ("model_hint", "capacity_total", "capacity_unit", "units_in_pack"):
        if body_spec[key] is not None and body_spec[key] != spec[key]:
            flags.add("body_spec_conflict")
    if any(k in x for x in (product, offer) for k in ("sku", "productID", "mpn")):
        flags.add("unverified_identifiers")
    require(not re.search(r"https?://|@|(?:^|\D)1[3-9][0-9]{9}(?![0-9])|密码|验证码|收货地址|"
                          r"cookie|token|订单号|[<>]|[\u202a-\u202e\u2066-\u2069]", title+" "+body, re.I),
            "unsafe_content")
    require(not re.search(r"美元|日元|美金|USD|JPY|\$|[0-9]元起|[0-9]元至", context, re.I), "ambiguous_price")
    rules = (
        ("member", "会员"), ("v3", r"V3(?![0-9])"), ("coupon", "券"), ("subsidy", "补贴"),
        ("limited", "限时"), ("group", "团购|拼单|成团|人团|拼团"), ("new_customer", "新客|新人|首单"),
        ("payment", "支付立减|银行卡"), ("trade_in", "换新"), ("presale", "预售|尾款|定金"))
    sources = {key: [code for code, pattern in rules if re.search(pattern, value, re.I)]
               for key, value in (("header", header), ("steps", steps), ("body", body))}
    conditions = sorted(set().union(*sources.values()))
    if offer.get("availability") != "https://schema.org/InStock":
        flags.add("structured_stock_unconfirmed")
    if re.search(r"售罄|抢光|售完|无货|缺货|已下架|库存不足|不可购买|已过期|已结束|已失效", context):
        flags.add("unavailable")
    prices = amounts(page, offer, body, flags)
    if "coupon" in conditions and prices["step_coupon_fen"] is None:
        flags.add("coupon_steps_missing")
    return dict(article_url=url, times=times, structured_price_until=valid, platform=MARKETS[market],
                product=spec, order_units=1, conditions=conditions, condition_sources=sources,
                flags=sorted(flags), **prices)


def load(path, limit=2_000_000):
    require(not path.is_symlink() and path.is_file(), "missing_file")
    with path.open("rb") as fp:
        data = fp.read(limit+1)
    require(0 < len(data) <= limit, "file_size")
    return data


def digest(raw):
    return sha256(raw).hexdigest()


def audit(folder, cutoff):
    """Bind receipts by digest, without following arbitrary filenames or redirect URLs."""
    stop = parse_time(cutoff)
    require(folder.is_dir() and not folder.is_symlink(), "invalid_directory")
    integrity = load(folder/"integrity.json")
    meta = decode(integrity)
    available = parse_time(meta["available"])
    require(available < stop, "bundle_not_available")
    hashes = meta["files"]
    manifest = load(folder/"requests.json")
    require(digest(manifest) == hashes["requests.json"], "receipt_digest")
    requests = decode(manifest)
    require(isinstance(requests, list) and all(isinstance(x, dict) for x in requests), "invalid_receipts")
    items = sorted((k for k in hashes if re.fullmatch(r"item-[1-9][0-9]{0,3}", k)), key=lambda k: int(k[5:]))
    require(0 < len(items) <= 128, "item_count")
    require(all(isinstance(hashes[k], str) and re.fullmatch("[a-f0-9]{64}", hashes[k]) for k in items),
            "invalid_digest")
    require(len(set(hashes[k] for k in items)) == len(items), "duplicate_page")
    pages = [r for r in requests if r.get("url") != "https://www.smzdm.com/robots.txt"]
    require(len(pages) == len(items) and len({r["url"] for r in pages}) == len(items), "receipt_coverage")
    rows = []
    for name in items:
        row = dict(file=name, scope="local_lead_only", approved=False, stock="unknown", item_id=None,
                   sku_id=None, shop=None, delivered_total_fen=None, status="blocked")
        rows.append(row)
        try:
            receipt = only([r for r in pages if r.get("sha256") == hashes[name]], "receipt_binding")
            code = receipt["http"]
            require(type(code) is int and 100 <= code <= 599, "http_code")
            row["http"] = code
            require(code == 200 and receipt["status"] == "ok" and receipt["mime"] == "text/html", "http_failure")
            require(bool(receipt.get("start") and receipt.get("end") and receipt.get("server_date")), "missing_clock")
            start, end = parse_time(receipt["start"]), parse_time(receipt["end"])
            require(start <= end <= available, "capture_clock")
            server = parsedate_to_datetime(receipt["server_date"])
            require(server and server.tzinfo and start-timedelta(seconds=1) <= server <= end+timedelta(seconds=1),
                    "server_clock")
            row.update(requested_at=start.isoformat(), received_at=end.isoformat(), server_date=server.isoformat())
            raw = load(folder/name)
            row["page_sha256"] = digest(raw)
            require(row["page_sha256"] == hashes[name], "page_digest")
            row.update(inspect_page(raw, receipt["url"], end, stop))
            row["status"] = "review" if row["flags"] else "lead"
        except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError,
                OSError, RecursionError, AssertionError) as exc:
            row["flags"] = [str(exc) if isinstance(exc, InvalidLead) else "invalid_record"]
    return dict(schema="deal-leads-v1", cutoff=stop.isoformat(), cutoff_day_cn=stop.astimezone(CN).date().isoformat(),
                available_at=available.isoformat(), integrity_sha256=digest(integrity),
                requests_sha256=digest(manifest), rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args()
    try:
        result = audit(args.folder, args.cutoff)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError):
        parser.error("invalid, incomplete or late evidence bundle")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
