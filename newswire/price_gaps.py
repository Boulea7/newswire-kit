"""Non-price events. They can suspend a quote but cannot establish one."""
from __future__ import annotations

from . import witness
from .ledger import fingerprint
from .model import parse_time

CHANNEL = ("login_required", "needs_verification", "blocked", "rate_limited", "network_error")
ITEM = ("out_of_stock", "sku_mismatch", "price_hidden", "not_found")
FIELDS = {"v", "watch", "channel", "platform", "observed_at", "reason", "practice", "product_sha256"}


def _latest(pool, key, event):
    if key not in pool or pool[key] < event:
        pool[key] = event


def interruptions(catalog, events, start, stop):
    """Keep at most one latest event per channel and per item, avoiding an NxM join."""
    groups = {(item["platform"], item["channel"]) for item in catalog.values()}
    practice = any(witness._practice(item) for item in catalog.values())
    broad, single = {}, {}
    products = {}
    for event in events:
        if (not isinstance(event, dict) or event.keys() != FIELDS
                or type(event["v"]) is not int or event["v"] != 2
                or event["practice"] is not practice
                or not witness._id(event["channel"]) or event["platform"] not in witness.MARKETS):
            raise ValueError("invalid v2 gap or mixed practice and personal data")
        t = parse_time(event["observed_at"])
        if not start <= t < stop:
            raise ValueError("gap outside window")
        group = (event["platform"], event["channel"])
        watch, reason = event["watch"], event["reason"]
        if group not in groups:
            raise ValueError("gap channel not in watchlist")
        if watch is None:
            if reason not in CHANNEL or event["product_sha256"] is not None:
                raise ValueError("invalid channel-level gap")
            _latest(broad, group, (t, reason))
            continue
        if not witness._id(watch) or watch not in catalog or reason not in CHANNEL + ITEM:
            raise ValueError("invalid watch-level gap")
        item = catalog[watch]
        if watch not in products:
            products[watch] = fingerprint(dict(sorted(item.items())))
        if (group != (item["platform"], item["channel"]) or products[watch] != event["product_sha256"]):
            raise ValueError("gap does not match the exact product")
        _latest(single, watch, (t, reason))
    for key, item in catalog.items():
        match = broad.get((item["platform"], item["channel"]))
        if match:
            _latest(single, key, match)
    return single


def suspend(board, events, captures, reviews):
    """Both readings of a restored quote must occur strictly after the latest gap."""
    revised, stopped = dict(board), {}
    links = {r["evidence"]: r["watch"] for r in reviews}
    starts = {}
    if events:
        for row in captures:
            watch = row["product"]["watch"] if row.get("v") == 2 else links[row["evidence"]]
            if watch not in events or board[watch]["status"] != "included":
                continue
            if parse_time(row["observed_at"]) == parse_time(board[watch]["observed"]):
                starts[watch] = parse_time(row["samples"][0]["at"])
    for key, (t, reason) in events.items():
        if key not in starts or starts[key] <= t:
            revised[key] = dict(board[key], status=reason, price_fen=None)
            stopped[key] = reason
    return revised, stopped
