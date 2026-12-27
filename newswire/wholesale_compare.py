"""Audit previously collected wholesale API responses. This CLI never fetches or writes data."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
import zlib

from . import files, wholesale as w
from .ledger import compact
from .model import parse_time
from .quotes import clean

HASH = re.compile(r"[0-9a-f]{64}")
KNOWN = set(w.FIELDS) | {"cat_name", "pct"}
CURRENCY = re.compile(r"外币|美金|美元|港[元币]|台湾币|台币|日本円|日元|欧元|[€£$]|USD|EUR|JPY|HKD|TWD|GBP")
TAX = re.compile(r"税|含票|带票|开票|发票|增票|专票|票点|TAX|VAT")
SALE = re.compile(r"尾货|清[仓货库退]|甩卖|促销|特价|秒杀|包销|团购|捆绑|搭配购|订货|预订|调货|"
                  r"订购|返利|冲量|限量|补差|优惠|加价|降价处理|直降|福利|返厂|CLEARANCE|LIQUIDATION")
WARRANTY = re.compile(r"(?:\d+|[一二三四五六七八九十半])(?:年|个月)(?:质保|保修|保换|保)?|"
                      r"保\d+年|保修|店保|质保|无保|换保|联保|过保|保换|保固|WARRANTY")
JUNK = re.compile(r"(?:0+|NA|N/A|NONE|NULL|TEST\d*|SAMPLE|TBD|未知|缺失|无|测试\d*|占位|暂无|待定|其他|示例|[\W_]+)")
EXTRA_HOLD = {
    "currency": "currency_review", "currency_code": "currency_review", "currency_symbol": "currency_review",
    "tax": "tax_review", "invoice": "tax_review", "tax_included": "tax_review",
    "warranty": "warranty_review", "condition": "condition_review", "discount": "special_sale",
    "stock": "stock_review", "seller": "seller_review", "price_unit": "unit_review",
}


def digest(body):
    return sha256(body).hexdigest()


def legacy(folder):
    """Verify only API logs and their payloads. No inferred seal, no mtime, no CSV."""
    checksums = w.read_raw(folder / "SHA256SUMS", 128_000)
    hashes = {}
    for line in checksums.decode("utf-8").splitlines():
        checksum, name = line.split("  ", 1)
        w.check(name not in hashes and HASH.fullmatch(checksum), "invalid legacy manifest")
        hashes[name] = checksum

    def checked(name):
        data = w.read_raw(folder / name)
        w.check(digest(data) == hashes[name], "legacy archive checksum mismatch")
        return data

    entries = {}
    last = None
    for label in ("api", "details"):
        if label == "details" and label + ".jsonl" not in hashes:
            continue
        rows = checked(label + ".jsonl").decode("utf-8").splitlines()
        w.check(1 <= len(rows) <= 54, "invalid log length")
        for line in rows:
            r = files.decode(line)
            name = r["file"]
            w.check(re.fullmatch(label + r"-[a-z0-9-]{1,48}\.gz", name), "unexpected response path")
            path = r["url"].removeprefix(w.ORIGIN)
            w.check(r["url"] == w.ORIGIN + path and r["status"] == 200, "wrong host or failed request")
            start, end = parse_time(r["start_utc"]), parse_time(r["received_utc"])
            w.check((last is None or last <= start) and start <= end <= w.now(), "invalid receipt order")
            last = end
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = decoder.decompress(checked(name), w.LIMIT + 1)
            w.check(decoder.eof and not decoder.unused_data and len(raw) == r["size"] <= w.LIMIT
                    and digest(raw) == r["sha256"], "legacy body checksum mismatch")
            if path == w.ROBOTS:
                continue
            w.check(path not in entries, "duplicate endpoint")
            entries[path] = raw, end
    w.check(w.META in entries, "no API metadata")
    # The parser needs an upper bound on observations. Legacy logs have no availability receipt.
    snapshot = w.assemble(entries, max(t for _, t in entries.values()))
    snapshot["available_at"] = None
    snapshot["archive_sha256"] = digest(checksums)
    snapshot["format"] = "legacy_api"
    return snapshot, entries


def native(folder, until):
    snapshot = w.replay(folder, until)
    raw = w.read_raw(folder / "receipt.json", 64_000)
    w.check(digest(raw) == snapshot["receipt_sha256"], "receipt changed")
    entries = {}
    for i, r in enumerate(files.decode(raw)["requests"]):
        body = w.read_raw(folder / f"{i:02d}.raw")
        w.check(digest(body) == r["sha256"], "response changed")
        entries[r["url"].removeprefix(w.ORIGIN)] = body, parse_time(r["observed_at"])
    snapshot["format"] = "newswire_receipt"
    return snapshot, entries


def flags(q, raw):
    reasons = set()
    if q["exclude"]:
        reasons.add(q["exclude"])
    if any(JUNK.fullmatch(clean(q[k])) for k in ("name", "brand", "spec")):
        reasons.add("placeholder")
    text = "".join(clean(q[k]).replace(" ", "") for k in ("name", "brand", "spec", "note"))
    for pattern, reason in [(SALE, "special_sale"), (CURRENCY, "currency_review"), (TAX, "tax_review")]:
        if pattern.search(text):
            reasons.add(reason)
    for field in set(raw) - KNOWN:
        reasons.add(EXTRA_HOLD.get(field.lower(), "unknown_field"))
    return sorted(reasons)


def load(folder, until=None):
    if (folder / "receipt.json").is_file():
        snap, entries = native(folder, until)
    else:
        w.check(until is None, "legacy API log has no available_at; use retrospective mode without --until")
        snap, entries = legacy(folder)
    snap.pop("mode", None)
    snap["last_observed_at"] = max(t for _, t in entries.values()).isoformat()
    duplicate = Counter()
    for path, (body, observed) in entries.items():
        if path == w.ROBOTS:
            continue
        payload = files.decode(body.decode("utf-8-sig"))
        w.check(set(payload) == {"ok", "data"}, "unexpected API response fields")
        data = payload["data"]
        if path == w.META:
            w.check(set(data) <= {"date", "updated_at", "total", "up", "down", "flat",
                                  "cats", "top_up", "top_down"}, "unexpected metadata terms")
            w.check(all(set(x) <= {"id", "name", "n", "up", "down", "min", "max"} for x in data["cats"]),
                    "unexpected category terms")
            continue
        if path.startswith("/api.php?action=item&"):
            w.check(set(data) <= KNOWN | {"date", "updated_at", "market", "history"},
                    "unexpected history terms")
            w.check(all(set(x) == {"d", "p"} for x in data["history"]), "unexpected point terms")
            continue
        w.check(set(data) == {"total", "page", "size", "has_more", "date", "list"},
                "unexpected page terms")
        for raw in data["list"]:
            q = snap["items"][raw["id"]]
            q.update(list_url=w.ORIGIN + path, seen=observed.isoformat(), reported_prior=raw["prev"],
                     flags=flags(q, raw))
            q["model_key"] = tuple(re.sub(r"[\s._()\[\]/-]", "", clean(q[k]))
                                   for k in ("cat", "brand", "name", "spec"))
            duplicate[q["model_key"]] += 1
    for q in snap["items"].values():
        if duplicate[q.pop("model_key")] > 1 and "possible_alias" not in q["flags"]:
            q["flags"].append("duplicate_model")
        if q.get("detail_sha256"):
            q["detail_seen"] = entries[w.item_path(q["id"])][1].isoformat()
    return snap


def anchor(snapshot, folder):
    """Check a sealed, priced-only HTML index. It cannot attest to API-only fields."""
    proof = w.read_raw(folder / "integrity.json", 16_000)
    meta = files.decode(proof)
    data = w.read_raw(folder / "prices.json")
    w.check(meta["files"] == {"prices.json": digest(data)}, "index checksum mismatch")
    available = parse_time(meta["available"])
    index = files.decode(data)
    w.check(index["type"] == "index" and not index["errors"] and
            available.astimezone(w.CN).date().isoformat() == snapshot["date"]
            and available < parse_time(snapshot["observed_at"]), "wrong index date or chronology")
    pages = {p["url"]: p for p in index["pages"]}
    w.check(len(pages) == len(index["pages"]) == len(w.CATEGORIES), "incomplete index")
    covered, mismatches = set(), []
    for r in index["rows"]:
        cat = r["category"]
        page = pages[f"{w.ORIGIN}/c/{cat}.html"]
        w.check(cat in w.CATEGORIES and page["http"] == 200 and page["received"] == r["seen"]
                and r["digest"] == page["digest"] and HASH.fullmatch(page["digest"])
                and parse_time(page["start"]) <= parse_time(r["seen"]) <= available
                and r["day"] == snapshot["date"] and type(r["price"]) is int and r["price"] > 0,
                "invalid index row or page")
        key = r["url"].removeprefix(w.ORIGIN + "/p/").removesuffix(".html")
        w.check(w.PRODUCT.fullmatch(key) and key.startswith(cat + "-") and key not in covered
                and r["url"] == f"{w.ORIGIN}/p/{key}.html", "unexpected or repeated index ID")
        covered.add(key)
        q = snapshot["items"].get(key)
        if not q or (q["name"], q["spec"], q["channel_cny"]) != (r["model"], r["spec"], r["price"]):
            mismatches.append(key)
        else:
            q["anchor"] = dict(seen=r["seen"], sha256=page["digest"])
    unanchored = 0
    for q in snapshot["items"].values():
        if q["channel_cny"] is not None and "anchor" not in q:
            q["flags"].append("index_unconfirmed")
            unanchored += 1
    snapshot["index"] = dict(available_at=meta["available"], receipt_sha256=digest(proof),
                             priced=len(covered), matches=len(covered) - len(mismatches),
                             disputed=mismatches, unanchored_priced=unanchored)


def source(snapshot):
    return {k: v for k, v in snapshot.items() if k not in {"items", "notice", "basis", "currency"}}


def coverage(snapshot):
    counts = {}
    for cat in w.CATEGORIES:
        items = [q for q in snapshot["items"].values() if q["cat"] == cat]
        counts[cat] = dict(ids=len(items), priced=sum(q["channel_cny"] is not None for q in items),
                           eligible=sum(not q["flags"] for q in items),
                           first_hold=Counter(q["flags"][0] for q in items if q["flags"]))
    return counts


def citation(q):
    if not q:
        return None
    return {k: q[k] for k in ("channel_cny", "brand", "name", "spec", "note", "ask", "seen", "sha256",
                             "list_url", "anchor", "flags", "reported_prior", "detail_sha256", "detail_seen")
            if k in q}


def classify(a, b, days, prior_day):
    if a is None or b is None:
        return ("missing_previous" if a is None else "missing_current"), []
    changed = [f for f in w.IDENTITY if clean(a[f]) != clean(b[f])]
    if a["channel_cny"] is None or b["channel_cny"] is None:
        if a["channel_cny"] is None and b["channel_cny"] is None:
            return "no_quote_both", changed
        return ("quote_restored" if not a["channel_cny"] else "quote_lost"), changed
    holds = set(a["flags"] + b["flags"])
    for priority in ("currency_review", "tax_review", "special_sale", "condition_review",
                     "warranty_review", "placeholder", "possible_alias", "duplicate_model"):
        if priority in holds:
            return priority, changed
    if changed:
        left, right = (clean(" ".join(q[f] for f in w.IDENTITY)) for q in (a, b))
        if WARRANTY.findall(left) != WARRANTY.findall(right):
            return "warranty_changed", changed
        if "name" in changed:
            return "model_changed", changed
        return changed[0] + "_changed", changed
    if holds:
        return sorted(holds)[0], changed
    if days == 1 and b["reported_prior"] != a["channel_cny"]:
        return "prior_unconfirmed", changed
    history = dict(b.get("points", []))
    if prior_day in history and history[prior_day] != a["channel_cny"]:
        return "history_disagrees", changed
    change = b["channel_cny"] - a["channel_cny"]
    return ("up" if change > 0 else "down" if change < 0 else "flat"), changed


def examples(details, limit):
    """At most one move per category first. Never fill the panel with unchanged quotes."""
    candidates = sorted((v for v in details.values() if v.get("delta") and v.get("status") in ("up", "down")),
                        key=lambda v: (-abs(v["delta"]), v["id"]))
    chosen, seen = [], set()
    for move in candidates:
        if move["cat"] not in seen:
            seen.add(move["cat"])
            chosen.append(move)
    ranked = (chosen + [v for v in candidates if v not in chosen])[:limit]
    # Keep source hashes on the full record. A short handoff can re-open that ID on demand.
    return [dict(id=r["id"], cat=r["cat"], name=r["after"]["name"], spec=r["after"]["spec"],
                 url=r["url"], before=r["before"]["channel_cny"], after=r["after"]["channel_cny"],
                 delta=r["delta"], delta_1d=r["delta_1d"], seen=[r["before"]["seen"], r["after"]["seen"]])
            for r in ranked]


def retrospective(snap):
    """Only the selected item histories. Never promote a previous point to a prior receipt."""
    result = {}
    for q in snap["items"].values():
        if q["flags"] or len(q.get("points", [])) < 2:
            continue
        (before, old), (after, current) = q["points"][-2:]
        days = (date.fromisoformat(after) - date.fromisoformat(before)).days
        result[q["id"]] = dict(id=q["id"], cat=q["cat"], name=q["name"], before_date=before,
                              after_date=after, before=old, after=current, days=days,
                              delta=current - old, delta_1d=current - old if days == 1 else None,
                              url=q["url"], seen=q["detail_seen"], sha256=q["detail_sha256"])
    return result


def compare(a, b, *, expected=None, full=False, limit=4):
    """Two endpoints per product. No use of source arrows as a substitute for either endpoint."""
    days = (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days
    w.check(0 <= limit <= 8, "select 0 to 8 examples")
    w.check(a["basis"] == b["basis"] == "wholesale_ex_tax"
            and a["currency"] == b["currency"] == "CNY", "mixed units or tax basis")
    oldest_end = parse_time(a["available_at"] or a["last_observed_at"])
    reason = None
    if expected and expected != b["date"]:
        reason = "expected_date_missing"
    elif days < 0:
        reason = "date_regressed"
    elif days == 0:
        def same(snap):
            return {k: (q["sha256"], q["channel_cny"]) for k, q in snap["items"].items()}
        reason = ("same_batch" if a["meta_sha256"] == b["meta_sha256"] and same(a) == same(b)
                  else "same_date_revision")
    elif b["lag_days"]:
        reason = "stale_current"
    elif a["lag_days"] and not a.get("index"):
        reason = "stale_baseline_without_index"
    elif oldest_end >= parse_time(b["observed_at"]):
        reason = "overlapping_observations"
    evidence = ("retrospective" if not (a["available_at"] and b["available_at"]) else "two_receipts")
    old, new = a["items"], b["items"]
    counts = {c: dict(union=0, comparable=0, up=0, flat=0, down=0, held=Counter()) for c in w.CATEGORIES}
    details = {}
    for key in sorted(old.keys() | new.keys()):
        x, y = old.get(key), new.get(key)
        row = x or y
        label, changed = (reason, []) if reason else classify(x, y, days, a["date"])
        tally = counts[row["cat"]]
        tally["union"] += 1
        item = dict(status=label, id=key, cat=row["cat"], url=row["url"], changed=changed,
                    before=citation(x), after=citation(y))
        if label in ("up", "flat", "down"):
            tally[label] += 1
            tally["comparable"] += 1
            delta = y["channel_cny"] - x["channel_cny"]
            item.update(delta=delta, delta_1d=delta if days == 1 else None)
        else:
            tally["held"][label] += 1
        details[key] = item
    report = dict(status=reason or ("adjacent" if days == 1 else "multi_day"), evidence=evidence,
                  notice=w.NOTICE, days=days, previous=source(a), current=source(b),
                  coverage={"previous": coverage(a), "current": coverage(b)}, categories=counts,
                  examples=examples(details, limit))
    if full:
        report["items"] = details
    return report


def audit(snap, full=False):
    report = dict(status="single_batch", evidence="source_history_only", notice=w.NOTICE,
                  source=source(snap), coverage=coverage(snap), selected_history=retrospective(snap))
    if full:
        report["items"] = snap["items"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path, help="Earlier capture folder or legacy API archive")
    parser.add_argument("current", type=Path, nargs="?", help="Omit for a one-batch audit")
    parser.add_argument("--anchor", type=Path, help="Earlier dated prices.json and integrity.json directory")
    parser.add_argument("--until", help="Exclusive receipt cutoff, newswire receipts only")
    parser.add_argument("--expect-date", help="Require this source date in the current batch")
    parser.add_argument("--limit", type=int, default=4, help="0 to 8 examples, one per category first")
    parser.add_argument("--full", action="store_true", help="Include all IDs, refusal reasons and evidence")
    args = parser.parse_args(argv)
    try:
        until = parse_time(args.until) if args.until else None
        if args.expect_date:
            w.check(args.current is not None and date.fromisoformat(args.expect_date).isoformat() == args.expect_date,
                    "--expect-date requires two batches and YYYY-MM-DD")
        previous = load(args.previous, until)
        if args.anchor:
            anchor(previous, args.anchor)
        if args.current:
            current = load(args.current, until)
            result = compare(previous, current, expected=args.expect_date, full=args.full, limit=args.limit)
        else:
            result = audit(previous, args.full)
        result["until_exclusive"] = args.until
        print(compact(result))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError,
            zlib.error, RecursionError) as exc:
        print(compact(dict(status="rejected", error=str(exc)[:160], examples=[])))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
