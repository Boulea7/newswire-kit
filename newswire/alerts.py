"""Route authorized, redacted notices to manual checks. Never produce offers."""

from collections import Counter
from datetime import timedelta

from .model import parse_time
from .witness import catalog

_FIELDS = {"product", "permission", "notified_at", "recorded_at",
           "starts_at", "ends_at", "conditions"}
_PRICE = {"advertised_fen", "currency"}
_PERMISSIONS = ("own_alert", "export_authorized", "merchant_notice")
_TAGS = ("unknown", "member", "coupon", "subsidy", "personal", "limited")
_UNKNOWN = {"?", "？", "-", "unknown", "unsure", "none", "null", "na", "n/a",
            "未知", "未确认", "不详", "待确认", "未选择", "请选择", "不确定"}


def _check(row, watches, stop, window):
    if not isinstance(row, dict) or row.keys() not in (_FIELDS, _FIELDS | _PRICE):
        raise ValueError("invalid_fields")
    if row["permission"] not in _PERMISSIONS:
        raise ValueError("invalid_permission")
    product = row["product"]
    if (not isinstance(product, dict) or not isinstance(product.get("watch"), str)
            or type(product.get("pack")) is not int or product != watches.get(product["watch"])):
        raise ValueError("watch_mismatch")
    if any(isinstance(v, str) and v.casefold() in _UNKNOWN for v in product.values()):
        raise ValueError("unknown_product")
    if "currency" in row and (row["currency"] != "CNY" or type(row["advertised_fen"]) is not int
                              or not 1 <= row["advertised_fen"] <= 100_000_000):
        raise ValueError("invalid_amount")
    tags = row["conditions"]
    if (not isinstance(tags, list) or not tags or len(tags) > len(_TAGS)
            or any(tag not in _TAGS for tag in tags) or len(set(tags)) != len(tags)):
        raise ValueError("invalid_conditions")
    try:
        notified = parse_time(row["notified_at"])
        recorded = parse_time(row["recorded_at"])
        timed = row["starts_at"] is not None or row["ends_at"] is not None or "limited" in tags
        if timed:
            start, end = parse_time(row["starts_at"]), parse_time(row["ends_at"])
    except ValueError:
        raise ValueError("invalid_time") from None
    if recorded < notified or (timed and start >= end):
        raise ValueError("invalid_time")
    if recorded >= stop:
        raise ValueError("outside_cutoff")
    if stop - notified > window:
        raise ValueError("stale")
    if timed and not start <= stop < end:
        raise ValueError("not_started" if stop < start else "expired")
    return notified


def plan(notices: list[dict], watchlist: list[dict], *, cutoff: str,
         hours: int = 24, limit: int = 30) -> dict:
    """Keep the newest eligible notice per watch, breaking ties by input order."""
    stop = parse_time(cutoff)
    if type(hours) is not int or not 1 <= hours <= 24 * 365:
        raise ValueError("hours must be an integer from 1 to 8760")
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    window = timedelta(hours=hours)
    watches = catalog(watchlist)
    issues, candidates = [], []
    for line, row in enumerate(notices, 1):
        try:
            notified = _check(row, watches, stop, window)
        except ValueError as error:
            issues.append({"line": line, "reason": str(error)})
            continue
        candidates.append((notified, line, row))

    routes, queue, seen = [], [], set()
    rejected = len(issues)
    for notified, line, row in sorted(candidates, key=lambda entry: entry[0], reverse=True):
        watch = row["product"]["watch"]
        if watch in seen:
            issues.append({"line": line, "reason": "duplicate_watch"})
            continue
        seen.add(watch)
        selected = len(queue) < limit
        if selected:
            queue.append(watches[watch])
        routes.append({"watch": watch, "line": line, "notified_at": notified.isoformat(),
                       "permission": row["permission"], "conditions": row["conditions"],
                       "action": "manual_check" if selected else "deferred_limit"})

    def by_market(rows):
        return dict(Counter(row["platform"] for row in rows))

    counts = dict(notices=len(notices), watches=len(watches), matched=len(seen),
                  queued=len(queue), deferred=len(seen) - len(queue),
                  unmatched=len(watches) - len(seen), rejected=rejected,
                  duplicates=len(issues) - rejected)
    return {"cutoff": cutoff, "hours": hours, "limit": limit, "counts": counts,
            "coverage": {"watches": by_market(watchlist), "queued": by_market(queue),
                         "unmatched": [key for key in watches if key not in seen]},
            "policy": "Newest notice per watch first. Ties follow input order. "
                      "Notices bias coverage toward promoted products. Verify manually.",
            "queue": queue, "routes": routes, "issues": sorted(issues, key=lambda i: i["line"])}
