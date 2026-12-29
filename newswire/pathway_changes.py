"""Compare the same dealer's observed lists, separate price from stock, and check detail depth."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from .brand_store import check
from .model import parse_time
from .pathway import LIST, review

IDENTITY = ("section", "group", "model", "badge", "package", "specification", "currency")
ATTRS = ("id", "url", *IDENTITY)


def identity(row):
    return tuple(row[k] for k in IDENTITY)


def _index(snapshot):
    rows = snapshot["rows"]
    check(
        snapshot["list_url"] == LIST
        and snapshot["kind"] == "dealer_pathway"
        and snapshot["update_timezone"] is None
        and rows
        and len({r["id"] for r in rows}) == len(rows)
        and len({r["url"] for r in rows}) == len(rows),
        "ambiguous publication",
    )
    observed = parse_time(snapshot["receipt"]["observed_at"])
    ready = parse_time(snapshot["receipt"]["available_at"])
    check(observed <= ready < parse_time(snapshot["cutoff"]), "invalid list timing")
    for r in rows:
        check(
            r["update_label"] == snapshot["update_labels"][r["section"]]
            and r["currency"] == "CNY"
            and r["checkout_cny"] is None
            and r["available_to_order"] is None
            and r["day_change_cny"] is None
            and r["tax_included"] is None,
            "unverified amounts or stock",
        )
        check(r["detail_checked"] == ("detail_receipt" in r), "missing linked detail")
        if r["detail_checked"]:
            t = r["detail_receipt"]
            check(
                observed
                <= parse_time(t["observed_at"])
                <= parse_time(t["available_at"])
                < parse_time(snapshot["cutoff"]),
                "detail outside sample",
            )
            ready = max(ready, parse_time(t["available_at"]))
    return {r["id"]: r for r in rows}, Counter(map(identity, rows)), ready


def _quote(r):
    return dict(
        unit_cny=r["unit_cny"],
        stock_label=r["stock_label"],
        update_label=r["update_label"],
        detail_receipt=r.get("detail_receipt"),
    )


def compare(before, after):
    """For parsed outputs of pathway.review only. Use run() to verify raw receipts."""
    a, ca, left = _index(before)
    b, cb, right = _index(after)
    check(left < parse_time(after["receipt"]["observed_at"]), "overlapping or reversed samples")
    groups, matched, excluded = {}, [], []
    for key in sorted(a.keys() | b.keys()):
        old, new = a.get(key), b.get(key)
        if old is None or new is None:
            excluded.append(dict(id=key, reason="new_id" if old is None else "left_list"))
            continue
        drift = [k for k in ATTRS if old[k] != new[k]]
        if drift:
            excluded.append(dict(id=key, reason="changed_spec", fields=drift))
            continue
        if ca[identity(old)] != 1 or cb[identity(new)] != 1:
            excluded.append(dict(id=key, reason="duplicate_spec"))
            continue
        if old["update_label"] > new["update_label"]:
            excluded.append(dict(id=key, reason="backdated_label"))
            continue
        delta = new["unit_cny"] - old["unit_cny"]
        stock = old["stock_label"] != new["stock_label"]
        if old["update_label"] == new["update_label"] and (delta or stock):
            excluded.append(dict(id=key, reason="conflicting_same_edition"))
            continue
        pair = {k: old[k] for k in ATTRS}
        pair.update(
            before=_quote(old),
            after=_quote(new),
            delta_cny=delta,
            stock_changed=stock,
            refreshed=old["update_label"] != new["update_label"],
            both_details=old["detail_checked"] and new["detail_checked"],
            either_order_only="订货" in {old["stock_label"], new["stock_label"]},
        )
        matched.append(pair)
        group = groups.setdefault(
            old["section"],
            dict(
                pairs=0,
                higher=0,
                lower=0,
                unchanged=0,
                stock_changed=0,
                both_details=0,
                either_order_only=0,
                refreshed=0,
            ),
        )
        group["pairs"] += 1
        group["higher" if delta > 0 else "lower" if delta < 0 else "unchanged"] += 1
        for flag in ("stock_changed", "either_order_only", "both_details", "refreshed"):
            group[flag] += int(pair[flag])
    return dict(
        source=LIST,
        before=before["receipt"],
        after=after["receipt"],
        ready=right.isoformat(),
        rows_before=len(a),
        rows_after=len(b),
        sections=groups,
        pairs=matched,
        excluded=excluded,
        price_basis="single_dealer_display",
        update_timezone=None,
        tax_included=None,
        checkout_verified=False,
        market_wide=False,
        day_change_established=False,
    )


def run(before, after, cutoff, before_detail=(), after_detail=()):
    return compare(review(before, cutoff, before_detail), review(after, cutoff, after_detail))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--cutoff", required=True)
    for k in ("before", "after"):
        parser.add_argument(f"--{k}-detail", type=Path, action="append", default=[])
    try:
        result = run(**vars(parser.parse_args(argv)))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError, RecursionError):
        parser.error("unable to verify both complete lists and any selected details")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["pairs"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
