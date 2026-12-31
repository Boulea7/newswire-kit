"""Replay missing price columns in reviewed public labels. Offline, never a quote."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
import re

from . import files
from .ledger import compact

CHANNELS = ("jd", "taobao", "pdd", "douyin")
PLANS = {"base": CHANNELS[:2], "pdd": CHANNELS[:3],
         "douyin": CHANNELS[:2] + ("douyin",), "all": CHANNELS}
CATEGORIES = ("gpu", "cpu", "ram", "ssd")
FIELDS = {"day", "reference", "bucket", "category", "columns_fen", "low_fen"}
KEYS = ("n", "unknown", "missing", "level", "exact", "wrong", "reversed", "columns")


def _code(s):
    return isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", s)


def _row(r):
    if not isinstance(r, dict) or r.keys() != FIELDS or r["category"] not in CATEGORIES:
        raise ValueError("unexpected label schema")
    if not _code(r["reference"]) or not _code(r["bucket"]) or not isinstance(r["day"], str):
        raise ValueError("need label IDs and day")
    if date.fromisoformat(r["day"]).isoformat() != r["day"]:
        raise ValueError("noncanonical day")
    values = r["columns_fen"]
    if (not isinstance(values, dict) or not {"taobao", "pdd", "douyin"} <= values.keys()
            or not values.keys() <= set(CHANNELS)):
        raise ValueError("unknown platform")
    if any(v is not None and (type(v) is not int or not 0 <= v < 10**10)
           for v in list(values.values()) + [r["low_fen"]]):
        raise ValueError("expected integer fen or null")
    known = [v for v in values.values() if v]
    low = r["low_fen"]
    if low == 0 or (low and known and low > min(known)):
        raise ValueError("invalid reference minimum")
    if None not in values.values() and low != min(known, default=None):
        raise ValueError("inconsistent reference minimum")


def _book(rows):
    book, refs = defaultdict(dict), {}
    if not 3 <= len(rows) <= 100000:
        raise ValueError("need a bounded panel")
    for r in rows:
        _row(r)
        d, ref, col = r["day"], r["reference"], r["bucket"]
        if refs.setdefault(d, ref) != ref or col in book[d]:
            raise ValueError("mixed reference or duplicate bucket")
        book[d][col] = r
    days = sorted(book)
    if len(days) < 3 or len(set(refs.values())) != len(days):
        raise ValueError("need three or more distinct day references")
    for a, b in zip(days, days[1:]):
        if date.fromisoformat(b) - date.fromisoformat(a) != timedelta(days=1):
            raise ValueError("nonconsecutive labels")
        if book[a].keys() != book[b].keys():
            raise ValueError("unreported bucket; retain missing prices as null")
        for k, old in book[a].items():
            new = book[b][k]
            if (old["category"] != new["category"] or
                    old["columns_fen"].keys() != new["columns_fen"].keys()):
                raise ValueError("category or column change; split into stable panels")
    return book, days


def compare(a, b, columns):
    """Only keep columns for which prices existed on both days."""
    first, last = a["columns_fen"], b["columns_fen"]
    out = Counter(n=1, columns=len(first.keys() & set(columns)))
    if (not a["low_fen"] or not b["low_fen"] or
            None in first.values() or None in last.values()):
        out["unknown"] = 1
        return out
    take = [c for c in columns if first.get(c) and last.get(c)]
    if not take:
        out["missing"] = 1
        return out
    old, new = (min(x[c] for c in take) for x in (first, last))
    target = b["low_fen"] - a["low_fen"]
    delta = new - old
    out.update(level=int(new == b["low_fen"]), exact=int(target == delta),
               reversed=int(target * delta < 0),
               wrong=int(((target > 0) - (target < 0)) != ((delta > 0) - (delta < 0))))
    return out


def pick(past):
    """No current-day input. Rank by direction errors + gaps, then price and change."""
    def loss(name):
        s = past[name]
        return s["wrong"] + s["missing"], -s["level"], -s["exact"]
    if loss("pdd") == loss("douyin"):
        return "tie"
    return min(("pdd", "douyin"), key=loss)


def totals(rows):
    total = Counter()
    for row in rows:
        total.update(row)
    return {k: total[k] for k in KEYS}


def replay(rows):
    book, days = _book(rows)
    series = []
    history = defaultdict(lambda: {name: Counter() for name in PLANS})
    categories = sorted({r["category"] for r in book[days[0]].values()})
    for a, b in zip(days, days[1:]):
        step = {}
        for group in categories:
            # Fix the choice before consulting this pair's current-day columns.
            priority = pick(history[group])
            keys = [k for k, r in book[a].items() if r["category"] == group]
            results = {name: totals(compare(book[a][k], book[b][k], cols) for k in keys)
                       for name, cols in PLANS.items()}
            step[group] = dict(prior_choice=priority, results=results)
            for name, metrics in results.items():
                history[group][name].update(metrics)
        series.append(dict(from_day=a, to_day=b, groups=step))
    total = {g: {k: totals([v]) for k, v in m.items()} for g, m in history.items()}
    total["combined"] = {k: totals(total[g][k] for g in categories) for k in PLANS}
    # Only evaluable choices enter the equal-column comparison. Disclose ties.
    rolling = {}
    for g in categories:
        data = [d["groups"][g] for d in series]
        decided = [r for r in data if r["prior_choice"] != "tie"]
        rolling[g] = dict(ties=len(data)-len(decided), decisions=len(decided),
                          selected=totals(r["results"][r["prior_choice"]] for r in decided),
                          fixed={name: totals(r["results"][name] for r in decided) for name in ("pdd", "douyin")})
    return dict(kind="label_replay", fresh_prices=False, independent_capture=False,
                summary=total, history=series, rolling=rolling,
                next_priority={g: pick(history[g]) for g in categories})


def main(argv=None):
    p = argparse.ArgumentParser(description="Offline paired-day platform loss, never live prices")
    p.add_argument("--labels", required=True, type=Path, help="reviewed NDJSON in fen")
    p.add_argument("--out", required=True, type=Path, help="new local aggregate file")
    p.add_argument("--pin", help="expected SHA-256 of input bytes")
    args = p.parse_args(argv)
    try:
        if (args.labels.is_symlink() or not args.labels.is_file() or
                args.labels.stat().st_size > 32_000_000 or args.out.is_symlink() or args.out.exists()):
            raise ValueError("input or output path")
        data = args.labels.read_bytes()
        digest = sha256(data).hexdigest()
        if args.pin is not None and digest != args.pin:
            raise ValueError("pin changed")
        rows = [files.decode(s) for s in data.decode("utf-8-sig").splitlines() if s.strip()]
        output = replay(rows)
        output["input_sha256"] = digest
        files.save(args.out, output)
    except (ValueError, OSError, RecursionError, OverflowError, TypeError):
        p.error("check schema, consecutive days, prices, pin and unused output path")
    print(compact(dict(days=len(output["history"])+1, input_sha256=digest,
                       next_priority=output["next_priority"], independent_capture=False)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
