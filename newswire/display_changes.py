"""Compare two archived Fenxiang display samples. No requests or seller inferences."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from . import public_offers as po

SAFE = {"condition_unknown", "seller_unknown", "coupon_unverified", "stock_unknown", "kit_origin_unverified"}
PLAIN = re.compile(r"(?: (?:最低|已售 [\d.万+]+ 件|京东自营))*")


def _raw(folder):
    for path in sorted(folder.glob("*.gz")):
        meta = json.loads(path.with_suffix(".json").read_bytes())
        with gzip.open(path) as f:
            data = f.read(po.LIMIT + 1)
        digest = sha256(data).hexdigest()
        po.require(len(data) <= po.LIMIT and digest == meta["sha256"], "page changed")
        yield meta["url"], digest, po.Reader().parse(data.decode("utf-8"))


def _context(folder, report):
    # Preserve visible conditions and cross-check the platform on the primary index.
    pages = {p["url"]: p["sha256"] for k in ("products", "categories") for p in report[k]}
    tags, labels = {}, {}
    for url, digest, doc in _raw(folder):
        po.require(pages.pop(url, None) == digest, "unbound snapshot")
        if url.startswith(po.BASE + "/c/"):
            for table in doc.find("table", "cmp-table"):
                for body in table.find("tbody"):
                    for row in body.find("tr"):
                        link = po.one(row.find("a", "tbl-n"), "link")
                        tag = [s for s in row.find("span", "tag") if s.classes == ["tag"]]
                        tags[po.BASE + link.attr] = tag[0].text() if len(tag) == 1 else None
        else:
            labels[url] = [po.one(row.find("td", "c-shop"), "shop").text()
                           for t in doc.find("table", "offers") for b in t.find("tbody") for row in b.find("tr")]
    po.require(not pages, "missing snapshot")
    return tags, labels


def _date(value):
    return datetime.fromisoformat(value).astimezone(po.CST).date()


def sample(folder, day):
    report = po.report(folder)
    tags, labels = _context(folder, report)
    return group(report, day, tags, labels)


def group(report, day, tags, labels):
    pages = {p["url"]: p for p in report["categories"]}
    kept = defaultdict(list)
    details, audit = {}, []
    for item in report["products"]:
        url, cmp = item["url"], item["comparison"]
        page = pages.get(cmp.get("url"))
        errors = []
        if cmp["status"] not in ("match", "consistent_with_primary") or not page:
            errors.append("index_" + cmp["status"])
        if any(_date(p[k]) != day for p in (item, page) if p for k in ("received_at", "available_at", "data_at")):
            errors.append("wrong_day")
        if not tags.get(url) or not any(r["platform"] == tags[url] and r["variant"] == item["primary_variant"]
                and r["price_fen"] == item["primary_min_fen"] for r in item["offers"]):
            errors.append("primary_platform_disagrees")
        row_audit = []
        for n, (r, cell) in enumerate(zip(item["offers"], labels[url], strict=True)):
            hold = set(r["risks"]) - SAFE
            name = r["shop_label"] or ""
            if not name or not cell.startswith(name) or not PLAIN.fullmatch(cell[len(name):]):
                hold.add("unreviewed_badge")
            if r["updated_on"] != day.isoformat():
                hold.add("not_today")
            if not r["platform"] or not r["variant"] or type(r["price_fen"]) is not int or r["price_fen"] <= 0:
                hold.add("invalid")
            if errors or hold:
                row_audit.append(dict(row=n, reasons=sorted(hold) or ["page_held"]))
                continue
            key = (url, page["url"], item["model"], r["variant"], r["platform"])
            details[key] = dict(detail_sha256=item["sha256"], index_sha256=page["sha256"],
                                available=max((page["available_at"],item["available_at"]), key=datetime.fromisoformat),
                                total_for_variant=item["variants"][r["variant"]]["total"])
            kept[key].append((n, name, r["price_fen"]))
        audit.append(dict(url=url, page=errors, shown=len(item["offers"]), omitted=row_audit))
    return kept, details, audit


def _distribution(rows, proof):
    amounts = sorted(x[2] for x in rows)
    n = len(amounts)
    po.require(n > 0, "no display")
    return dict(**proof, count=n, rows=[x[0] for x in rows], labels=dict(Counter(x[1] for x in rows)),
                displayed_fen=amounts, low_fen=amounts[0], high_fen=amounts[-1],
                median_twice_fen=amounts[(n-1)//2] + amounts[n//2])


def compare(earlier, later, old_day, new_day):
    po.require(new_day - old_day == timedelta(days=1), "expected adjacent local days")
    a, b, held = earlier
    c, d, held2 = later
    pairs, unmatched = [], []
    for key in sorted(set(a) | set(c)):
        url, index, model, variant, platform = key
        identity = dict(url=url, category=index, model=model, variant=variant, platform=platform)
        if key not in a or key not in c:
            unmatched.append(dict(**identity, missing="before" if key not in a else "after"))
            continue
        before, after = _distribution(a[key], b[key]), _distribution(c[key], d[key])
        po.require(datetime.fromisoformat(before["available"]) < datetime.fromisoformat(after["available"]),
                   "inverted observations")
        old, new = (Counter((name, price) for _, name, price in r) for r in (a[key],c[key]))
        def diff(count):
            return [[k[0], k[1], v] for k, v in sorted(count.items())]
        change = after["low_fen"] - before["low_fen"]
        flags = [field for field in ("count","labels","total_for_variant") if before[field] != after[field]]
        if change < 0 and not (old - new):
            flags.append("new_low_with_all_old_values_present")
        if change > 0 and not (new - old):
            flags.append("old_low_absent_with_no_new_values")
        pairs.append(dict(**identity, before=before, after=after, delta_low_fen=change,
                          delta_median_twice_fen=after["median_twice_fen"] - before["median_twice_fen"],
                          fewer=diff(old-new), more=diff(new-old), flags=flags))
    return dict(days=[str(old_day),str(new_day)], basis="public_coupon_display_only", seller_comparison=False,
                checkout_verified=False, pairs=pairs, unmatched=unmatched, audit=[held,held2])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("before", type=Path)
    p.add_argument("after", type=Path)
    p.add_argument("--day", type=date.fromisoformat, required=True, help="second date in Shanghai")
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    previous = args.day - timedelta(days=1)
    result = compare(sample(args.before,previous), sample(args.after,args.day), previous,args.day)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
        f.write("\n")
    print(json.dumps(dict(paired=len(result["pairs"]), unmatched=len(result["unmatched"]),
                          seller_comparison=False, checkout_verified=False)))


if __name__ == "__main__":
    main()
