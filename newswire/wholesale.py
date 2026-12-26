"""One public wholesale source. A new observation is not necessarily a new quote."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
from hashlib import sha256
import http.client
from pathlib import Path
import re
import ssl
import time
from urllib.robotparser import RobotFileParser
import zlib

from . import fetch, files
from .ledger import compact
from .model import CONTROL, parse_time
from .quotes import CN, ORIGIN, SOLD, TERMS, USED, clean

HOST = "diannaobaojia.com"
CATEGORIES = ("gpu", "cpu", "ram", "ssd")
PRODUCT = re.compile(r"(?:gpu|cpu|ram|ssd)-[a-z0-9]{10}")
META = "/api.php?action=meta"
ROBOTS = "/robots.txt"
LIMIT = 2_000_000
NOTICE = "电脑报价网 · 人民币渠道参考价，未税，非最终售价。无零售库存、运费或成交凭证。"
IDENTITY = ("cat", "brand", "name", "spec", "note")
FIELDS = (*IDENTITY, "id", "price", "ask", "prev", "chg")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc)


def request(path):
    # A fixed target only. No generic query allowlist change, user URLs or redirects.
    check(path in (META, ROBOTS) or re.fullmatch(
        r"/api\.php\?action=list&cat=(gpu|cpu|ram|ssd)&size=200&page=([1-9]|10)", path)
        or (path.startswith("/api.php?action=item&id=")
            and PRODUCT.fullmatch(path.removeprefix("/api.php?action=item&id="))), "unexpected endpoint")
    budget = fetch._Budget(15)
    conn = fetch._Connection(HOST, 443, timeout=budget.remaining(), context=ssl.create_default_context())
    conn.budget = budget
    conn.proxy = fetch._proxy(HOST, frozenset({HOST}))
    if conn.proxy:
        conn.set_tunnel(HOST, 443, headers={"Host": HOST + ":443"})
    try:
        conn.request("GET", path, headers={"User-Agent": "newswire-kit/1.0", "Connection": "close",
                                          "Accept-Encoding": "gzip"})
        with conn.getresponse() as res:
            if res.status != 200:
                raise fetch.FetchError(f"HTTP {res.status}", res.status, fetch._retry(res.getheader("Retry-After")))
            return fetch._body(res, LIMIT, False, None, budget)[0]
    finally:
        conn.close()


def decode(raw):
    obj = files.decode(raw.decode("utf-8-sig"))
    check(isinstance(obj, dict) and obj.get("ok") is True and isinstance(obj.get("data"), dict),
          "API did not return data")
    return obj["data"]


def batch(meta, observed):
    updated = datetime.strptime(meta["updated_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN)
    check(updated.date().isoformat() == meta["date"] and updated <= observed, "invalid batch clock")
    sizes = {}
    for item in meta["cats"]:
        if item["id"] in CATEGORIES:
            check(item["id"] not in sizes and type(item["n"]) is int and 1 <= item["n"] <= 2000,
                  "duplicate or invalid category")
            sizes[item["id"]] = item["n"]
    check(set(sizes) == set(CATEGORIES), "missing category")
    return updated, sizes


def pages(sizes):
    for cat in CATEGORIES:
        for i in range(1, (sizes[cat] + 199) // 200 + 1):
            yield cat, i, f"/api.php?action=list&cat={cat}&size=200&page={i}"


def item_path(key):
    check(isinstance(key, str) and PRODUCT.fullmatch(key), "invalid product ID")
    return "/api.php?action=item&id=" + key


def row(raw, cat, digest):
    check(isinstance(raw, dict) and raw["cat"] == cat and isinstance(raw["id"], str)
          and raw["id"].startswith(cat + "-"),
          "category mismatch")
    item_path(raw["id"])
    for name in (*IDENTITY, "ask"):
        val = raw[name]
        check(isinstance(val, str) and len(val) <= 300 and not CONTROL.search(val), "invalid quote text")
    check(raw["name"].strip(), "missing model")
    price, prior, change = raw["price"], raw["prev"], raw["chg"]
    check(type(price) is int and 0 <= price < 10**8, "invalid price")
    text = clean(" ".join(raw[k] for k in (*IDENTITY, "ask")))
    reason = None
    if SOLD.search(text):
        reason = "unavailable"
    elif raw["ask"] or not price:
        reason = "inquiry" if raw["ask"] else "missing_price"
    elif USED.search(text) or re.search("拆|冲[全准]?新|充[全准]?新", text.replace(" ", "")):
        reason = "condition_review"
    elif TERMS.search(text) or raw["note"].strip():
        reason = "terms_review"
    elif not raw["spec"].strip() or not raw["brand"].strip():
        reason = "incomplete_model"
    elif not ((prior is None and change is None) or
              (type(prior) is int and prior > 0 and type(change) is int and price - prior == change)):
        reason = "change_conflict"
    amount = price if price and not raw["ask"] and not SOLD.search(text) else None
    return dict({k: raw[k] for k in (*IDENTITY, "id", "ask")}, channel_cny=amount, exclude=reason,
                stock="unknown", url=f"{ORIGIN}/p/{raw['id']}.html", sha256=digest)


def identity(r):
    return tuple(clean(r[k]) for k in IDENTITY)


def alias(r):
    # Flag likely aliases for review, never choose the cheaper ID or merge histories.
    cat, brand, name, spec, _ = identity(r)
    folded = re.sub(r"\s+", "", name)
    if cat == "SSD":
        folded = re.sub("SSD|联保", "", folded)
    return cat, brand, folded, spec


def series(detail, raw, meta):
    check(all(detail[k] == raw[k] for k in FIELDS) and detail["date"] == meta["date"]
          and detail["updated_at"] == meta["updated_at"], "item and list disagree")
    history = detail["history"]
    check(isinstance(history, list) and len(history) <= 30, "invalid history")
    points = []
    for h in history:
        d, price = h["d"], h["p"]
        check(date.fromisoformat(d).isoformat() == d and d < meta["date"] and
              (not points or points[-1][0] < d) and type(price) is int and price > 0,
              "invalid history point")
        points.append([d, price])
    if points:
        check(points[-1][1] == raw["prev"], "history and previous quote disagree")
    return points + [[meta["date"], raw["price"]]]


def assemble(entries, available):
    """Rebuild every figure from a map of endpoint to (body, observed_at)."""
    def get(key):
        body, seen = entries[key]
        check(start <= seen <= available, "inconsistent receipt times")
        return decode(body), sha256(body).hexdigest()

    start = entries[META][1]
    meta, meta_hash = get(META)
    updated, sizes = batch(meta, start)
    rows, originals = {}, {}
    expected = {META}
    for cat, page, path in pages(sizes):
        expected.add(path)
        block, digest = get(path)
        total = sizes[cat]
        check(all(type(block[f]) is int for f in ("total", "page", "size"))
              and block["date"] == meta["date"] and block["total"] == total and block["page"] == page
              and block["size"] == 200 and block["has_more"] is (page * 200 < total)
              and isinstance(block["list"], list)
              and len(block["list"]) == min(200, total - 200 * (page - 1)), "incomplete or mixed pages")
        for raw in block["list"]:
            quote = row(raw, cat, digest)
            key = quote["id"]
            check(key not in rows, "duplicate quote ID")
            rows[key], originals[key] = quote, raw

    aliases = Counter(map(alias, rows.values()))
    for quote in rows.values():
        if aliases[alias(quote)] > 1:
            quote["exclude"] = quote["exclude"] or "possible_alias"

    extra = sorted(set(entries) - expected - {ROBOTS})
    check(len(extra) <= 12, "too many item requests")
    for path in extra:
        key = path.removeprefix("/api.php?action=item&id=")
        check(path == item_path(key) and key in rows, "item not in snapshot")
        detail, digest = get(path)
        q = rows[key]
        q["detail_sha256"] = digest
        if q["exclude"]:
            continue
        try:
            q["points"] = series(detail, originals[key], meta)
        except (KeyError, TypeError, ValueError):
            q["exclude"] = "history_conflict"
    return dict(date=meta["date"], updated_at=updated.isoformat(), observed_at=start.isoformat(),
                available_at=available.isoformat(), lag_days=(available.astimezone(CN).date() - updated.date()).days,
                meta_sha256=meta_hash, notice=NOTICE, basis="wholesale_ex_tax", currency="CNY", items=rows)


def comparison(current, previous):
    rows, past = current["items"], previous["items"]
    check(parse_time(previous["available_at"]) < parse_time(current["observed_at"]), "overlapping receipts")
    days = (date.fromisoformat(current["date"]) - date.fromisoformat(previous["date"])).days
    check(days >= 0, "quote date went backwards")
    if not days:
        # Re-reading a date or revising a date does not establish any overnight movement.
        def values(items):
            return {k: (identity(v), v["ask"], v["channel_cny"], v["exclude"]) for k, v in items.items()}
        same = previous["meta_sha256"] == current["meta_sha256"] and values(past) == values(rows)
        return dict(days=0, status="same_batch" if same else "same_day_revision", comparable=0)
    if current["lag_days"] or previous["lag_days"]:
        return dict(days=days, status="stale_observation", comparable=0)
    counts = {c: Counter(union=0, comparable=0, up=0, down=0, flat=0) for c in CATEGORIES}
    details = {}
    for key in sorted(rows.keys() | past.keys()):
        a, b = past.get(key), rows.get(key)
        totals = counts[(a or b)["cat"]]
        totals["union"] += 1
        if not a or not b:
            reason = "missing_previous" if not a else "missing_current"
        elif a["exclude"] or b["exclude"]:
            reason = b["exclude"] or a["exclude"]
        elif identity(a) != identity(b):
            reason = "identity_changed"
        else:
            change = b["channel_cny"] - a["channel_cny"]
            reason = "up" if change > 0 else "down" if change < 0 else "flat"
            totals["comparable"] += 1
            details[key] = dict(before=a["channel_cny"], after=b["channel_cny"], delta=change,
                                delta_1d=change if days == 1 else None, previous_sha256=a["sha256"])
        totals[reason] += 1
        details.setdefault(key, {})["status"] = reason
    return dict(status="adjacent" if days == 1 else "multi_day", days=days,
                previous_date=previous["date"], previous_meta_sha256=previous["meta_sha256"],
                previous_receipt_sha256=previous.get("receipt_sha256"),
                categories=counts, items=details)


def brief(current, previous=None, limit=6):
    output = {k: v for k, v in current.items() if k != "items"}
    rows = current["items"]
    coverage = {}
    for cat in CATEGORIES:
        part = [r for r in rows.values() if r["cat"] == cat]
        coverage[cat] = dict(total=len(part), priced=sum(r["channel_cny"] is not None for r in part),
                             eligible=sum(not r["exclude"] for r in part),
                             held=Counter(r["exclude"] for r in part if r["exclude"]))
    endpoints = []
    for q in rows.values():
        if current["lag_days"] or len(q.get("points", [])) < 2:
            continue
        (prior_date, prior), (current_date, value) = q["points"][-2:]
        days = (date.fromisoformat(current_date) - date.fromisoformat(prior_date)).days
        endpoints.append(dict(id=q["id"], name=q["name"], spec=q["spec"], prior_date=prior_date, prior=prior,
                              current=value, days=days, delta_1d=value - prior if days == 1 else None))
    output.update(coverage=coverage, source_history=endpoints, history_count=len(endpoints))
    if previous:
        comparison_data = comparison(current, previous)
        changed = [(k, v) for k, v in comparison_data.pop("items", {}).items() if v["status"] in ("up", "down")]
        output["comparison"] = comparison_data
        output["largest_absolute_moves_cny"] = [
            dict(id=k, name=rows[k]["name"], spec=rows[k]["spec"], **v)
            for k, v in sorted(changed, key=lambda pair: -abs(pair[1]["delta"]))[:limit]]
    return output


def read_raw(path, limit=LIMIT):
    check(not path.is_symlink() and path.is_file() and path.stat().st_size <= limit, "invalid file")
    return path.read_bytes()


def replay(folder, until=None):
    body = read_raw(folder / "receipt.json", 64_000)
    checksum = read_raw(folder / "receipt.sha256", 65).decode("ascii").strip()
    check(sha256(body).hexdigest() == checksum, "receipt mismatch")
    log = files.decode(body)
    check(log["source"] == ORIGIN and log["status"] == "complete", "not a completed snapshot")
    available = parse_time(log["available_at"])
    check(available <= now() and (until is None or available < until), "receipt after cutoff")
    entries = {}
    prior = None
    check(6 <= len(log["requests"]) <= 54, "unexpected request count")
    for i, r in enumerate(log["requests"]):
        key = r["url"].removeprefix(ORIGIN)
        start, end = parse_time(r["started_at"]), parse_time(r["observed_at"])
        check(r["url"] == ORIGIN + key and r["status"] == 200 and key not in entries
              and (not prior or prior <= start) and start <= end <= available, "invalid request receipt")
        raw = read_raw(folder / f"{i:02d}.raw")
        check(sha256(raw).hexdigest() == r["sha256"], "response mismatch")
        entries[key] = raw, end
        prior = end
    check(list(entries)[:2] == [ROBOTS, META], "missing source metadata")
    packet = assemble(entries, available)
    packet["receipt_sha256"] = checksum
    packet["mode"] = "replay"
    return packet


def capture(folder, watch=(), previous=None):
    """Keep a new immutable-by-convention directory, even for partial or rejected attempts."""
    check(len(watch) <= 12 and len(set(watch)) == len(watch), "choose up to 12 unique IDs")
    for key in watch:
        item_path(key)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    rules = RobotFileParser()
    entries, records = {}, []

    def get(path):
        url = ORIGIN + path
        if path != ROBOTS:
            check(rules.can_fetch("newswire-kit/1.0", url), "robots_disallow")
            delay = max(2, rules.crawl_delay("newswire-kit") or 0)
            rate = rules.request_rate("newswire-kit")
            if rate:
                check(rate.requests > 0, "robots_disallow")
                delay = max(delay, rate.seconds / rate.requests)
            check(delay <= 60, "robots policy requires longer delay")
            time.sleep(delay)
        r = dict(url=url, started_at=now().isoformat())
        records.append(r)
        raw = request(path)
        seen = now()
        r.update(observed_at=seen.isoformat(), status=200, sha256=sha256(raw).hexdigest())
        with (folder / f"{len(entries):02d}.raw").open("xb") as stream:
            stream.write(raw)
        entries[path] = raw, seen
        return raw

    def finish(status):
        log = dict(source=ORIGIN, status=status, requests=records, available_at=now().isoformat())
        files.save(folder / "receipt.json", log)
        digest = sha256((folder / "receipt.json").read_bytes()).hexdigest()
        files.write_text(folder / "receipt.sha256", digest + "\n")
        return log

    try:
        policy = get(ROBOTS).decode("utf-8-sig")
        check(re.search(r"(?im)^user-agent\s*:", policy), "unreadable robots policy")
        rules.parse(policy.splitlines())
        meta = decode(get(META))
        updated, sizes = batch(meta, entries[META][1])
        if previous and previous["date"] > meta["date"]:
            raise ValueError("quote date went backwards")
        reason = None
        if updated.date() < now().astimezone(CN).date():
            reason = "stale_source_date"
        elif previous and previous["date"] == meta["date"]:
            reason = "already_observed_date"
        if reason:
            finish(reason)
            held = dict(status=reason, date=meta["date"], comparable=0, notice=NOTICE)
            files.save(folder / "summary.json", held)
            return held
        for _, _, path in pages(sizes):
            get(path)
        initial = assemble(entries, now())
        for key in watch:
            if key in initial["items"] and not initial["items"][key]["exclude"]:
                get(item_path(key))
        check(now().astimezone(CN).date() == updated.date(), "capture crossed midnight")
        assemble(entries, now())
        finish("complete")
        packet = replay(folder)
        packet["mode"] = "capture"
        summary = brief(packet, previous)
        summary["watch_unavailable"] = [
            k for k in watch if len(packet["items"].get(k, {}).get("points", [])) < 2]
        files.save(folder / "snapshot.json", packet)
        files.save(folder / "summary.json", summary)
        return summary
    except (Exception, KeyboardInterrupt) as exc:
        error = dict(kind=type(exc).__name__, at=now().isoformat(), requests=records)
        if isinstance(exc, fetch.FetchError):
            error.update(http=exc.status, retry_after=exc.retry_after)
        if isinstance(exc, (ValueError, KeyError, fetch.FetchError)):
            error["reason"] = str(exc)[:160]
        files.save(folder / "failure.json", error)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    live = sub.add_parser("capture", help="One paced, anonymous API snapshot into a fresh directory")
    live.add_argument("--watch", action="append", default=[], metavar="ID", help="Up to 12 list IDs")
    offline = sub.add_parser("replay", help="Verify and rebuild a local snapshot with no network requests")
    offline.add_argument("--until", help="Exclusive local receipt cutoff with timezone")
    offline.add_argument("--full", action="store_true", help="Include all IDs and exact comparisons")
    for cmd in (live, offline):
        cmd.add_argument("folder", type=Path)
        cmd.add_argument("--previous", type=Path, help="Previously completed snapshot directory")
    args = parser.parse_args(argv)
    try:
        until = parse_time(args.until) if getattr(args, "until", None) else None
        previous = replay(args.previous, until) if args.previous else None
        if args.mode == "capture":
            result = capture(args.folder, args.watch, previous)
        else:
            snapshot = replay(args.folder, until)
            result = snapshot if args.full else brief(snapshot, previous)
            if args.full and previous:
                result["comparison"] = comparison(snapshot, previous)
        print(compact(result))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, fetch.FetchError,
            http.client.HTTPException, zlib.error, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
