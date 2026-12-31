"""Check consecutive public observations on one Beijing date without inferring SKUs or sales."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import zlib

from . import display_cards as dc, part_queue, price_reader, public_prices
from .display_cards import instant, need

STATES = ("new", "returned", "absent", "held_both", "became_held", "cleared",
          "parameters_changed", "clock_back", "clock_conflict", "unresolved",
          "repeat", "refreshed", "different", "large_difference")
LIMIT = 8


def index(pages, ledger, window):
    start, end, cutoff = map(instant, (window["created"], window["finished"], window["cutoff"]))
    need(start.date() == cutoff.date() and start <= end < cutoff, "same Beijing day required")
    need(all(start <= instant(p["received"]) <= instant(p["available"]) <= end
             and instant(p["cutoff"]) == cutoff for p in pages), "invalid collection window")
    stats = dc.report(pages)
    _, flags, _, warnings = price_reader.decisions(pages, stats)
    rows = {}
    for r in stats["rows"]:
        ref = tuple(r["appearances"][0])
        errors = set(r["hold"]) | flags.get(ref, set())
        cards = [pages[i]["cards"][j] for i, j in r["appearances"]]
        params = {tuple(c["title_parameters"]) for c in cards}
        if len(params) != 1:
            errors.add("conflicting_parameters")
        # Do not let a future source stamp poison today's high-water mark.
        observations = [instant(c["observed"]) for c in cards if "future" not in c["hold"]]
        rows[part_queue.identity(r)] = dict(ref=ref, errors=sorted(errors), warnings=warnings.get(ref, []),
                                           params=tuple(r["title_parameters"]),
                                           high=max(observations, default=None),
                                           link=r["link_fingerprint"], amount=r["price_fen"])
    scope = (window["group"], window["platform"], window["depth"])
    # A missing description is not evidence of a delisting. Keep coverage visible.
    summary = dict(start=start.isoformat(), end=end.isoformat(), pages=len(pages),
                   page_cap_queries=sum(bool(chunk[-1][1]) for chunk in ledger.values()),
                   distinct=len(rows), eligible=sum(not r["errors"] for r in rows.values()))
    return dict(start=start, end=end, scope=scope, cutoff=cutoff, summary=summary, rows=rows)


def compare(old, new, previous, visited):
    if old is None:
        return "returned" if visited else "new"
    if new is None:
        return "absent"
    if old["errors"]:
        return "held_both" if new["errors"] else "cleared"
    if new["errors"]:
        return "became_held"
    if new["params"] != old["params"]:
        return "parameters_changed"
    if new["high"] < previous:
        return "clock_back"
    if old["high"] != previous:
        return "unresolved"
    a, b = old["amount"], new["amount"]
    if new["high"] == previous:
        return "repeat" if a == b else "clock_conflict"
    if max(a, b) >= 2 * min(a, b):
        return "large_difference"
    return "refreshed" if a == b else "different"


def compact(row):
    return dict(ref=row["ref"], errors=row["errors"], warnings=row["warnings"]) if row else None


def track(runs, reason=None, offset=0, platform=None):
    """Read each archive once, keeping only neighboring rows and per-description watermarks."""
    need(reason in (*STATES, None) and type(offset) is int and 0 <= offset <= 1_000_000
         and (reason or not offset), "offset requires list")
    need(platform in (*public_prices.PLATFORMS[1:], "dy", None), "unknown platform")
    prev = None
    seen, last_value, disputed = {}, {}, set()
    details, total = [], 0
    result = dict(kind="consecutive_display_only", platform=platform, rounds=[], pairs=[],
                  verified_checkout=0, publishable_prices=0)
    for i, current in enumerate(runs):
        need(i < 24, "at most 24 archives")
        if platform:
            rows = {k: v for k, v in current["rows"].items() if k[0] == platform}
        else:
            rows = current["rows"]
        result["rounds"].append(dict(current["summary"], distinct=len(rows),
                                     eligible=sum(not r["errors"] for r in rows.values())))
        if prev is None:
            result["date"] = current["start"].date().isoformat()
        else:
            need(prev["end"] < current["start"] and prev["start"].date() == current["start"].date()
                 and prev["scope"] == current["scope"], "unordered, overlapping or different scope")
            counts, cross, late = Counter(), Counter(), Counter()
            for key in sorted(before.keys() | rows.keys()):
                a, b = before.get(key), rows.get(key)
                state = compare(a, b, seen.get(key), key in seen)
                if state == "clock_conflict":
                    disputed.add(key)
                elif key in disputed and state in ("repeat", "refreshed", "different", "large_difference"):
                    state = "unresolved"
                counts[state] += 1
                changed_link = a is not None and b is not None and a["link"] != b["link"]
                if changed_link:
                    cross[state] += 1
                if state in ("refreshed", "different", "large_difference") and b["high"] <= prev["end"]:
                    late[state] += 1
                if state == reason:
                    if offset <= total < offset + LIMIT:
                        details.append(dict(pair=i, market=key[0], old=compact(a), new=compact(b),
                                            changed_link=changed_link if a and b else None))
                    total += 1
            compared = sum(counts[k] for k in ("repeat", "refreshed", "different", "large_difference"))
            result["pairs"].append(dict(pair=i, union=sum(counts.values()), compared=compared,
                                        states=dict(counts), link_changes=dict(cross),
                                        not_after_prior_end=dict(late)))
        for k, r in rows.items():
            value = (r["amount"], r["params"])
            # Keep membership across missing rounds. A future-only row records presence,
            # but it cannot set or advance the time of a usable observation.
            last_time = seen.setdefault(k, None)
            if r["high"] is None:
                continue
            if last_time is None or r["high"] > last_time:
                seen[k] = r["high"]
                last_value[k] = value
                disputed.discard(k)
            elif r["high"] < last_time or value != last_value[k]:
                disputed.add(k)
            if r["errors"]:
                disputed.add(k)
        before = rows
        prev = current
    need(len(result["pairs"]) >= 1, "at least two runs required")
    if reason:
        return dict(kind=result["kind"], state=reason, total=total, offset=offset, rows=details,
                    verified_checkout=0, publishable_prices=0)
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--run", action="append", required=True, nargs=2, metavar=("FOLDER", "SHA256"))
    cli.add_argument("--platform", choices=(*public_prices.PLATFORMS[1:], "dy"))
    cli.add_argument("--list", dest="reason", choices=STATES)
    cli.add_argument("--offset", type=int, default=0)
    args = cli.parse_args(argv)
    try:
        need(2 <= len(args.run) <= 24, "expected 2 to 24 runs")
        runs = (index(*public_prices.replay_window(Path(folder), pin)) for folder, pin in args.run)
        doc = track(runs, args.reason, args.offset, args.platform)
        print(json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    except (OSError, KeyError, TypeError, ValueError, EOFError, zlib.error, OverflowError, IndexError):
        cli.error("unavailable archive, invalid selection or incompatible windows")


if __name__ == "__main__":
    main()
