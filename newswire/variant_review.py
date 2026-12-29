"""Triage visible component cards against a requested variant. Offline, no offer or price claims."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from .display_cards import instant, need, unique
from .part_queue import UNITS, checks, model, norm

LABEL = re.compile(r"\d+\s*(?:件|个|片|条)\s*/\s*包装单位")
CONDITION = re.compile(r"预估|参考价|券后|首单|新客|新人|会员|(?<![A-Z])PLUS(?![A-Z])|满减|换新|订金|返利")
PLATFORMS = {"tb", "jd", "pdd", "dy", "multi"}
GENERIC = {"平台未提供", "自营", "京东自营", "京东商城", "京东第三方店铺", "京东专营店", "第三方店铺",
           "京东", "淘宝", "天猫", "拼多多", "抖音", "未知"}


def clean(value):
    need(isinstance(value, str) and len(value) <= 2048, "expected short visible text")
    return " ".join(norm(value).split())


def marker(text, word):
    # Preserve ASCII word boundaries, including OC vs SOC and DUO vs DUO2.
    left = r"(?<![A-Z0-9])" if word[0].isascii() else ""
    right = r"(?![A-Z0-9])" if word[-1].isascii() else ""
    return bool(re.search(left + re.escape(word) + right, text))


def words(values):
    need(isinstance(values, list) and len(values) <= 16, "expected a short label list")
    names = [clean(t) for t in values]
    need(all(names) and all(len(n) <= 80 for n in names), "empty or long label")
    return set(names)


def alternatives(wanted, body, flags):
    # Brand and series names often occur in concatenated marketplace titles.
    # One product brand plus a chip vendor (e.g. GeForce) is not a second board.
    board_brands = ("七彩虹", "华硕", "微星", "影驰", "技嘉", "索泰", "铭瑄", "映众", "耕升", "蓝宝石", "撼讯", "华擎")
    if wanted[0] == "gpu":
        series = ("战斧", "ULTRA", "魔刃", "金属大师", "雪豹", "圣刃", "火神", "星曜", "雪鹰", "无双")
        if sum(word in body for word in board_brands) > 1 or sum(word in body for word in series) > 1:
            flags.add("assortment")
        if re.search(r"(?<!\d)\d{1,2}\s*G(?:B)?\s*[,，/或及]\s*\d{1,2}(?!\d)", body):
            flags.add("multiple_capacities")
    if re.search(r"(?:不含|非(?!常)|无货|无保|不带|不支持|仅限|适用|替用|替换|代用|通用型|同款外壳|改装|矿卡|维修|故障|风扇组|水冷排|延保)", body):
        flags.add("other_product_or_condition")


def classify(query, entries, cutoff):
    """Return positions only. Preserve repeated sightings without counting them as stores."""
    end = instant(cutoff)
    need(isinstance(query, dict) and query.keys() <= {"model", "capacity", "require", "exclude"},
         "unsupported query")
    wanted = model(clean(query["model"]))
    need(wanted is not None and wanted[0] in ("gpu", "ssd"), "expected a known GPU or SSD model")
    cap = re.fullmatch(r"([1-9]\d{0,3})([GT])B?", clean(query["capacity"]))
    need(cap is not None, "one capacity required, e.g. 8G or 2TB")
    asked = int(cap[1]), cap[2]
    required, excluded = words(query["require"]), words(query.get("exclude", []))
    need(required and not required & excluded, "need unambiguous variant labels")
    need(isinstance(entries, list) and len(entries) <= 5000, "narrow the card list")
    groups = {}
    figures = defaultdict(set)
    for pos, raw in enumerate(entries):
        need(isinstance(raw, dict), "expected card")
        platform = raw["platform"]
        need(platform in PLATFORMS, "unexpected platform")
        title = clean(raw["title"])
        spec = clean(raw["spec"])
        shop = clean(raw["shop"])
        terms = clean(raw.get("terms", ""))
        need(title, "missing title")
        # The timestamp must describe the source's quote, never local fetch time.
        stamp = instant(raw["observed"]) if raw["observed"] is not None else None
        cents = raw["price_fen"]
        need(cents is None or (type(cents) is int and 0 < cents < 10**9), "bad display amount")
        flags = set()
        need(isinstance(raw["hold"], list) and all(isinstance(t, str) and t for t in raw["hold"]),
             "missing upstream disposition")
        if raw["hold"]:
            flags.add("source_hold")
        if not shop or shop in GENERIC or "第三方店铺" in shop:
            flags.add("unknown_store")
        if platform == "multi":
            flags.add("mixed_platform")
        if stamp is None:
            flags.add("unknown_time")
        elif stamp > end:
            flags.add("future")
        elif stamp.date() != end.date():
            flags.add("different_day")
        if cents is None:
            flags.add("missing_amount")
        if CONDITION.search(terms) or re.search(r'会员|返利|补贴|新客|优惠券|专享|预估|券后|PLUS价',title+spec):
            flags.add("price_condition")
        if LABEL.search(spec):
            flags.add("package_label")
        # Never use an inferred pack count as a chip model, or the query as product evidence.
        body = title + " " + spec
        flags.update(checks(wanted, dict(title=title, spec=spec, hold=[])))
        alternatives(wanted, body, flags)
        sizes = {(int(n), unit) for n, unit in UNITS.findall(body)}
        if asked not in sizes:
            flags.add("wrong_or_missing_capacity")
        if any(not marker(body, label) for label in required):
            flags.add("incomplete_variant")
        if any(marker(body, label) for label in excluded):
            flags.add("excluded_variant")
        key = platform, shop, title, spec
        # This intentionally records ambiguity across sightings, even if either
        # one on its own might have qualified for follow-up.
        figures[key].add((cents, stamp, terms))
        refs, reasons = groups.setdefault(key, ([], set()))
        refs.append(pos)
        reasons.update(flags)
    counts = Counter()
    review, held = [], []
    for key, (refs, flags) in groups.items():
        if len(figures[key]) > 1:
            flags.add("display_conflict")
        if flags:
            counts.update(flags)
            held.append(dict(refs=refs, reasons=sorted(flags)))
        else:
            review.append(refs)
    return dict(kind="review_only", cards=len(entries), descriptions=len(groups),
                review=review, held=held, reasons=dict(sorted(counts.items())),
                verified_checkout=0)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("request", type=Path, help="Local JSON with model, capacity and required labels")
    p.add_argument("cards", type=Path, help="display_cards report or a local array of visible records")
    p.add_argument("--cutoff", required=True)
    p.add_argument("--audit", action="store_true", help="include held positions and reasons")
    a = p.parse_args()
    request, data = (json.loads(x.read_text(encoding="utf-8"), object_pairs_hook=unique)
                     for x in (a.request, a.cards))
    if isinstance(data, dict):
        need(data.get("kind") == "listing_leads_only" and data["pages"]
             and all(instant(page["received"]) <= instant(page["available"]) <= instant(a.cutoff)
                     and instant(page["cutoff"]) == instant(a.cutoff) for page in data["pages"]),
             "use eligible display cards with the same cutoff")
        data = data["rows"]
    result = classify(request, data, a.cutoff)
    if not a.audit:
        del result["held"]
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
