"""Find public display cards needing a second look. Never compute checkout prices."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import zlib

from . import part_queue as pq
from .display_cards import need

# These are review triggers, not a classifier of fictitious sellers or wrong prices.
REPEATS = re.compile(r"([1-9])\1{4,}")
FORM = re.compile(r"(?<!\d)(2230|2242|2260|2280|22110)(?!\d)")
PLATFORMS = ("jd", "tb", "pdd", "dy")
HARD = ("repeated_digits", "flat_seller", "wide_spread", "format_conflict", "package_conflict",
        "package_ambiguous", "form_ambiguous")
CONDITIONS = ("import_terms", "promotion_terms", "variant_choice", "bundle_terms")
SOFT = ("single_seller", "syndicated_description", "form_missing", "package_missing") + CONDITIONS
# Strip only the separator between two spellings of one manufacturer.
ALIASES = {
    "cpu": (("INTEL", "英特尔"), ("AMD", "超威")),
    "gpu": (("ASUS", "华硕"), ("GIGABYTE", "技嘉"), ("MSI", "微星"), ("COLORFUL", "七彩虹")),
    "ssd": (("SAMSUNG", "三星"), ("WD", "西数"), ("ACER", "宏碁")),
}
SERIES = pq.BINS + ("雪狼", "黑狼", "雪狐", "水神", "星夜", "月白", "曜夜")
PACK = r"散片|散装|散U|TRAY|原盒|盒装|原包|BOXED"


def negative(text, term):
    # Do not resolve a negative statement into a positive configuration.
    return bool(re.search(r"(?:非|不是|并非|不含|不带|不支持|不适用|排除|不选|无|除外|(?<![A-Z])(?:NOT|NO|UN))"
                          rf"[\s:：-]*(?:(?:原厂|零售|M[.]?2)[\s:：-]*)?(?:{term})|(?:{term})\s*(?:除外|不适用|不支持)", text, re.I))


def details(category, text, shop=""):
    alerts = set()
    option = ""
    if category == "ssd":
        formats = set(FORM.findall(text))
        if formats and negative(text, FORM.pattern):
            alerts.add("form_ambiguous")
        elif len(formats) != 1:
            alerts.add("form_missing" if not formats else "format_conflict")
        else:
            option = next(iter(formats))
    if category == "cpu":
        tray = bool(re.search(r"散片|散装|散U|TRAY", text))
        box = bool(re.search(r"原盒|盒装|原包|BOXED", text))
        if negative(text, PACK):
            alerts.add("package_ambiguous")
        elif tray == box:
            alerts.add("package_conflict" if tray else "package_missing")
        else:
            option = "tray" if tray else "box"
    if re.search(r"保税|港版|海外版|日版|海淘|天猫国际|跨境|进口版", text + " " + shop):
        alerts.add("import_terms")
    if "百补" in text or "百补" in shop or pq.OFFER.search(shop):
        alerts.add("promotion_terms")
    if category == "gpu" and sum(word in text for word in SERIES) > 1:
        alerts.add("variant_choice")
    if re.search(r"[两二三双23]件套|搭售|搭配主板|板卡套装|主板\s*[+＋]|[+＋]\s*主板", text):
        alerts.add("bundle_terms")
    return option, alerts


def second_look(pages, held):
    """Near misses stay excluded. Never override source flags or infer a price."""
    found = []
    for note in held:
        if note["reasons"] not in (["assortment"], ["no_type_cue"]):
            continue
        i, j = note["refs"][0]
        raw = pages[i]["cards"][j]
        item = pq.target(pages[i]["url"])
        if not item or raw["hold"]:
            continue
        title = pq.norm(raw["title"])
        if note["reasons"] == ["assortment"]:
            for english, chinese in ALIASES.get(item[0], ()):
                alias = rf"(?<![A-Z0-9]){english}\s*/\s*{chinese}|{chinese}\s*/\s*{english}(?![A-Z0-9])"
                title = re.sub(alias, chinese, title)
            if title == pq.norm(raw["title"]) or pq.checks(item, dict(raw, title=title)):
                continue
            reason = "brand_alias"
        elif (item[0] == "gpu" and note["reasons"] == ["no_type_cue"]
              and sum(bool(p.search(title)) for p in pq.GPU_BRANDS) == 1
              and re.search(r"游戏卡|[单双三]风扇", title)
              and not re.search(r"适配|替换|风扇套|散热器|配件|风扇组", title)):
            reason = "board_cue"
        else:
            continue
        _, flags = details(item[0], title + " " + pq.norm(raw["spec"]), pq.norm(raw["shop"]))
        if not flags.intersection(CONDITIONS + HARD):
            found.append(dict(ref=[i, j], reason=reason))
    return found


def classify(pages):
    """Screen the full pool before applying any per-family reader limit."""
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
            terms = tuple(sorted(signals.intersection(CONDITIONS)))
            bucket = (market, family, observation["capacity_hint"] or "", option)
            identity = (market, seller, amount)
            description = (market, pq.norm(raw["title"]), pq.norm(raw["spec"]))
            row = dict(ref=f"{page}:{card}", bucket=bucket, signals=signals, cents=amount,
                       seller=identity, description=description, terms=terms, observation=observation)
            sellers[identity].add(title)
            copies[description].add(seller)
            groups[bucket, terms].append(row)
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
    return original, records, result


def screen(pages, why=None, offset=0):
    """Compare like-labelled strata only. All output remains preliminary."""
    need(type(offset) is int and 0 <= offset <= 10000 and (why or offset == 0), "bad offset")
    need(why is None or why in HARD + SOFT + ("pause", "all"), "unknown signal")
    _, records, result = classify(pages)
    if why:
        matches = [r for r in records if why == "all" or why in r["signals"] or (why == "pause" and r["pause"])]
        result.update(filter=why, total=len(matches), offset=offset,
                      rows=[dict(ref=r["ref"], group=r["bucket"], pause=r["pause"],
                                 signals=sorted(r["signals"])) for r in matches[offset:offset+8]])
    return result


def main(argv=None):
    from . import public_prices as pp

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
