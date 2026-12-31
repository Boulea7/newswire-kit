"""Review title and summary revisions in a bounded, offline receipt export."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import re
import sys
from unicodedata import normalize

from .corrections import correction_line
from .measure_review import measures
from .model import CONTROL, parse_time, public_url

LIMIT = 16 * 1024 * 1024
CONDITION = re.compile(
    r"仅限|至多|最高|最多|至少|约为|据称|有望|预计|未经证实|特定|限时|券后|首单|会员|移动版|"
    r"\b(?:up to|at most|at least|only|reportedly|allegedly|estimated|approximately|"
    r"prototype|laptop|desktop|mobile|unconfirmed|bis zu)\b", re.I)


def _text(row, key, size, optional=False):
    value = row.get(key, "" if optional else None)
    if not isinstance(value, str) or len(value) > size or CONTROL.search(value):
        raise ValueError(f"invalid {key}")
    value.encode("utf-8")
    if not optional and not value.strip():
        raise ValueError(f"empty {key}")
    return value


def _version(row):
    if not isinstance(row, dict):
        raise ValueError("expected object")
    source = _text(row, "source", 160)
    url = public_url(row.get("url"))
    identity = (source, url, _text(row, "id", 256, True))
    seen, ready = (parse_time(row.get(k)) for k in ("observed", "available"))
    if seen > ready:
        raise ValueError("receipt precedes observation")
    text = (_text(row, "title", 1024), _text(row, "summary", 4096, True))
    return identity, seen, ready, text


MONEY = re.compile(r"\$([0-9]{1,3}(?:,[0-9]{3}){1,3}|[0-9]{1,12})(\.[0-9]{1,2})?(?![0-9]|[.,][0-9])")
EXTRA = re.compile(
    r"(?<![a-zA-Z0-9.,+\-])([+\-]?[0-9]{1,12}(?:\.[0-9]{1,6})?)\s*"
    r"(hours?\b|Prozent\b|percent\b|(?:CUDA )?cores?\b|小时|颗核心|个核心)", re.I)
UNITS = {"小时": "h", "hour": "h", "hours": "h", "percent": "%", "prozent": "%"}


def _facts(text):
    numbers, qualifiers = {}, set()
    for field in text:
        normalized = normalize("NFKC", field)
        numbers.update(measures(normalized))
        for value, fraction in MONEY.findall(normalized):
            numbers["$" + value.replace(",", "") + fraction] = "$"
        for value, unit in EXTRA.findall(normalized):
            unit = UNITS.get(unit.lower(), "cores")
            numbers[value + unit] = unit
        qualifiers.update(m[0].casefold() for m in CONDITION.finditer(normalized))
    return numbers, qualifiers, any(map(correction_line, text))


def _excerpt(a, b):
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    return a[max(0, start - 40):start + 120]


def _delta(old, new):
    a, x, was_notice = _facts(old)
    b, y, notice = _facts(new)
    lost, gained = a.keys() - b, b.keys() - a
    flags = []
    if notice or was_notice:
        flags.append("correction_review")
    if {a[k] for k in lost} & {b[k] for k in gained}:
        flags.append("possible_conflict")
    if x != y:
        flags.append("scope_review")
    if not (flags or lost or gained):
        return None
    excerpts = {field: [_excerpt(u, v), _excerpt(v, u)]
                for field, u, v in zip(("title", "summary"), old, new) if u != v}
    return dict(old_only=sorted(lost), new_only=sorted(gained),
                old_scope=sorted(x-y), new_scope=sorted(y-x),
                flags=flags, untrusted_excerpts=excerpts)


def review(records, cutoff):
    """Compare adjacent observations. Receipt availability filters, not orders, them."""
    end = parse_time(cutoff)
    groups = defaultdict(list)
    late = total = 0
    for i, row in enumerate(records, 1):
        if i > 20000:
            raise ValueError("too many observations")
        key, seen, ready, content = _version(row)
        total += 1
        if ready >= end:
            late += 1
            continue
        groups[key].append((seen, ready, i, content))
    alerts = []
    revisions = 0
    for items in groups.values():
        items.sort()
        first = items[0]
        for prev, curr in zip(items, items[1:]):
            if prev[3] == curr[3]:
                continue
            revisions += 1
            delta = _delta(prev[3], curr[3])
            if prev[0] == curr[0]:
                raise ValueError("different texts at the same observation time")
            if delta:
                refs = [dict(row=i, observed=s.isoformat(), available=r.isoformat())
                        for s, r, i, _ in (prev, curr)]
                alerts.append(dict(witnesses=refs, old_first_row=first[2],
                                   old_first_observed=first[0].isoformat(),
                                   old_first_available=first[1].isoformat(), **delta))
            first = curr
    return dict(review_only=True, cutoff=cutoff, observations=total, excluded=late,
                articles=len(groups), revisions=revisions, alerts=alerts)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("input too large")
        rows = (json.loads(line, object_pairs_hook=_unique) for line in raw.decode().splitlines())
        result = review(rows, args.cutoff)
    except (ValueError, RecursionError):
        parser.error("invalid export, ambiguous ordering or input over limit")
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
