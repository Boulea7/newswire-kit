"""Join private capture candidates with independent SKU and conditions checks."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from re import fullmatch
from unicodedata import normalize

from .model import parse_time
from .retail import PRACTICE_PREFIXES, audit, known_product_label

MARKETS = ("jd", "taobao", "tmall", "pdd", "douyin")
IDENTITY = ("platform", "channel", "region", "item_id", "sku_id")
SPEC = ("sku_id", "variant", "capacity", "pack")
TERMS = ("member", "subsidy", "coupon", "shipping_fen", "personal",
         "condition_source", "starts_at", "ends_at", "list_fen")
SAMPLE = {"at", "selection", "stock", "top_fen", "button_fen"}
CAPTURE = {"v", "via", "platform", "evidence", "observed_at", "samples"}
CHECKS = {"product", "evidence", "watch", "checked_at", "origin", "permission", "approved",
          "confirmed_total_fen", "confirmed_selection", "confirmed_stock", *TERMS}
WATCH = {"watch", "model", "shop", "selection", "brand", "edition", *IDENTITY, *SPEC}
PERMISSIONS = {"visible":"page_authorized", "ocr":"media_authorized",
               "file":"export_authorized", "manual":"manual"}


def _id(v):
    return isinstance(v, str) and bool(fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}",v))


def _text(v):
    return (isinstance(v, str) and 0 < len(v) <= 80 and v.isprintable() and v.strip() == v
            and not any(c in v for c in ("@", "://", "<", ">")))


def _exact(v):
    return normalize("NFC", v)


def _positive(v):
    return type(v) is int and 0 < v <= 100_000_000


def _practice(item):
    return "（虚构）" in item["model"]


def catalog(rows):
    result, identities = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != WATCH:
            raise ValueError("invalid watchlist fields")
        if (not all(_id(row[k]) for k in ("watch", *IDENTITY))
                or row["platform"] not in MARKETS or row["edition"] not in ("domestic","overseas","unsure")
                or type(row["pack"]) is not int or not 1 <= row["pack"] <= 999
                or not all(_text(row[k]) for k in ("selection","variant","capacity","shop","brand","model"))):
            raise ValueError("invalid product identity or edition")
        identity = tuple(row[k] for k in IDENTITY)
        if row["watch"] in result or identity in identities:
            raise ValueError("duplicate product identity")
        identities.add(identity)
        result[row["watch"]] = row
    if len({_practice(item) for item in result.values()}) > 1:
        raise ValueError("separate practice and personal watchlists")
    return result


def _same_product(data, item):
    # Compare against the complete, validated catalog entry. bool and float
    # compare equal to integer pack sizes under normal dict equality.
    return (isinstance(data, dict) and type(data.get("pack")) is int
            and data == item)


def _read_pair(witness):
    if not isinstance(witness, dict):
        raise ValueError("invalid_capture")
    linked = witness.get("via") == "file" or (
        witness.get("via") == "manual" and witness.get("v") == 2
    )
    fields = CAPTURE | {"product"} if linked else CAPTURE
    if (witness.keys() != fields
            or type(witness["v"]) is not int or witness["v"] != (2 if linked else 1)
            or not _id(witness["via"]) or witness["via"] not in PERMISSIONS
            or witness["platform"] not in MARKETS or not _id(witness["evidence"])
            or not 8 <= len(witness["evidence"]) <= 72):
        raise ValueError("invalid_capture")
    a = witness["samples"]
    if not isinstance(a,list) or len(a)!=2 or any(not isinstance(s,dict) or s.keys()!=SAMPLE for s in a):
        raise ValueError("two_samples_required")
    try:
        t0, t1 = (parse_time(r["at"]) for r in a)
        end = parse_time(witness["observed_at"])
    except ValueError:
        raise ValueError("invalid_capture_time") from None
    if t1 != end or not 0.8 <= (t1-t0).total_seconds() <= 30:
        raise ValueError("wrong_interval")
    if any(not _text(r["selection"]) for r in a):
        raise ValueError("missing_selection")
    if _exact(a[0]["selection"]) != _exact(a[1]["selection"]):
        raise ValueError("unstable_selection")
    if any(r["stock"] != "in_stock" for r in a):
        raise ValueError("stock_not_confirmed")
    amounts = [r[k] for r in a for k in ("top_fen", "button_fen")]
    if not all(map(_positive, amounts)):
        raise ValueError("missing_price")
    if len(set(amounts)) != 1:
        raise ValueError("price_conflict")
    return a[1], t1


def _join(witness, review, watches, stop):
    sample, when = _read_pair(witness)
    if not review or review.get("approved") is not True:
        raise ValueError("pending_review")
    if review.keys() != CHECKS or not _id(review["watch"]) or review["watch"] not in watches:
        raise ValueError("invalid_review")
    item = watches[review["watch"]]
    if any(not known_product_label(item[k]) for k in ("model", "shop", "brand", "selection")):
        raise ValueError("unknown_product")
    if review["permission"] != PERMISSIONS[witness["via"]]:
        raise ValueError("permission_not_confirmed")
    if (not _same_product(review["product"], item)
            or (witness["v"] == 2 and not _same_product(witness["product"], item))
            or item["platform"] != witness["platform"]
            or _exact(sample["selection"]) != _exact(item["selection"])
            or review["confirmed_selection"] != item["selection"]):
        raise ValueError("watch_mismatch")
    if (not _positive(review["confirmed_total_fen"]) or review["confirmed_total_fen"] != sample["button_fen"]
            or review["confirmed_stock"] != sample["stock"]):
        raise ValueError("confirmation_conflict")
    try:
        checked = parse_time(review["checked_at"])
    except ValueError:
        raise ValueError("invalid_review_time") from None
    if not when <= checked < stop:
        raise ValueError("outside_review_window")
    if review["origin"] not in ("captured","backfill"):
        raise ValueError("invalid_origin")
    if review["origin"] == "captured" and checked - when > timedelta(hours=24):
        raise ValueError("requires_backfill")
    if review["starts_at"] is not None:
        try:
            if parse_time(review["starts_at"]) > parse_time(witness["samples"][0]["at"]):
                raise ValueError("campaign_not_active")
        except ValueError:
            raise ValueError("campaign_not_active") from None
    offer = {k:item[k] for k in (*IDENTITY,*SPEC)}
    offer.update({k:review[k] for k in TERMS})
    offer.update(stock=sample["stock"], evidence=witness["evidence"], origin=review["origin"],
                 observed_at=witness["observed_at"], recorded_at=review["checked_at"],
                 missing={"list_fen":"detail_only"} if review["list_fen"] is None else {},
                 reads=[dict({k:item[k] for k in SPEC},top_fen=r["top_fen"],button_fen=r["button_fen"])
                        for r in witness["samples"]])
    return offer



def _linked(witnesses, reviews, watches, stop):
    """Bound observations can stop an older price without establishing a new one."""
    late, links = {}, {}
    for review in reviews:
        key = review.get("watch")
        if not _id(key) or key not in watches:
            continue
        try:
            checked = parse_time(review.get("checked_at"))
        except ValueError:
            continue
        if checked >= stop:
            late[review["evidence"]] = review.get("origin")
        elif _same_product(review.get("product"), watches[key]):
            links[review["evidence"]] = (key, checked)
    timeline = defaultdict(dict)
    for number, w in enumerate(witnesses, 1):
        if not isinstance(w,dict) or not _id(w.get("evidence")):
            continue
        try:
            t = parse_time(w.get("observed_at"))
        except ValueError:
            continue
        if t >= stop:
            continue
        key, checked = links.get(w["evidence"], (None,None))
        if checked is not None and checked < t:
            key = None
        if w.get("v") == 2 and w.get("via") in ("manual", "file"):
            # A file's sampling time is not the import time. Pending imports
            # from the supplied snapshot interrupt comparisons. Explicitly
            # later reviews / historical backfills cannot change an earlier cut.
            if w["evidence"] in late and (w["via"] == "file" or late[w["evidence"]] == "backfill"):
                continue
            product = w.get("product")
            key = product.get("watch") if isinstance(product,dict) else None
        if not _id(key) or key not in watches:
            continue
        if (w.get("v") == 2 or w.get("via") == "file") and not _same_product(w.get("product"), watches[key]):
            continue
        times = timeline[key]
        times[t] = 0 if t in times else number
    return {key:sorted(times.items()) for key,times in timeline.items()}


def _movement(timeline, eligible, cutoff, live, practice):
    """Retain the two latest observation slots including unresolved ones."""
    by_line = {entry["line"]:entry["offer"] for entry in eligible}
    changes, skipped = [], []
    for watch, times in sorted(timeline.items()):
        if len(times)<2:
            continue
        (_,left),(_,right)=times[-2:]
        pair = dict(watch=watch,previous_line=left or None,line=right or None)
        if left not in by_line or right not in by_line:
            skipped.append(dict(pair,reasons=["conflicting_time" if not left or not right else "verification_gap"]))
            continue
        res = audit([by_line[left], by_line[right]], cutoff=cutoff, live=live, practice=practice)
        if res["skipped_changes"]:
            skipped.append(dict(pair,reasons=res["skipped_changes"][0]["reasons"]))
        for delta in res["changes"]:
            changes.append(dict(pair,**delta))
    return changes,skipped


def _collisions(witnesses, bound):
    """Check before duplicate-endpoint filtering. Fail closed on overlapping disagreements."""
    by_pair, by_watch, held = defaultdict(list), defaultdict(list), {}
    for item in bound:
        line, watch = item["line"], item["watch"]
        w = witnesses[line - 1]
        pair = tuple((parse_time(s["at"]), _exact(s["selection"]), s["stock"],
                      s["top_fen"], s["button_fen"]) for s in w["samples"])
        by_pair[w["platform"], pair].append((watch, line, w["v"], w["via"]))
        by_watch[watch].append((pair[0][0], pair[1][0], line, pair[0][1:]))
    for group in by_pair.values():
        if len({r[0] for r in group}) > 1 and any(r[2] == 1 for r in group):
            code = "ocr_pair_collision" if all(r[3] == "ocr" for r in group) else "unbound_pair_collision"
            held.update({r[1]: code for r in group})
    for items in by_watch.values():
        # An overlapping chain cannot certify a stable interval if the
        # displayed value changes within it. Endpoints are inclusive.
        last, lines, values = None, [], set()
        for start, finish, line, fields in sorted(items):
            if last is not None and start > last:
                if len(values) > 1:
                    held.update({k: "sample_time_conflict" for k in lines})
                lines, values = [], set()
            last = finish if last is None else max(finish, last)
            lines.append(line)
            values.add(fields)
        if len(values) > 1:
            held.update({k: "sample_time_conflict" for k in lines})
    return held


def reconcile(witnesses, reviews, watchlist, *, cutoff, live=True):
    """Drop disputed candidates and keep a public-safe list of reason codes."""
    stop = parse_time(cutoff)
    watches = catalog(watchlist)
    practice = any(_practice(r) for r in watches.values())
    approvals, seen, rejected, offers, refs = {}, set(), [], [], {}
    for review in reviews:
        if not isinstance(review,dict) or not _id(review.get("evidence")):
            raise ValueError("invalid review ID")
        key = review["evidence"]
        if key in approvals:
            raise ValueError("duplicate review")
        approvals[key] = review
    for line, witness in enumerate(witnesses, 1):
        key = witness.get("evidence") if isinstance(witness,dict) else None
        if _id(key):
            if key in seen:
                raise ValueError("repeated witness")
            if key.casefold().startswith(PRACTICE_PREFIXES) and not practice:
                raise ValueError("practice evidence in a personal batch")
            seen.add(key)
        review = approvals.get(key) if _id(key) else None
        try:
            item = _join(witness,review,watches,stop)
        except ValueError as exc:
            rejected.append(dict(line=line, reason=str(exc)))
            continue
        refs[len(offers)+1] = dict(line=line, watch=review["watch"])
        offers.append(item)
    if approvals.keys() - seen:
        raise ValueError("review without a matching witness")
    result = audit(offers, cutoff=cutoff, live=live, practice=practice)
    eligible = []
    collisions = _collisions(witnesses, refs.values())
    for issue in result["issues"]:
        ref = refs[issue["line"]]
        reasons = list(issue["reasons"])
        if ref["line"] in collisions:
            reasons.append(collisions[ref["line"]])
        rejected.append(dict(**ref,reason=",".join(reasons)))
    for entry in result["eligible"]:
        pos = entry["line"]
        eligible.append(dict(**refs[pos],offer=offers[pos-1]))
    if collisions:
        rejected.extend(dict(line=e["line"],watch=e["watch"],reason=collisions[e["line"]])
                        for e in eligible if e["line"] in collisions)
        eligible = [e for e in eligible if e["line"] not in collisions]
    timeline = _linked(witnesses,reviews,watches,stop)
    changes, skipped = _movement(timeline,eligible,cutoff,live,practice)
    return dict(cutoff=cutoff,live=live,practice=practice,
                changes=changes, skipped_changes=skipped,
                counts=dict(witnesses=len(witnesses),eligible=len(eligible),rejected=len(rejected)),
                eligible=eligible,rejected=sorted(rejected,key=lambda x:x["line"]))


def board(witnesses, reviews, watchlist, *, cutoff, hours=24, live=True, observed_before=None,
          start_at=None):
    """Per-option minima for a fixed cohort of domestic, single-unit, ordinary offers.

    An unresolved observation suspends its watch. A previous value is never used
    as today's price. User-defined groups cannot be compared across regions.
    """
    if type(hours) is not int or not 1 <= hours <= 72:
        raise ValueError("expected a price window between 1 and 72 hours")
    review_stop = parse_time(cutoff)
    if live and observed_before is not None:
        raise ValueError("observed-before is historical only")
    stop = parse_time(observed_before) if observed_before is not None else review_stop
    if stop > review_stop:
        raise ValueError("observation window cannot end after the review cutoff")
    start = stop-timedelta(hours=hours)
    if start_at is not None:
        start = max(parse_time(start_at), start)
        if start >= stop:
            raise ValueError("start_at must precede the end of the observation window")
    watches = catalog(watchlist)
    result = reconcile(witnesses,reviews,watchlist,cutoff=cutoff,live=live)
    eligible = {r["line"]:r["offer"] for r in result["eligible"]}
    reason = {r["line"]:r["reason"] for r in result["rejected"]}

    timeline = _linked(witnesses,reviews,watches,review_stop)
    latest = {}
    for key, entries in timeline.items():
        within = [(t,n) for t,n in entries if start <= t < stop]
        if within:
            latest[key] = within[-1]
    cells = defaultdict(list)
    conditions = {}
    counts = Counter()
    for key,item in sorted(watches.items()):
        state, price, origin, reviewed = "not_seen", None, None, None
        if key in latest:
            number = latest[key][1]
            state = reason.get(number, "conflicting_observations")
            offer = eligible.get(number)
            if offer:
                reviewed = offer["recorded_at"]
                origin = offer["origin"]
                if parse_time(witnesses[number - 1]["samples"][0]["at"]) < start:
                    state = "crosses_window_start"
                elif item["edition"] != "domestic":
                    state = "edition_out_of_scope"
                elif offer["ends_at"] and parse_time(offer["ends_at"]) <= stop:
                    state = "expired"
                elif any(offer[k] != "none" for k in ("coupon","member","subsidy")):
                    state = "conditional"
                elif offer["starts_at"] is not None:
                    state = "campaign"
                else:
                    conditions[key] = offer["condition_source"]
                    state = "included"
                    price = offer["reads"][0]["button_fen"]
        counts[state] += 1
        group = (item["region"],item["model"],item["capacity"])
        cells[group].append(dict(watch=key,platform=item["platform"],shop=item["shop"],
                                 brand=item["brand"],variant=item["variant"],selection=item["selection"],
                                 channel=item["channel"],sku_id=item["sku_id"],pack=item["pack"],
                                 status=state,price_fen=price,origin=origin,reviewed=reviewed,
                                 later_review=bool(reviewed and parse_time(reviewed) >= stop),
                                 observed=latest[key][0].isoformat() if key in latest else None))
    groups = []
    for (region,model,capacity),items in sorted(cells.items()):
        options = defaultdict(list)
        for r in items:
            options[r["brand"],r["variant"],r["pack"],r["selection"]].append(r)
        variants = []
        for (brand,variant,pack,selection), candidates in sorted(options.items()):
            included = [r for r in candidates if r["status"]=="included"]
            mins = {}
            mixed = len({conditions[row["watch"]] for row in included}) > 1
            for row in ([] if mixed else included):
                platform = row["platform"]
                mins[platform] = min(row["price_fen"], mins.get(platform, row["price_fen"]))
            floor = min(mins.values(), default=None)
            variants.append(dict(brand=brand,variant=variant,pack=pack,selection=selection,
                                 tracked=len(candidates), covered=len(included),minimum_fen=floor,minima_fen=mins,
                                 tied=[r["watch"] for r in included if r["price_fen"] == floor]))
            if mixed:
                variants[-1]["hold"] = "mixed_conditions_source"
        only = variants[0] if len(variants) == 1 else None
        groups.append(dict(region=region,model=model,capacity=capacity,tracked=len(items),
                           variants=variants,mixed_options=only is None,
                           covered=sum(v["covered"] for v in variants),
                           minima_fen=only["minima_fen"] if only else {},
                           minimum_fen=only["minimum_fen"] if only else None,
                           tied=only["tied"] if only else [],samples=items))
    return dict(cutoff=cutoff, observed_before=observed_before or cutoff, window_hours=hours,
                window_start=start.isoformat(),
                mode="live" if live else "retrospective", live=live, practice=result["practice"],
                scope="practice_only" if result["practice"] else "local_watchlist_only",
                included_later=sum(row["later_review"] and row["status"]=="included"
                                   for rows in cells.values() for row in rows),
                status=dict(counts), groups=groups, intake=result["counts"])
