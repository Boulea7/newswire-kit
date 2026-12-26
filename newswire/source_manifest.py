"""Summarize collection receipts. The ledger alone decides story visibility."""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .files import read
from .model import BASIS, parse_time

_FIELDS = ("receipt", "channel", "observed", "recorded", "available", "available_at",
           "published", "basis", "mode", "rows", "added", "coverage", "future", "http")
_SUCCESS = ("ok", "empty", "unchanged", "manual")


def _metadata(receipt, fields):
    result = {}
    for key in fields:
        if key in receipt:
            value = receipt[key]
            if value is not None and type(value) not in (str, int, float):
                raise ValueError("expected scalar receipt field: " + key)
            result[key] = value
    return result


def _timing(receipt, stop, snapshot):
    """Return one reason to hold a fetch, never promote it to an event."""
    if receipt.get("channel") != "fetch" or receipt.get("mode", "captured") != "captured":
        return "not_live_fetch"
    if type(receipt.get("receipt")) is not int or receipt["receipt"] < 1:
        return "missing_receipt_id"
    times = {}
    for field in ("observed", "recorded", "available", "available_at", "published"):
        if field not in receipt and field not in ("observed", "recorded"):
            continue
        try:
            when = parse_time(receipt.get(field))
        except ValueError:
            return "invalid_" + field
        if when >= stop:
            return field + "_at_or_after_cutoff"
        if when > snapshot:
            return field + "_after_snapshot"
        times[field] = when
    if times["recorded"] < times["observed"]:
        return "recorded_before_observed"
    if any(times[k] < times["recorded"] for k in ("available", "available_at") if k in times):
        return "available_before_recorded"
    if "published" in times and times["published"] > times["observed"]:
        return "published_after_observed"
    if snapshot >= stop:
        return "snapshot_at_or_after_cutoff"
    if receipt.get("basis", "explicit") != "explicit":
        return "unconfirmed_publication"
    if receipt.get("status") != "ok":
        return "no_new_rows"
    if "http" in receipt and receipt["http"] != 200:
        return "unexpected_http"
    # collect emits a histogram for the batch. It does not identify individual
    # versions or prove when the event behind a headline first happened.
    rows = receipt.get("rows")
    if type(rows) is not int or rows <= 0:
        return "no_new_rows"
    if "published" not in receipt or "clocks" in receipt:
        clocks = receipt.get("clocks")
        if not clocks or sum(clocks.values()) != rows or clocks.get("explicit") != rows:
            return "unconfirmed_publication"
        if type(receipt.get("future")) is not int or receipt["future"] != 0:
            return "unconfirmed_or_future_publication"
    elif rows != 1 or receipt.get("future", 0) != 0:
        return "unconfirmed_or_future_publication"
    return "review_packet"


def build(sources: list[dict], *, cutoff: str, observed_at: str, receipts: list[dict] | None = None) -> dict:
    """Return a stable, offline model handoff with source and receipt metadata."""
    stop, snapshot = parse_time(cutoff), parse_time(observed_at)
    relation = "before_cutoff" if snapshot < stop else "at_cutoff" if snapshot == stop else "after_cutoff"
    by_source = {}
    for row in receipts or []:
        if not isinstance(row, dict) or not isinstance(row.get("source"), str):
            raise ValueError("receipt rows need a source ID")
        sid = row["source"]
        if sid in by_source:
            raise ValueError("duplicate receipt source: " + sid)
        if not isinstance(row.get("status", "unknown"), str):
            raise ValueError("expected a receipt status string")
        if "clocks" in row:
            clocks = row["clocks"]
            if (not isinstance(clocks, dict) or
                    any(k not in BASIS or type(v) is not int or v < 0 for k, v in clocks.items())):
                raise ValueError("invalid publication clock counts")
        by_source[sid] = row
    known = {s["id"] for s in sources}
    unknown = set(by_source) - known
    if unknown:
        raise ValueError("receipt for unknown source: " + sorted(unknown)[0])
    entries = []
    for source in sorted(sources, key=lambda item: item["id"]):
        sid = source["id"]
        receipt = by_source.get(sid)
        item = {k: source[k] for k in ("id", "desk", "topic", "family", "kind", "origin", "url")}
        if "name" in source:
            item["name"] = source["name"]
        status = receipt.get("status", "unknown") if receipt else "pending"
        item.update(status=status, failure=None, timing="pending")
        if receipt:
            item["receipt"] = _metadata(receipt, _FIELDS)
            if "clocks" in receipt:
                item["receipt"]["clocks"] = dict(receipt["clocks"])
            if status not in _SUCCESS:
                item["failure"] = _metadata(receipt, ("http", "reason", "retry_after", "resume")) or {"status": status}
                item["timing"] = "failed"
            elif status == "manual" or source["kind"] == "manual":
                item["timing"] = "manual"
            else:
                item["timing"] = _timing(receipt, stop, snapshot)
        item["live_eligible"] = item["timing"] == "review_packet"
        entries.append(item)
    counts = Counter(item["status"] for item in entries)
    review = [item["id"] for item in entries if item["live_eligible"]]
    held = [item["id"] for item in entries if item["status"] == "ok" and not item["live_eligible"]]
    return {"version": 2, "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "clock": {"cutoff": cutoff, "observed_at": observed_at, "cutoff_relation": relation,
                      "live_eligible": bool(review) and not held, "scope": "ok receipt metadata only",
                      "timezone": "UTC comparison, original offsets preserved"},
            "sources": entries, "counts": dict(sorted(counts.items())),
            "failures": [item["id"] for item in entries if item["failure"]],
            "handoff": {"review_sources": review, "held_sources": held,
                        "content": "source identity, clock and receipt metadata only",
                        "model_input": "Inspect gaps. Use pack --view live at the same cutoff for stories. "
                                       "Never score receipts, titles or reposts as event hits.",
                        "network": "none"}}


def load_receipts(path: Path) -> list[dict]:
    data = read(path)
    if isinstance(data, dict):
        if "receipts" in data and "results" in data:
            raise ValueError("ambiguous receipt arrays")
        data = data.get("receipts", data.get("results"))
    if not isinstance(data, list):
        raise ValueError("receipts must be a JSON array or an object with receipts/results")
    return data
