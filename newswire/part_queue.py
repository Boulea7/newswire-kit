"""Make a short, offline component review queue. A title match is never a verified offer."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from . import memory_pair
from .display_cards import instant, need, read_manifest, report, unique

# Deliberately narrow grammar. Unknown catalogue families and incomplete keywords go to a human.
MODELS = {
    "ssd": r"(?:(?:980|990|9100)[\s-]*PRO(?:[\s-]*PLUS)?|990[\s-]*EVO(?:[\s-]*PLUS)?|"
           r"SN[\s-]*(?:580|770|850X?|7100|8100)|GM[\s-]*7(?:[\s-]*PRO)?|TI[\s-]*(?:PLUS[\s-]*)?(?:600|5000|7100))",
    "gpu": r"(?:RTX[\s-]*5090[\s-]*D(?:[\s-]*V2)?|ARC[\s-]*B(?:570|580)|"
           r"(?:RTX|GTX)[\s-]*[1-5]\d{3}(?:[\s-]*TI)?(?:[\s-]*SUPER)?|"
           r"RX[\s-]*[5-9]\d{3}(?:[\s-]*(?:XTX?|GRE))?)",
    "cpu": r"(?:(?:245|265)KF?(?![\s-]*PLUS)|(?:270K|250KF?)[\s-]*PLUS|"
           r"1[0-4]\d{3}(?:KF|K|F|KS|T)?|[579]\d{3}(?:X3D|XT|X|F|G))",
}
PRODUCT = re.compile(r"(?<![A-Z0-9])(?:" + "|".join(
    f"(?P<{key}>{expr})" for key, expr in MODELS.items()
) + r")(?![A-Z0-9])")
HINTS = {"gpu": r"显卡|GEFORCE|RADEON|GDDR[567]", "ssd": r"SSD|固态|NVME|M\.?2", "cpu": r"CPU|处理器|锐龙|酷睿"}
UNITS = re.compile(r"(?<![0-9.])([0-9]{1,4})(?:\.0)?\s*([TG])B?(?=$|[^A-Z0-9]|SSD|NVME|PCIE|GDDR|DDR)")
STOP = re.compile(r"电热|水瓶|水壶|整机|主机(?:套装|电脑|全套)|电脑全套|板[+ ]?U|主板套装|"
                  r"拆机|二手|租赁|回收|维修|翻新|订金|定金|补差|支架|硬盘盒|散热片|"
                  r"转接卡|水冷头|背板|延长线|保护套|贴纸|空盒|不含显卡|[挡档][板片条]|导热垫|硅脂|"
                  r"风扇罩|风扇配件|替换风扇|风扇壳|排线|螺丝|外壳|散热器底座|^适[用配]|^专[用为]")
BINS = ("魔刃", "圣刃", "金属大师", "无双", "星曜", "战斧", "火神", "烈焰战神", "雪豹", "雪鹰",
        "红魔", "暗黑犬", "游荡者", "猎鹰", "魔鹰", "风魔", "脉动", "超白金")
# Count manufacturers once, even when both the Chinese and English names occur.
GPU_BRANDS = tuple(re.compile(pattern, re.ASCII) for pattern in (
    r"华硕|\bASUS\b", r"微星|\bMSI\b", r"技嘉|\bGIGABYTE\b", r"七彩虹|\bCOLORFUL\b",
    r"索泰|\bZOTAC\b", r"影驰|\bGALAX\b", r"映众|\bINNO3D\b", r"耕升|\bGAINWARD\b",
    r"撼讯|\bPOWERCOLOR\b", r"万丽|\bMANLI\b", r"必恩威|\bPNY\b", r"蓝宝石|\bSAPPHIRE\b", r"讯景|\bXFX\b",
))
OFFER = re.compile(r"补贴|[领用抵]券|券后|返[现卡]|以旧换新|限地区|会员价|学生价|拼团")
CHOICE = re.compile(r"[/、|]|"
                    r"多款|多种|可选|随机|二选一|任选|混发|[1-9]\s*[代系]?\s*[/、]\s*I[3579]")


def norm(s):
    return unicodedata.normalize("NFKC", s).strip().upper()


def token(s):
    return re.sub(r"[\s-]+", "", norm(s))


def model(s):
    # Query syntax is stricter than title syntax. Do not match arbitrary text inside a query.
    q = re.sub(r"^(?:三星|致态|宏碁|西数|英特尔|INTEL|AMD)\s*", "", norm(s))
    q = re.sub(r"^(?:I[3579]|R[3579])[\s-]+", "", q)
    hit = PRODUCT.fullmatch(q)
    return (hit.lastgroup, token(hit[0])) if hit else None


def search_params(url):
    params = parse_qsl(urlsplit(url).query, keep_blank_values=True, max_num_fields=24)
    need(len(dict(params)) == len(params), "duplicate filter")
    return dict(params)


def component(query):
    item = model(query.get("kw", ""))
    return item if item and query.get("category", item[0]) == item[0] else None


def target(url):
    return component(search_params(url))


def checks(item, row):
    kind, wanted = item
    title, spec = norm(row["title"]), norm(row["spec"])
    body = title + " " + spec
    issues = set(row["hold"])
    if STOP.search(body):
        issues.add("other_product_or_condition")
    if OFFER.search(body):
        issues.add("promotion_conditions")
    if kind == "gpu" and (sum(word in body for word in BINS) > 1
                          or sum(bool(brand.search(body)) for brand in GPU_BRANDS) > 1):
        issues.add("assortment")
    if CHOICE.search(re.sub(r"(?<=B)/S\b", "", body)):
        issues.add("assortment")
    if not re.search(HINTS[kind], body):
        issues.add("no_type_cue")
    names = {token(m[0]) for m in PRODUCT.finditer(body)}
    if wanted not in names:
        issues.add("missing_exact_model")
    if names - {wanted}:
        issues.add("other_model")
    sizes = {(int(n), u) for n, u in UNITS.findall(body)}
    if kind != "cpu":
        if not sizes:
            issues.add("no_capacity")
        elif len(sizes) > 1:
            issues.add("multiple_capacities")
    return sorted(issues)


def identity(row):
    return tuple(row[k] for k in ("platform", "shop", "title", "spec"))


def watch_rows(prior, data, first):
    """A private prior display file is a ranking hint. It cannot clear a failed check."""
    need(isinstance(prior, dict) and prior.get("kind") == "listing_leads_only", "expected display_cards report")
    pages = prior["pages"]
    need(isinstance(pages, list) and pages, "missing baseline pages")
    latest = max(instant(p["available"]) for p in pages)
    need(latest < first and latest.date() < first.date(), "baseline must precede the new run")
    old, positions = {}, {}
    for i, row in enumerate(prior["rows"]):
        if row["hold"]:
            continue
        k = identity(row)
        cents, stamp = row["price_fen"], instant(row["observed"])
        need(k not in old and all(isinstance(s, str) for s in k) and all(k[:3]), "bad baseline identity")
        need(type(cents) is int and 0 < cents < 1_000_000_000 and stamp <= latest, "bad baseline price or time")
        old[k] = cents
        positions[k] = i
    need(len(old) <= 5000, "narrow the watchlist")
    found = {identity(row): row for row in data["rows"]}
    output, moved = [], set()
    for k, cents in old.items():
        row = found.get(k)
        state = "absent"
        if row:
            if row["hold"]:
                state = "held"
            elif row["price_fen"] != cents:
                state = "changed"
                moved.add(k)
            else:
                state = "same"
        output.append(dict(previous_row=positions[k], state=state, refs=row["appearances"] if row else []))
    return output, moved


def interleave(groups):
    return [group[n] for n in range(max(map(len, groups))) for group in groups if n < len(group)]


def shortlist(pages, limit=3, prior=None):
    need(type(limit) is int and 1 <= limit <= 20, "limit must be 1..20")
    return _queue(pages, limit, prior)


def review_pool(pages):
    """Keep the entire model-matched pool for offline checks, before limiting the reader."""
    return _queue(pages, None, None)


def _queue(pages, limit, prior):
    data = report(pages)
    watch, moved = [], set()
    if prior is not None:
        watch, moved = watch_rows(prior, data, min(instant(p["received"]) for p in pages))
    params = [search_params(p["url"]) for p in pages]
    targets = [component(query) for query in params]
    kits = [memory_pair.filters(p["url"]) for p in pages]
    per_model = defaultdict(list)
    statuses = Counter()
    audits = []
    descriptions = defaultdict(set)
    for row in data["rows"]:
        if not row["hold"]:
            descriptions[norm(row["title"]), norm(row["spec"])].add(row["price_fen"])
    for row in data["rows"]:
        wanted = {targets[i] for i, _ in row["appearances"]} - {None}
        key = next(iter(wanted)) if len(wanted) == 1 else None
        selectors = {kits[i] for i, _ in row["appearances"]}
        size = None
        if selectors != {None}:
            body = norm(row["title"] + " " + row["spec"])
            pair, flags = memory_pair.match(selectors, body, row["platform"])
            flags.update(row["hold"])
            if STOP.search(body):
                flags.add("other_product_or_condition")
            if OFFER.search(body):
                flags.add("promotion_conditions")
            if CHOICE.search(re.sub(r"MT/S(?![A-Z])", "MT", body)):
                flags.add("assortment")
            problems = sorted(flags)
            if pair:
                name, size = pair
        elif not key:
            problems = ["cross_query" if wanted else "unsupported_search"]
        else:
            name = key[1]
            problems = checks(key, row)
            if any(params[i].get("platform", row["platform"]) != row["platform"] for i, _ in row["appearances"]):
                problems.append("platform_mismatch")
            capacity = UNITS.search(norm(row["title"] + " " + row["spec"]))
            size = "".join(capacity.groups()) if capacity and key[0] != "cpu" else None
        if selectors != {None} or key:
            amounts = descriptions[norm(row["title"]), norm(row["spec"])]
            if amounts and 4 * max(amounts) >= 5 * min(amounts):
                # This trigger only requests a variant check. It does not assert an incorrect price.
                problems.append("description_spread")
        if not row["hold"]:
            statuses.update(problems)
        note = dict(refs=row["appearances"], reasons=problems)
        if problems:
            audits.append(note)
            continue
        per_model[name].append(dict(platform=row["platform"], capacity_hint=size,
                                      moved=identity(row) in moved, observed=row["observed"],
                                      display_fen=row["price_fen"], refs=note["refs"]))
    # Within a platform and capacity, rotate through shops in order of their newest listing.
    picks = {}
    for name, pool in sorted(per_model.items()):
        groups = defaultdict(lambda: defaultdict(list))
        for row in sorted(pool, key=lambda x: datetime.fromisoformat(x["observed"]), reverse=True):
            i, j = row["refs"][0]
            shop = norm(pages[i]["cards"][j]["shop"])
            groups[row["platform"], row["capacity_hint"]][shop].append(row)
        ranked = interleave([interleave(shops.values()) for shops in groups.values()])
        ranked.sort(key=lambda r: not r["moved"])
        picks[name] = ranked[:limit]
    active = {tuple(row["refs"][0]) for group in picks.values() for row in group}
    for entry in watch:
        entry["picked"] = bool(entry["refs"] and tuple(entry["refs"][0]) in active)
    return dict(kind="review_only", watch_counts=dict(Counter(r["state"] for r in watch)), watch=watch, cutoff=pages[0]["cutoff"], cards=data["cards"],
                distinct=data["distinct"], same_day_display=data["same_day_display"],
                gated=[n for n, p in enumerate(pages) if p.get("hold")],
                exclusions_among_same_day=dict(sorted(statuses.items())),
                candidates=sum(map(len, per_model.values())), verified_checkout=0, picks=picks,
                omitted_by_limit={k: len(v) - limit for k, v in per_model.items()
                                  if limit is not None and len(v) > limit},
                held=audits)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifests", type=Path, nargs="+")
    p.add_argument("--cutoff", required=True)
    p.add_argument("--limit", type=int, default=3, help="maximum references per model, 1..20")
    p.add_argument("--prior", type=Path, help="earlier private display_cards report, used for routing only")
    p.add_argument("--audit", action="store_true", help="include refused row references and reasons")
    a = p.parse_args()
    need(len({m.resolve() for m in a.manifests}) == len(a.manifests), "duplicate run")
    pages = [page for path in a.manifests for page in read_manifest(path, a.cutoff)]
    prior = json.loads(a.prior.read_text(encoding="utf8"), object_pairs_hook=unique) if a.prior else None
    result = shortlist(pages, a.limit, prior)
    if not a.audit:
        del result["held"]
        result["watch"] = [x for x in result["watch"] if x["state"] == "changed"]
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
