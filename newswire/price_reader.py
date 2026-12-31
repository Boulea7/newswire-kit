"""Select a few public price observations by reference. All reads are offline."""
import argparse
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
import re
import zlib

from . import display_cards as dc, part_queue as pq, public_prices as pp, reread
from .display_cards import instant, need

LIMIT = 8


def parse_ref(s):
    m = re.fullmatch(r"(0|[1-9][0-9]{0,2}):(0|[1-9][0-9]{0,3})", s)
    need(m, "expected PAGE:CARD")
    return int(m[1]), int(m[2])


def fields(row):
    keys = ("shop", "title", "spec")
    # Keep actual text separate from control fields. Only show it on explicit selection.
    data = {k: row[k] for k in keys if row[k]}
    if "variant_not_visible" in row["hold"]:
        data.pop("spec", None)
    if "store_missing" in row["hold"]:
        data.pop("shop", None)
    if (not all(reread.clean(v) for v in data.values())
            or any(re.search(r"(?:https?://|www\.|[\w.-]+@[\w.-]+|[<>])", v, re.I) for v in data.values())):
        return None
    return data


def decisions(pages, stats):
    queue, review = pp.allocate(pages, stats)
    flags = {tuple(r["refs"][0]): set(r["reasons"]) for r in queue["held"]}
    screened = {}
    for key in ("paused", "conditional"):
        for item in review[key]:
            anchor = tuple(item["ref"])
            screened[anchor] = key
            flags[anchor] = set(item["signals"])
    for item in review["second_look"]:
        screened[tuple(item["ref"])] = "second_look"
    warnings = {tuple(x["ref"]): x["warnings"] for x in queue["ordinary_notes"]}
    return review, flags, screened, warnings


def link_comparison(groups, last, first, flags):
    """Compare repeat descriptions only. Never infer a platform SKU from a tracking link."""
    need(len({p["cutoff"] for p in last}) == 1, "mixed earlier cutoffs")
    before = instant(last[0]["cutoff"])
    need(before.date()+timedelta(days=1) == first.date()
         and all(instant(p["available"]) < first for p in last), "previous day required")
    prior = dc.report(last)
    _, old_flags, _, old_warnings = decisions(last, prior)
    old = [r for r in prior["rows"] if not r["hold"]]
    lookup = {pq.identity(x): x for x in groups}
    counts = Counter()
    pairs = {}
    for row in old:
        key = pq.identity(row)
        current = lookup.get(key)
        if not current:
            counts["not_seen"] += 1
        elif current["hold"]:
            counts["now_held"] += 1
        else:
            link = current["link_fingerprint"] == row["link_fingerprint"]
            counts["description_repeated"] += 1
            counts["same_link" if link else "different_link"] += 1
            anchor = tuple(row["appearances"][0])
            earlier = old_flags.get(anchor)
            later = flags.get(tuple(current["appearances"][0]))
            match = dict(previous_ref=list(anchor), observed=row["observed"], same_link=link)
            if anchor in old_warnings:
                match["previous_warnings"] = old_warnings[anchor]
            if earlier or later:
                counts["amount_withheld"] += 1
                match["withheld"] = dict(previous=sorted(earlier or ()), current=sorted(later or ()))
            else:
                unchanged = current["price_fen"] == row["price_fen"]
                counts["same_amount" if unchanged else "different_amount"] += 1
                match.update(display_fen=row["price_fen"], same_amount=unchanged)
            pairs[key] = match
    return dict(previous=len(old), counts=dict(counts)), pairs


