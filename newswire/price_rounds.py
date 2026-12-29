"""Queue strictly matched retail options. No login, HTTP, LLM, or price publication."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import files, price_gaps, witness
from .ledger import compact, fingerprint
from .model import parse_time

SHANGHAI = ZoneInfo("Asia/Shanghai")
SPEC = ("region", "model", "capacity", "brand", "variant", "pack", "selection", "edition")


def prices_by_watch(result):
    return {r["watch"]: r for g in result["groups"] for r in g["samples"]}


def priority(history: dict, full: bool, near_bp: int) -> dict:
    """Prioritize two platforms, including all competing stores. No future samples."""
    if type(full) is not bool or type(near_bp) is not int or not 0 <= near_bp <= 10000:
        raise ValueError("need a boolean and 0..10000 basis points")
    by_platform = {}
    for row in history.values():
        if row["status"] == "included":
            p = row["price_fen"]
            if type(p) is not int or p <= 0:
                raise ValueError("unusable hint")
            platform = row["platform"]
            by_platform[platform] = min(p, by_platform.get(platform, p))
    top = sorted(by_platform, key=lambda k: (by_platform[k], k))[:2]
    first = by_platform[top[0]] if top else None
    reasons = {}
    for key, row in history.items():
        if full:
            reasons[key] = "rotation"
        elif row["status"] != "included":
            reasons[key] = "gap"
        elif row["platform"] in top:
            reasons[key] = "leader" if row["platform"] == top[0] else "runner_up"
        elif by_platform[row["platform"]] * 10000 <= first * (10000 + near_bp):
            reasons[key] = "near"
    return reasons


def follow(history, chosen, today):
    """Use reviewed current observations to broaden the search, never to narrow it."""
    if set(history) != set(today) or not set(chosen).issubset(history):
        raise ValueError("inconsistent watch universe")
    minimum = min((r["price_fen"] for r in history.values()
                   if r["status"] == "included"), default=None)
    available = {k for k in history if today[k]["status"] == "included"}
    if any(type(today[k]["price_fen"]) is not int or today[k]["price_fen"] <= 0 for k in available):
        raise ValueError("invalid current amount")
    reasons = []
    if set(chosen) - available:
        reasons.append("initial_unresolved")
    if minimum is None or not available:
        reasons.append("no_baseline_or_sample")
    elif min(today[k]["price_fen"] for k in available) > minimum:
        reasons.append("possible_rise")
    todo = {k: chosen.get(k, "expand") for k in history
            if k not in available and (reasons or k in chosen)}
    return todo, reasons, available


def _snapshot(watches, candidates, reviews, start, stop):
    # Require a separate, frozen set for each interval. A later review must not
    # make an old unapproved sample look available at yesterday's boundary.
    identities = witness.catalog(watches)
    links = {r.get("evidence"):r for r in reviews if isinstance(r, dict)}
    for row in candidates:
        if (not isinstance(row, dict) or not witness._id(row.get("evidence"))
                or not 8 <= len(row["evidence"]) <= 72):
            raise ValueError("invalid capture ID")
        if not (start <= parse_time(row.get("observed_at")) < stop):
            raise ValueError("candidate outside batch")
        review = links.get(row.get("evidence"))
        product = row.get("product") if row.get("v")==2 else (review or {}).get("product")
        if (not isinstance(product, dict) or not isinstance(product.get("watch"), str)
                or not witness._same_product(product, identities.get(product["watch"]))
                or review is not None and (review.get("watch") != product["watch"]
                or not witness._same_product(review.get("product"), product)
                or parse_time(review.get("checked_at")) < parse_time(row["observed_at"]))):
            raise ValueError("capture is not bound to the watchlist")
    for row in reviews:
        if not isinstance(row, dict) or not (start <= parse_time(row.get("checked_at")) < stop):
            raise ValueError("review outside batch")
    result = witness.board(candidates, reviews, watches, cutoff=stop.isoformat(),
                           start_at=start.isoformat(), hours=72, live=True)
    return prices_by_watch(result)


def plan(watches, previous, previous_reviews, *, boundary, current=None, current_reviews=None,
         as_of=None, near_bp=500, previous_gaps=(), current_gaps=()):
    """Plan one new window, optionally adding a second pass using a separate snapshot."""
    catalog = witness.catalog(watches)
    if not catalog:
        raise ValueError("empty watchlist")
    stop = parse_time(boundary)
    day = stop.astimezone(SHANGHAI).date()
    revision = current is not None
    if revision != (as_of is not None) or revision != (current_reviews is not None):
        raise ValueError("provide current captures, current reviews and as_of together")
    history = _snapshot(watches, previous, previous_reviews, stop - timedelta(hours=72), stop)
    old_gaps = price_gaps.interruptions(catalog, previous_gaps, stop - timedelta(hours=72), stop)
    history, history_gaps = price_gaps.suspend(history, old_gaps, previous, previous_reviews)
    latest, blocked = {}, {}
    if current_gaps and not revision:
        raise ValueError("current gaps require a second pass")
    if revision:
        until = parse_time(as_of)
        if not stop < until <= stop + timedelta(hours=24):
            raise ValueError("second pass requires a later time within 24h")
        if {w["evidence"] for w in previous} & {w["evidence"] for w in current}:
            raise ValueError("reused evidence across windows")
        latest = _snapshot(watches, current, current_reviews, stop, until)
        events = price_gaps.interruptions(catalog, current_gaps, stop, until)
        latest, blocked = price_gaps.suspend(latest, events, current, current_reviews)
    by_option = defaultdict(list)
    excluded = {}
    for key, item in sorted(catalog.items()):
        if item["edition"] != "domestic" or item["pack"] != 1:
            excluded[key] = "outside_scope"
        elif any(not witness.known_product_label(item[k]) for k in ("model", "brand", "shop", "capacity", "variant", "selection")):
            excluded[key] = "identity_unresolved"
        else:
            by_option[tuple(item[k] for k in SPEC)].append(key)
    if not by_option:
        raise ValueError("no eligible domestic single units")
    queued, details, initial, covered, skipped = [], [], [], [], []
    paused = {}
    for spec, keys in sorted(by_option.items()):
        # Stable cohort when unrelated watches enter or leave the catalogue.
        code = fingerprint(list(spec))
        sweep = (day.toordinal() + int(code[:8], 16)) % 3 == 0
        pool = {key: history[key] for key in keys}
        chosen = priority(pool, sweep, near_bp)
        initial.extend(chosen)
        if revision:
            remaining, escalated, available = follow(pool, chosen, {k: latest[k] for k in keys})
            covered.extend(sorted(available))
        else:
            remaining, escalated, available = dict(chosen), [], set()
        for key in keys:
            if key in blocked:
                paused[key] = blocked[key]
                remaining.pop(key, None)
        skipped.extend(k for k in keys if k not in remaining and k not in available and k not in paused)
        queued.extend(remaining)
        details.append(dict(option=code, tracked=len(keys), sweep=sweep,
                            first=chosen, confirmed_in_current=sorted(available),
                            reasons=escalated, queue=remaining))
    # A compact handoff without a product name, historical amount or copied page.
    count = dict(watches=len(catalog), options=len(details), excluded=len(excluded),
                 first=len(initial), current=len(covered), queue=len(queued), deferred=len(skipped),
                 expanded=sum(bool(r["reasons"]) for r in details))
    if paused:
        count['paused'] = len(paused)
    if len(set(queued) | set(covered) | set(skipped) | set(excluded) | set(paused)) != len(catalog) or (
            len(queued) + len(covered) + len(skipped) + len(excluded) + len(paused) != len(catalog)):
        raise ValueError("watch accounting")
    queue = [catalog[k] for k in queued]
    report = dict(kind="manual_review_only", practice=any("（虚构）" in r["model"] for r in catalog.values()),
                  boundary=stop.isoformat(), as_of=parse_time(as_of).isoformat() if revision else None,
                  near_bp=near_bp, day=day.isoformat(), counts=count,
                  intake=dict(previous=len(previous), current=len(current) if revision else 0),
                  by_platform=dict(Counter(row["platform"] for row in queue)), groups=details,
                  exclusions=excluded, deferred=skipped, watchlist_sha256=fingerprint([dict(sorted(catalog[k].items())) for k in sorted(catalog)]))
    if paused or history_gaps:
        report.update(paused=paused, previous_gaps=history_gaps)
    return report, queue


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("watchlist", "previous", "previous-reviews", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--boundary", required=True, help="start of today's checks with timezone")
    parser.add_argument("--near-bp", type=int, default=500)
    parser.add_argument("--current", type=Path)
    parser.add_argument("--current-reviews", type=Path)
    parser.add_argument("--previous-gaps", type=Path)
    parser.add_argument("--current-gaps", type=Path)
    parser.add_argument("--as-of", help="exclusive end of this second pass with timezone")
    a = parser.parse_args(argv)
    try:
        report, queue = plan(files.lines(a.watchlist), files.lines(a.previous),
                             files.lines(a.previous_reviews), boundary=a.boundary, near_bp=a.near_bp,
                             current=files.lines(a.current) if a.current else None,
                             current_reviews=files.lines(a.current_reviews) if a.current_reviews else None,
                             as_of=a.as_of,
                             previous_gaps=files.lines(a.previous_gaps) if a.previous_gaps else (),
                             current_gaps=files.lines(a.current_gaps) if a.current_gaps else ())
        a.out.mkdir(mode=0o700, parents=True, exist_ok=False)
        files.save_lines(a.out / "watchlist.ndjson", queue)
        files.save(a.out / "plan.json", report)
    except (ValueError, TypeError, OSError, OverflowError, KeyError) as exc:
        parser.error(str(exc))
    print(compact({k: report[k] for k in ("kind", "practice", "counts", "by_platform")}))


if __name__ == "__main__":
    main()
