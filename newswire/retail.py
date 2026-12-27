"""Offline comparison of pre-submit, single-unit CNY offers."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
import re


PRACTICE_PREFIXES = ("practice-", "w-example-", "demo-")
_UNKNOWN = {"unknown", "unsure", "?", "？", "-", "未知", "未确认", "待确认", "未选择", "请选择",
            "不详", "不确定", "n/a", "na", "null"}
_MARKETS = {"taobao", "tmall", "jd", "pdd", "douyin"}
_KEY = ("platform", "channel", "region", "item_id", "sku_id")
_SELECTION = ("sku_id", "variant", "capacity", "pack")
_TERMS = ("member", "subsidy", "coupon", "shipping_fen", "personal",
          "condition_source", "starts_at", "ends_at")
_REQUIRED = {*_KEY, *_SELECTION, *_TERMS, "stock", "list_fen", "observed_at",
             "origin", "reads", "evidence", "missing"}
_READ = {*_SELECTION, "button_fen", "top_fen"}
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}")
_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9]:[0-5][0-9]"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])"
)


def _instant(value):
    if not isinstance(value, str) or not _TIME.fullmatch(value) or value.endswith("-00:00"):
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _label(value):
    return (isinstance(value, str) and 0 < len(value) <= 120
            and value.strip() == value and value.isprintable()
            and value.casefold() not in _UNKNOWN)


def known_product_label(value):
    return _label(value) and value.casefold() != "none"


def _identifier(value):
    return known_product_label(value) and bool(_ID.fullmatch(value))


def _money(value):
    return type(value) is int and value > 0


def _verify_reads(row):
    reads = row["reads"]
    if not isinstance(reads, list) or len(reads) != 2:
        return "need_two_reads"
    for read in reads:
        if not isinstance(read, dict) or read.keys() != _READ:
            return "invalid_read"
        if type(read["pack"]) is not int or any(read[k] != row[k] for k in _SELECTION):
            return "selection_mismatch"
        if not _money(read["top_fen"]) or not _money(read["button_fen"]):
            return "invalid_price"
        if read["top_fen"] != read["button_fen"]:
            return "price_mismatch"
    if reads[0]["button_fen"] != reads[1]["button_fen"]:
        return "unstable_price"
    return None


def _verify_offer(row, observed, cutoff, live):
    if not _REQUIRED <= row.keys() or row.keys() - _REQUIRED - {"recorded_at"}:
        yield "invalid_fields"
        return
    if not _identifier(row["evidence"]):
        yield "invalid_evidence"
    if any(not known_product_label(row[k]) for k in ("variant", "capacity")):
        yield "unknown_selection"
    if type(row["pack"]) is not int or row["pack"] != 1:
        yield "not_single_unit"
    if row["stock"] != "in_stock":
        yield "not_in_stock"
    if row["personal"] is not False:
        yield "personal_or_unknown"
    if (row["condition_source"] not in ("detail", "checkout", "terms")
            or not all(_label(row[k]) for k in ("member", "subsidy", "coupon"))):
        yield "unknown_conditions"

    missing = row["missing"]
    if row["list_fen"] is None:
        if not (isinstance(missing, dict) and missing.keys() == {"list_fen"}
                and _label(missing["list_fen"])):
            yield "missing_reason"
    elif not _money(row["list_fen"]):
        yield "invalid_listing"
    elif missing != {}:
        yield "incomplete_observation"

    if error := _verify_reads(row):
        yield error
    fee = row["shipping_fen"]
    if type(fee) is not int or fee < 0:
        yield "unknown_shipping"
    elif not error and fee > row["reads"][0]["button_fen"]:
        yield "shipping_exceeds_total"

    if (row["starts_at"] is not None or row["ends_at"] is not None
            or row["subsidy"] != "none" or row["coupon"] != "none"):
        start, end = _instant(row["starts_at"]), _instant(row["ends_at"])
        if not start or not end or start >= end:
            yield "invalid_campaign"
        elif not start <= observed < end:
            yield "outside_campaign"
        elif live and cutoff >= end:
            yield "expired"


def _comparison_exclusions(prev, curr):
    pair = (prev, curr)
    if any(row["origin"] == "backfill" for row in pair):
        yield "backfill"
    if any(row[k] != "none" for row in pair for k in ("member", "coupon", "subsidy")):
        yield "conditional"
    if any(row["starts_at"] is not None for row in pair):
        yield "campaign"
    if any(prev[k] != curr[k] for k in _SELECTION):
        yield "selection_changed"
    if any(prev[k] != curr[k] for k in _TERMS):
        yield "terms_changed"


def audit(rows: list[dict], *, cutoff: str, live: bool = True, practice: bool = False) -> dict:
    """Return verified samples, latest adjacent price changes and row diagnostics.

    Both observation and recording must precede cutoff. Only replay includes
    backfills in eligible samples. Changes require two ordinary captured offers.
    Input positions start at one. Evidence IDs are never dereferenced.
    """
    until = _instant(cutoff)
    if until is None:
        raise ValueError("cutoff must be an ISO timestamp with a UTC offset")
    if type(live) is not bool:
        raise ValueError("live must be a boolean")

    # A known practice catalog can also have unmarked, random file IDs.
    # The standalone retail CLI has no catalog, so separate reserved example IDs.
    if type(practice) is not bool:
        raise ValueError("practice must be a boolean")
    if not practice:
        modes = {row["evidence"].casefold().startswith(PRACTICE_PREFIXES) for row in rows
                 if isinstance(row, dict) and _identifier(row.get("evidence"))}
        if len(modes) > 1:
            raise ValueError("separate practice and personal offers")
        practice = True in modes

    problems = defaultdict(list)
    timelines = defaultdict(list)
    instants = defaultdict(list)
    evidence = defaultdict(list)
    for line, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or not all(_identifier(row.get(k)) for k in _KEY)
                or row["platform"] not in _MARKETS):
            problems[line].append("invalid_identity")
            continue
        origin = row.get("origin")
        observed = _instant(row.get("observed_at"))
        default_time = row.get("observed_at") if origin == "captured" else None
        recorded = _instant(row.get("recorded_at", default_time))
        if not observed:
            problems[line].append("invalid_time")
            continue
        if observed >= until or (recorded and recorded >= until):
            problems[line].append("outside_cutoff")
            continue
        # Keep excluded observations in order to avoid joining across a gap.
        key = tuple(row[k] for k in _KEY)
        timelines[key].append((observed, line))
        instants[key, observed].append(line)
        if origin == "backfill" and live:
            problems[line].append("backfill_excluded")
            continue
        if not recorded or recorded < observed:
            problems[line].append("invalid_time")
        elif origin == "captured" and recorded - observed > timedelta(hours=24):
            problems[line].append("requires_backfill")
        if origin not in ("captured", "backfill"):
            problems[line].append("unknown_origin")

        if _identifier(row.get("evidence")):
            evidence[row["evidence"]].append(line)
        for reason in _verify_offer(row, observed, until, live):
            problems[line].append(reason)

    for index, reason in ((instants, "duplicate_instant"), (evidence, "duplicate_evidence")):
        for lines in index.values():
            if len(lines) > 1:
                for line in lines:
                    problems[line].append(reason)

    eligible = []
    for line, row in enumerate(rows, 1):
        if line not in problems:
            offer = {k: v for k, v in row.items() if k not in ("reads", "missing")}
            offer.update(line=line, price_fen=row["reads"][0]["button_fen"])
            eligible.append(offer)

    changes = []
    skipped_changes = []
    for timeline in timelines.values():
        timeline.sort()
        if len(timeline) < 2:
            continue
        before, after = timeline[-2][1], timeline[-1][1]
        if before in problems or after in problems:
            continue
        prev, curr = rows[before - 1], rows[after - 1]
        if reasons := list(_comparison_exclusions(prev, curr)):
            skipped_changes.append(dict(previous_line=before, line=after, reasons=reasons))
            continue
        old, new = prev["reads"][0]["button_fen"], curr["reads"][0]["button_fen"]
        if new != old:
            changes.append({
                **{k: curr[k] for k in _KEY},
                "previous_evidence": prev["evidence"], "evidence": curr["evidence"],
                "previous_origin": prev["origin"], "origin": curr["origin"],
                "previous_fen": old, "price_fen": new, "delta_fen": new - old,
            })

    issues = [{"line": n, "reasons": reasons} for n, reasons in sorted(problems.items())]
    return {
        "cutoff": cutoff, "live": live, "practice": practice,
        "scope": "practice_only" if practice else "local_offers_only",
        "counts": {"rows": len(rows), "eligible": len(eligible),
                   "changes": len(changes), "issues": len(issues)},
        "eligible": eligible, "changes": changes, "skipped_changes": skipped_changes,
        "issues": issues,
    }