def build(pages, refs=(), previous=None, reason=None, skip=0):
    need(len(refs) <= LIMIT and len(set(refs)) == len(refs), "duplicate or too many references")
    need(type(skip) is int and 0 <= skip <= 10000 and (reason or not skip), "offset requires filter")
    need(not (refs and reason), "incompatible selections")
    stats = dc.report(pages)
    rows = stats["rows"]
    review, flags, screened, warnings = decisions(pages, stats)
    report = dict(kind="untrusted_public_display", cutoff=pages[0]["cutoff"], verified_checkout=0,
                  publishable_prices=0)
    prior = {}
    if previous is not None:
        first = min(instant(p["received"]) for p in pages)
        need(first.date() == instant(pages[0]["cutoff"]).date(), "comparison spans calendar days")
        report["repeat"], prior = link_comparison(rows, previous, first, flags)
    groups, index = {}, defaultdict(list)
    midnight = instant(pages[0]["cutoff"]).replace(hour=0, minute=0, second=0, microsecond=0)
    bands = Counter()
    for row in rows:
        anchor = tuple(row["appearances"][0])
        observed = instant(row["observed"])
        reasons = sorted(set(row["hold"]) | flags.get(anchor, set()))
        for ref in row["appearances"]:
            groups[tuple(ref)] = (row, reasons)
        if row["hold"] and ("conflict" in row["hold"] or "future" in row["hold"]):
            band = "time_or_identity_conflict"
        elif observed >= midnight:
            band = "today"
        elif observed >= midnight-timedelta(hours=2):
            band = "previous_day_22_24"
        else:
            band = "earlier"
        bands[band] += 1
        index[band].append(anchor)
        index[row["platform"]].append(anchor)
        index["held" if reasons else "candidate"].append(anchor)
        if anchor in screened:
            index[screened[anchor]].append(anchor)
        if pq.identity(row) in prior:
            index["repeat_description"].append(anchor)
        for why in warnings.get(anchor, ()):
            index[why].append(anchor)
        for why in reasons:
            index[why].append(anchor)
    if not refs:
        if reason:
            need(reason in index or reason in {"jd", "pdd", "tb", "dy", "today", "previous_day_22_24",
                                              "candidate", "repeat_description", "held", "earlier",
                                              "paused", "conditional", "second_look"},
                 "unknown filter")
            matches = index[reason]
            report.update(filter=reason, total=len(matches), offset=skip, refs=matches[skip:skip+LIMIT])
        else:
            report.update(distinct=len(rows), bands=dict(bands), filters={k:len(v) for k,v in sorted(index.items())
                          if k not in bands}, first=[x["ref"] for seq in review["picks"].values() for x in seq][:LIMIT])
        return report
    details = []
    for ref in refs:
        need(ref in groups, "unknown reference")
        i, j = ref
        page = pages[i]
        individual = page["cards"][j]
        row, reasons = groups[ref]
        observation = dict(ref=ref, platform=row["platform"], received=page["received"],
                           observed=individual["observed"], display_fen=individual["price_fen"],
                           source=page["url"], issues=reasons, literal_fields=fields(individual))
        anchor = tuple(row["appearances"][0])
        if anchor in warnings:
            observation["warnings"] = warnings[anchor]
        if anchor in screened:
            observation["review"] = screened[anchor]
        if "price_type" in individual["hold"]:
            observation["other_price_fen"] = observation.pop("display_fen")
        if observation["literal_fields"] is None:
            observation["issues"] = sorted(set(reasons) | {"literal_withheld"})
        if len(row["appearances"]) > 1:
            observation.update(occurrences=len(row["appearances"]), related=row["appearances"][:LIMIT])
        if pq.identity(row) in prior:
            observation["repeat_description"] = prior[pq.identity(row)]
        details.append(observation)
    report["observations"] = details
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--sha256", required=True)
    cli.add_argument("--previous", nargs=2, metavar=("DIRECTORY", "PIN"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--show", nargs="+", metavar="PAGE:CARD")
    mode.add_argument("--list", dest="reason", metavar="FILTER")
    cli.add_argument("--offset", type=int, default=0)
    args = cli.parse_args()
    try:
        pages, _ = pp.replay(args.folder, args.sha256)
        prior = None
        if args.previous:
            prior, _ = pp.replay(Path(args.previous[0]), args.previous[1])
        refs = [parse_ref(x) for x in args.show or ()]
        report = build(pages, refs, prior, args.reason, args.offset)
        print(pp.encode(report).decode(), end="")
    except (OSError, KeyError, TypeError, ValueError, EOFError, zlib.error):
        cli.error("unavailable selection, changed archive or invalid comparison")


if __name__ == "__main__":
    main()
