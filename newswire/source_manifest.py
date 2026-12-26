"""Build a deterministic source clock and collection receipt manifest."""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json
from .model import parse_time


def _clock(cutoff: str, observed_at: str) -> dict:
    stop = parse_time(cutoff)
    observed = parse_time(observed_at)
    relation = "before_cutoff" if observed < stop else "at_cutoff" if observed == stop else "after_cutoff"
    return {"cutoff": cutoff, "observed_at": observed_at, "cutoff_relation": relation,
            "live_eligible": observed <= stop, "timezone": "UTC comparison, original offsets preserved"}


def build(sources: list[dict], *, cutoff: str, observed_at: str, receipts: list[dict] | None = None) -> dict:
    """Return a stable, offline model handoff with source and receipt metadata."""
    by_source = {}
    for row in receipts or []:
        if not isinstance(row, dict) or not isinstance(row.get("source"), str):
            raise ValueError("receipt rows need a source ID")
        sid = row["source"]
        if sid in by_source:
            raise ValueError("duplicate receipt source: " + sid)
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
        item["status"] = receipt.get("status", "pending") if receipt else "pending"
        item["failure"] = None
        if receipt and item["status"] not in ("ok", "empty", "unchanged", "manual"):
            item["failure"] = {k: receipt[k] for k in ("http", "reason", "retry_after", "resume") if k in receipt} or {"status": item["status"]}
        if receipt:
            item["receipt"] = {k: receipt[k] for k in ("receipt", "observed", "recorded", "rows", "added", "coverage") if k in receipt}
        entries.append(item)
    counts = Counter(item["status"] for item in entries)
    return {"version": 1, "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "clock": _clock(cutoff, observed_at), "sources": entries,
            "counts": dict(sorted(counts.items())),
            "failures": [item["id"] for item in entries if item["failure"]],
            "handoff": {"content": "source identity, clock and receipt metadata only",
                        "model_input": "use only rows with status ok, empty, unchanged or manual; inspect failures",
                        "network": "none"}}


def load_receipts(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("receipts", data.get("results"))
    if not isinstance(data, list):
        raise ValueError("receipts must be a JSON array or an object with receipts/results")
    return data
