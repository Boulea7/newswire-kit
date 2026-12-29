"""Compare adjacent, predeclared daily watchlists without bridging a lost seller."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from . import files, price_gaps, retail, witness
from .ledger import compact, fingerprint
from .model import parse_time
from .price_rounds import SPEC, _snapshot


def _window(watches, rows, reviews, start, stop, gaps):
    board = _snapshot(watches, rows, reviews, start, stop)
    interrupts = price_gaps.interruptions(witness.catalog(watches), gaps, start, stop)
    board, _ = price_gaps.suspend(board, interrupts, rows, reviews)
    checked = witness.reconcile(rows, reviews, watches, cutoff=stop.isoformat(), live=True)
    approved = {x["line"]: x["offer"] for x in checked["eligible"]}
    links = {x["evidence"]: x["product"] for x in reviews}
    history = defaultdict(list)
    for line, row in enumerate(rows, 1):
        binding = row["product"] if row.get("v") == 2 else links[row["evidence"]]
        history[binding["watch"]].append((parse_time(row["observed_at"]), line))
    result = {}
    for key, record in board.items():
        status = record["status"]
        trail = sorted(history[key])
        if status != "included":
            result[key] = (status, None, False)
            continue
        # Recheck latest binding independently of the row order. An unapproved
        # observation in between daily endpoints may never be skipped.
        last = approved.get(trail[-1][1]) if trail else None
        if (not last or parse_time(last["observed_at"]) != parse_time(record["observed"])
                or last["reads"][0]["button_fen"] != record["price_fen"]):
            result[key] = ("ambiguous_latest", None, False)
            continue
        interrupted = key in interrupts or len({t for t, _ in trail}) != len(trail)
        for _, line in trail:
            offer = approved.get(line)
            if (not offer or parse_time(rows[line - 1]["samples"][0]["at"]) < start
                    or any(retail._comparison_exclusions(offer, last))):
                interrupted = True
        result[key] = (status, last, interrupted)
    return result


def _pair(key, item, old, new):
    left, previous, _ = old
    right, current, broken = new
    reasons = []
    if left != "included":
        reasons.append("previous_unconfirmed")
    if right != "included":
        reasons.append("current_unconfirmed")
    if item["edition"] != "domestic" or item["pack"] != 1:
        reasons.append("outside_scope")
    if not all(retail.known_product_label(item[k])
               for k in ("model", "brand", "shop", "capacity", "variant", "selection")):
        reasons.append("identity_unresolved")
    if previous and current:
        reasons.extend(retail._comparison_exclusions(previous, current))
        if broken:
            reasons.append("interrupted")
    summary = dict(watch=key, platform=item["platform"], before=left, after=right, held=reasons)
    if reasons:
        return summary
    a = previous["reads"][0]["button_fen"]
    b = current["reads"][0]["button_fen"]
    return dict(summary, previous_fen=a, current_fen=b, delta_fen=b-a,
                conditions_from=current["condition_source"],
                previous_at=previous["observed_at"], current_at=current["observed_at"])


def _panel(spec, rows):
    ready = [r for r in rows if not r["held"]]
    per_store = Counter("up" if r["delta_fen"] > 0 else "down" if r["delta_fen"] < 0 else "flat"
                        for r in ready)
    result = dict(option=fingerprint(list(spec)), tracked=len(rows), paired=len(ready),
                  directions=dict(per_store), samples=rows, floor=None)
    if len(ready) < len(rows):
        return dict(result, hold="incomplete_panel")
    if len({r["conditions_from"] for r in ready}) != 1:
        return dict(result, hold="mixed_conditions_source")
    prev = min(r["previous_fen"] for r in rows)
    curr = min(r["current_fen"] for r in rows)
    a = [r["watch"] for r in rows if r["previous_fen"] == prev]
    b = [r["watch"] for r in rows if r["current_fen"] == curr]
    # A watched-list minimum can switch sellers. This is never a same-SKU
    # movement for a particular shop unless its own entry establishes it.
    result["floor"] = dict(previous_fen=prev, current_fen=curr, delta_fen=curr-prev,
                           previous_watches=a, current_watches=b, switched=not set(a).intersection(b))
    return dict(result, hold=None)


def compare(watches, previous, previous_reviews, current, current_reviews, *, boundary,
            previous_gaps=(), current_gaps=()):
    """Two adjacent 24-hour windows. Boundary is start of the second one."""
    entries = witness.catalog(watches)
    if not entries:
        raise ValueError("empty watchlist")
    cut = parse_time(boundary)
    start = cut - timedelta(days=1)
    stop = cut + timedelta(days=1)
    old = _window(watches, previous, previous_reviews, start, cut, previous_gaps)
    new = _window(watches, current, current_reviews, cut, stop, current_gaps)
    if {r["evidence"] for r in previous} & {r["evidence"] for r in current}:
        raise ValueError("collision across windows")
    grouped, all_rows = defaultdict(list), []
    for key, item in sorted(entries.items()):
        result = _pair(key, item, old[key], new[key])
        grouped[tuple(item[k] for k in SPEC)].append(result)
        all_rows.append(result)
    panels = [_panel(spec, group) for spec, group in sorted(grouped.items())]
    counts = dict(tracked=len(entries), previous=sum(r["before"] == "included" for r in all_rows),
                  current=sum(r["after"] == "included" for r in all_rows),
                  paired=sum(not r["held"] for r in all_rows),
                  options=len(panels), comparable=sum(p["floor"] is not None for p in panels))
    held = Counter(reason for r in all_rows for reason in r["held"])
    return dict(kind="adjacent_local_watchlist_only", practice=any(witness._practice(r) for r in entries.values()),
                start=start.isoformat(), boundary=cut.isoformat(), stop=stop.isoformat(),
                counts=counts, held=dict(sorted(held.items())), panels=panels,
                watchlist_sha256=fingerprint([dict(sorted(entries[k].items())) for k in sorted(entries)]))


def check_plan(result, plan):
    """Optional protection from accidentally comparing only the returned queue."""
    if (not isinstance(plan, dict) or plan.get("kind") != "manual_review_only"
            or plan.get("practice") is not result["practice"]
            or plan.get("watchlist_sha256") != result["watchlist_sha256"]
            or plan.get("boundary") != result["boundary"]):
        raise ValueError("queue and comparison must use the same full watchlist and boundary")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("watchlist", "previous", "previous-reviews", "current", "current-reviews", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--plan", type=Path, help="check watchlist identity against a price_rounds plan")
    parser.add_argument("--previous-gaps", type=Path)
    parser.add_argument("--current-gaps", type=Path)
    parser.add_argument("--boundary", required=True, help="start of second 24h window with timezone")
    a = parser.parse_args(argv)
    try:
        result = compare(files.lines(a.watchlist), files.lines(a.previous), files.lines(a.previous_reviews),
                         files.lines(a.current), files.lines(a.current_reviews), boundary=a.boundary,
                         previous_gaps=files.lines(a.previous_gaps) if a.previous_gaps else (),
                         current_gaps=files.lines(a.current_gaps) if a.current_gaps else ())
        if a.plan:
            check_plan(result, files.read(a.plan))
        a.out.mkdir(mode=0o700, parents=True, exist_ok=False)
        files.save(a.out / "pairs.json", result)
    except (OSError, TypeError, ValueError, KeyError, OverflowError) as exc:
        parser.error(str(exc))
    print(compact({k: result[k] for k in ("kind", "practice", "counts", "held")}))


if __name__ == "__main__":
    main()
