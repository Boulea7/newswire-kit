"""Read anonymous, saved RM results offline. A display card is never a checkout quote."""
import argparse
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

CN = timezone(timedelta(hours=8))
BASE = "https://rmperday.com"
MAX = 3_000_000
PLATFORMS = {"tb": {"淘宝 / 天猫", "淘宝", "天猫"}, "jd": {"京东"}, "pdd": {"拼多多"}, "dy": {"抖音", "抖音商城"}}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
FIELDS = {"quote-card-price", "quote-card-title", "quote-details", "quote-source", "tag"}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def instant(s):
    t = datetime.fromisoformat(s)
    need(t.utcoffset() is not None, "missing time zone")
    return t.astimezone(CN)


def unique(pairs):
    d = dict(pairs)
    need(len(d) == len(pairs), "duplicate keys")
    return d


def money(s):
    need(type(s) in (int, Decimal, str) and re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", str(s)), "bad amount")
    cents = int(Decimal(s) * 100)
    need(0 < cents < 1_000_000_000, "display amount out of range")
    return cents


def tidy(text):
    return " ".join(text.split())


class Results(HTMLParser):
    """Bind visible text and embedded fields within the same card. Never evaluate scripts."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.row = None
        self.rows = []
        self.headers = []
        self.skip = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in ("script", "style", "template", "noscript"):
            need(self.row is None, "unexpected script in card")
            self.skip = tag
            return
        a = dict(attrs)
        classes = set(a.get("class", "").split()) if a.get("class") else set()
        if "quote-card" in classes:
            need(tag == "article" and self.row is None, "nested or unknown card")
            self.row = defaultdict(list)
        if self.row is None:
            return
        unique(attrs)
        need("hidden" not in a and a.get("aria-hidden") != "true" and not re.search(
            r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style") or "", re.I), "hidden card content")
        if "data-product" in a:
            need(a["data-product"] and len(a["data-product"]) <= 12000, "invalid payload")
            self.row["product"].append(a["data-product"])
        if "data-buy-link" in a:
            self.row["buy"].append((a.get("data-platform"), a.get("data-product-label"), a.get("href")))
        if tag not in VOID:
            need(len(self.stack) < 24 and len(classes & FIELDS) <= 1, "ambiguous markup")
            field = next(iter(classes & FIELDS), None)
            if field:
                self.row[field].append([])
            self.stack.append((tag, field))

    def handle_data(self, data):
        if self.skip:
            return
        text = tidy(data)
        if not text:
            return
        if self.row is None:
            if ("条报价线索" in text or "所选规格待确认" in text
                    or text in {"请先选择产品类型", "请先选择总容量"}
                    or re.fullmatch(r"\d+\s*条相关商品\s*·\s*待核价", text)
                    or re.fullmatch(r"相关商品\s*·\s*\d+\s*条待核对规格与价格", text)):
                self.headers.append(text)
            return
        for _, field in self.stack:
            if field:
                self.row[field][-1].append(text)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        if self.row is None or tag in VOID:
            return
        need(self.stack and self.stack[-1][0] == tag, "unbalanced card")
        self.stack.pop()
        if not self.stack:
            need(tag == "article", "unexpected end of card")
            self.rows.append(dict(self.row))
            self.row = None


def one(values, label):
    need(len(values) == 1, "missing or repeated " + label)
    return values[0]


def check_card(data, received, day):
    def parts(key):
        return one(data.get(key, []), key)

    raw = json.loads(parts("product"), object_pairs_hook=unique, parse_float=Decimal)
    need(isinstance(raw, dict) and set(raw) >= {"title", "platform", "shop", "spec", "url", "observed",
                                              "price", "stale", "ambiguous"}, "card schema")
    need(all(isinstance(raw[k], str) and len(raw[k]) <= 480 for k in
             ("title", "shop", "spec", "observed", "platform", "url")), "bad label")
    need(type(raw["ambiguous"]) is bool and type(raw["stale"]) is bool, "ambiguous flags")
    shop, title, spec = (tidy(raw[k]) for k in ("shop", "title", "spec"))
    platform = raw["platform"]
    need(title and platform in PLATFORMS, "missing title or platform")
    need(" ".join(parts("tag")) in PLATFORMS[platform], "platform mismatch")
    need(title == " ".join(parts("quote-card-title")), "title mismatch")
    slug, label, href = parts("buy")
    need(platform == slug and title == tidy(label or "") and href == raw["url"], "product link mismatch")
    need(re.fullmatch(r"/out/[A-Za-z0-9_-]{1,100}(?:\?source=deals)?", href), "unexpected link")
    details = parts("quote-details")
    source = " ".join(parts("quote-source"))
    label = "收录：" if source == "人工收录" else "采集："
    seller = one([s[3:] for s in details if s.startswith("店铺：")], "shop")
    need(seller == (shop or "平台未提供"), "visible store mismatch")
    times = [s for s in details if s.startswith(("采集：", "收录："))]
    need(times == [label + raw["observed"]], "visible time mismatch")
    stamp = datetime.strptime(raw["observed"], "%Y-%m-%d %H:%M").replace(tzinfo=CN)
    need(stamp.strftime("%Y-%m-%d %H:%M") == raw["observed"], "noncanonical timestamp")
    amount = money(raw["price"])
    price_text = " ".join(parts("quote-card-price"))
    visible = re.fullmatch(r"¥([0-9]{1,7}(?:\.[0-9]{1,2})?)\s*(.*)", price_text)
    reasons = []
    need(visible, "missing price")
    if money(visible[1]) != amount:
        # A manually indexed archive may show a different price from the card metadata.
        # Neither amount is usable. An inconsistent platform quote still fails closed.
        need(source == "人工收录", "visible price mismatch")
        reasons.append("conflicting_manual_price")
        amount = None
    if seller == "平台未提供":
        reasons.append("store_missing")
    if stamp > received:
        reasons.append("future")
    if stamp.date().isoformat() != day or received.date().isoformat() != day:
        reasons.append("different_day")
    if raw["ambiguous"]:
        reasons.append("multiple_options")
    if raw["stale"] or received - stamp > timedelta(hours=48) or any("待更新" in x for x in details):
        reasons.append("stale")
    if visible[2] != "展示价":
        reasons.append("price_type")
    if spec and not any(spec in s for s in details):
        reasons.append("variant_not_visible")
    if source != "平台采集":
        reasons.append("source_type")
    return dict(platform=platform, shop=shop, title=title, spec=spec, observed=stamp.isoformat(),
                link_fingerprint=hashlib.sha256(href.encode()).hexdigest(), price_fen=amount,
                title_parameters=[s for s in details if s.startswith("标题参数：")], hold=reasons,
                sku=None, inventory=None, checkout_fen=None)


def extract(body, url, received, available, cutoff):
    parsed = urlsplit(url)
    need(url.startswith(BASE + "/deals?") and parsed.path == "/deals" and parsed.query
         and not parsed.fragment and len(url) < 650, "not a public result page")
    a, b, stop = map(instant, (received, available, cutoff))
    need(a <= b < stop and stop - a <= timedelta(hours=24), "outside acquisition window")
    need(isinstance(body, bytes) and 0 < len(body) <= MAX, "bad page size")
    page = Results()
    page.feed(body.decode("utf-8"))
    page.close()
    need(page.row is None and not page.stack and not page.skip, "incomplete response")
    for prompt, why in (("请先选择产品类型", "category_required"), ("请先选择总容量", "capacity_required")):
        if prompt in page.headers:
            need(not page.rows and page.headers == [prompt], "mixed search states")
            return dict(url=url, received=a.isoformat(), available=b.isoformat(), cutoff=stop.isoformat(),
                        digest=hashlib.sha256(body).hexdigest(), reported_hits=None, page_cards=0,
                        not_shown=None, pending_spec=None, cards=[], hold=why)
    pending = [int(m[1]) for h in page.headers
               if (m := re.fullmatch(r"(\d+)\s*条相关商品\s*·\s*待核价", h))]
    if pending:
        detail = [int(m[1]) for h in page.headers
                  if (m := re.fullmatch(r"相关商品\s*·\s*(\d+)\s*条待核对规格与价格", h))]
        need(not page.rows and len(page.headers) == 2 and one(pending, "candidate heading") > 0
             and pending == detail, "inconsistent pending-only page")
        return dict(url=url, received=a.isoformat(), available=b.isoformat(), cutoff=stop.isoformat(),
                    digest=hashlib.sha256(body).hexdigest(), reported_hits=0, page_cards=0,
                    not_shown=0, pending_spec=pending[0], cards=[], hold="no_selected_prices")
    hits = one([int(m[1]) for h in page.headers if (m := re.fullmatch(r"([0-9]+)\s*条报价线索", h))], "hit count")
    held = [int(m[1]) for h in page.headers if (m := re.search(r"另有\s*([0-9]+)\s*条商品的所选规格待确认", h))]
    need(hits >= len(page.rows) and bool(page.rows) == bool(hits), "card count mismatch")
    rows = [check_card(r, a, stop.date().isoformat()) for r in page.rows]
    return dict(url=url, received=a.isoformat(), available=b.isoformat(), cutoff=stop.isoformat(),
                digest=hashlib.sha256(body).hexdigest(), reported_hits=hits, page_cards=len(rows),
                not_shown=hits-len(rows), pending_spec=one(held, "pending count") if held else None, cards=rows)


def report(pages):
    """Split repeated appearances from disagreements. No cross-store or SKU equivalence."""
    need(pages and len({p["cutoff"] for p in pages}) == 1, "mixed cutoffs")
    groups, links = defaultdict(list), defaultdict(set)
    for i, p in enumerate(pages):
        for j, card in enumerate(p["cards"]):
            key = tuple(card[k] for k in ("platform", "shop", "title", "spec"))
            groups[key].append((i, j, card))
            links[card["link_fingerprint"]].add(key)
    rows = []
    for group in groups.values():
        flags = set()
        for _, _, card in group:
            flags.update(card["hold"])
            if len(links[card["link_fingerprint"]]) > 1:
                flags.add("reused_link")
        if len({(r["price_fen"], r["observed"], r["link_fingerprint"]) for _, _, r in group}) != 1:
            flags.add("conflict")
        row = dict(group[0][-1], hold=sorted(flags), appearances=[[i, j] for i, j, _ in group])
        if "conflict" in flags:
            row["observations"] = [
                dict(ref=[i, j], price_fen=r["price_fen"], observed=r["observed"],
                     link_fingerprint=r["link_fingerprint"], hold=r["hold"])
                for i, j, r in group
            ]
        rows.append(row)
    return dict(kind="listing_leads_only", cards=sum(len(p["cards"]) for p in pages),
                distinct=len(rows), same_day_display=sum(not r["hold"] for r in rows), verified_checkout=0,
                exclusions=dict(Counter(f for r in rows for f in r["hold"])),
                pages=[{k:v for k,v in p.items() if k != "cards"} for p in pages], rows=rows)


def read_path(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        return f.read(MAX+1)


def read_manifest(manifest, cutoff):
    """Recheck bytes, query binding and clocks before joining an additional search run."""
    plan = json.loads(manifest.read_text(encoding="utf8"), object_pairs_hook=unique)
    need(plan["state"] == "complete" and len(plan["entries"]) == len(plan["queries"]), "incomplete run")
    pages = []
    last = None
    for i, entry in enumerate(plan["entries"]):
        name = f"{i:02d}.gz"
        path = manifest.parent / name
        need(entry["file"] == name and not path.is_symlink() and entry["status"] == 200, "unexpected local input")
        blob = read_path(path)
        need(0 < len(blob) <= MAX and hashlib.sha256(blob).hexdigest() == entry["sha256"], "page changed")
        start = instant(entry["start_utc"])
        finish = instant(entry["available"])
        need((last is None or last <= start) and start <= instant(entry["received_utc"]) <= finish
             < instant(cutoff), "receipt order")
        need(entry["query"] == plan["queries"][i], "changed query order")
        last = finish
        if i == 0:
            need(entry["url"] == BASE + "/robots.txt" and entry["query"] is None, "rules receipt required")
            continue
        query = entry["query"]
        need(isinstance(query, str) and query.strip(), "missing query")
        encoded = query if query.startswith("category=") else "kw=" + quote_plus(query)
        need(entry["url"] == BASE + "/deals?" + encoded, "wrong query URL")
        page = extract(blob, entry["url"], entry["received_utc"], entry["available"], cutoff)
        need(page["page_cards"] == entry["cards"], "different card count")
        pages.append(page)
    need(pages, "no result pages")
    return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Private, indexed receipt ledger beside 00.gz, 01.gz, ...")
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args()
    print(json.dumps(report(read_manifest(args.manifest, args.cutoff)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
