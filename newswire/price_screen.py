"""Find public display cards needing a second look. Never compute checkout prices."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import zlib

from . import part_queue as pq, public_prices as pp
from .display_cards import need

# These are review triggers, not a classifier of fictitious sellers or wrong prices.
REPEATS = re.compile(r"([1-9])\1{4,}")
FORM = re.compile(r"(?<!\d)(2230|2242|2260|2280|22110)(?!\d)")
PLATFORMS = ("jd", "tb", "pdd", "dy")
HARD = ("repeated_digits", "flat_seller", "wide_spread", "format_conflict", "package_conflict")
SOFT = ("single_seller", "syndicated_description", "form_missing", "package_missing", "import_terms")


def details(category, text, shop=""):
    alerts = set()
    option = ""
    if category == "ssd":
        formats = set(FORM.findall(text))
        if len(formats) != 1:
            alerts.add("form_missing" if not formats else "format_conflict")
        else:
            option = next(iter(formats))
    if category == "cpu":
        tray = bool(re.search(r"散片|散装|散U|TRAY", text))
        box = bool(re.search(r"原盒|盒装|原包|BOXED", text))
        if tray == box:
            alerts.add("package_conflict" if tray else "package_missing")
        else:
            option = "tray" if tray else "box"
    if re.search(r"保税|港版|海外版|日版|海淘|天猫国际|跨境|进口版", text + " " + shop):
        alerts.add("import_terms")
    return option, alerts


def screen(pages, why=None, offset=0):
    """Compare like-labelled strata only. All output remains preliminary."""
    need(type(offset) is int and 0 <= offset <= 10000 and (why or offset == 0), "bad offset")
    need(why is None or why in HARD + SOFT + ("pause", "all"), "unknown signal")
    original = pq.review_pool(pages)
    groups, sellers, copies = defaultdict(list), defaultdict(set), defaultdict(set)
    records = []
    for family, observations in original["picks"].items():
        for observation in observations:
            page, card = observation["refs"][0]
            raw = pages[page]["cards"][card]
            query = pq.search_params(pages[page]["url"])
            category = query.get("category") or (pq.target(pages[page]["url"]) or ("",))[0]
            seller = pq.norm(raw["shop"])
            title = pq.norm(raw["title"]) + " " + pq.norm(raw["spec"])
            amount, market = observation["display_fen"], observation["platform"]
            need(market in PLATFORMS and type(amount) is int and amount > 0 and seller, "bad card")
            option, signals = details(category, title, seller)
            if amount % 100 == 0 and REPEATS.fullmatch(str(amount // 100)):
                signals.add("repeated_digits")
            bucket = (market, family, observation["capacity_hint"] or "", option)
            identity = (market, seller, amount)
            description = (market, title)
            row = dict(ref=f"{page}:{card}", bucket=bucket, signals=signals, cents=amount,
                       seller=identity, description=description)
            sellers[identity].add(title)
            copies[description].add(seller)
            groups[bucket].append(row)
            records.append(row)
    need(len(records) == original["candidates"], "observation accounting")

    for entries in groups.values():
        prices = [r["cents"] for r in entries]
        wide = max(prices) >= 2 * min(prices)
        stores = {r["seller"][1] for r in entries}
        for r in entries:
            # Every member is sent for inspection. No assertion that the cheapest card is wrong.
            if wide:
                r["signals"].add("wide_spread")
            if len(stores) == 1:
                r["signals"].add("single_seller")
            if len(sellers[r["seller"]]) >= 3:
                r["signals"].add("flat_seller")
            if len(copies[r["description"]]) >= 2:
                r["signals"].add("syndicated_description")
    reasons = Counter(k for r in records for k in r["signals"])
    counts = Counter(r["bucket"][0] for r in records)
    for r in records:
        r["pause"] = bool(r["signals"].intersection(HARD))
    paused = sum(r["pause"] for r in records)
    result = dict(kind="display_screen_only", cutoff=original["cutoff"], distinct=original["distinct"],
                  same_day=original["same_day_display"], candidates=len(records),
                  by_platform={p: counts[p] for p in PLATFORMS}, groups=len(groups),
                  one_seller_groups=sum(len({r["seller"][1] for r in g}) == 1 for g in groups.values()),
                  signals=dict(sorted(reasons.items())), pause=paused, other_review=len(records)-paused,
                  verified_checkout=0, publishable_prices=0)
    if why:
        matches = [r for r in records if why == "all" or why in r["signals"] or (why == "pause" and r["pause"])]
        result.update(filter=why, total=len(matches), offset=offset,
                      rows=[dict(ref=r["ref"], group=r["bucket"], pause=r["pause"],
                                 signals=sorted(r["signals"])) for r in matches[offset:offset+8]])
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--why", choices=("pause", "all", *HARD, *SOFT))
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        pages, _ = pp.replay(args.folder, args.sha256)
        data = screen(pages, args.why, args.offset)
        print(pp.encode(data).decode(), end="")
    except (OSError, KeyError, TypeError, ValueError, EOFError, zlib.error):
        parser.error("changed archive or invalid selection")


if __name__ == "__main__":
    main()
