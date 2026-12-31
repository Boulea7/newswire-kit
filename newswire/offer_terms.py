"""Locate promotional claims and gates in saved articles. Never infer a checkout total."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from . import offer_math, zol_promos as zol


_NUMBER = r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?"
# Reject substrings of malformed values, ranges, decimal tails and quantities.
_AMOUNT = re.compile(rf"(?<![0-9]至)(?<!元至)(?<![0-9.,，万千￥¥$到≈±＋+~～−-])({_NUMBER})元(?![0-9素件器数据年旦宇起多余左右上下至到约~～−+-])")
_RATE = re.compile(r"(?<![0-9.])[0-9]{1,3}(?:\.[0-9]{1,2})?(?:%|％|折(?!叠))(?:起|封顶)?(?!\s*(?:sRGB|DCI|P3|NTSC|Adobe|色域|亮度|覆盖|功耗|负载|电量|续航|寿命|容量|性能|效率|占比))", re.I)
_THRESHOLD = re.compile(rf"满({_NUMBER})元?(?:立)?减({_NUMBER})元(?![0-9起多余左右上下至约~～+-])")
_RULES = {
    "after_purchase": r"返现|折算|次单|下次|下笔|返后|返券|返还|返[0-9]|晒单|收货后|签收后|京豆|好评|赠送|赠品|赠京东|获赠|E卡|积分抵",
    "preorder": r"预售|定金|订金|尾款|付定|膨胀金",
    "eligibility": r"定向|限量|前[0-9]+名|会员|新客|首购|首单|学生|白条|信用卡|以旧换新|限地区|限城市",
    "subsidy": r"国补|国家补贴|焕新补贴|补贴|补助",
    "coupon": r"券后|优惠券|领券|满减|满[0-9]",
    "bundle": r"套装|多件|双条|双根|买一赠|买[一二三四两]|套包|[2-9]件|搭售|搭配购|组合价",
    "ambiguous": r"假设|假如|预计|约为|大约|大概|预估|不含|不参加|无效|取消|至多|最高可|未享|不适用|不再|不支持|并非|"
                 r"不能|不可|不是|无需支付|约[0-9]|[0-9]元起|低于[0-9]|(?:非|未|不)(?:满[0-9]|活动|实付|领券|立减|补贴)",
    "cost": r"分期|每期|每月|月供|[/／]月|[×*xX][0-9]+期|邮费|运费|服务费|手续费|加价|另付|税费|折抵|旧物",
}
_RULES = {k: re.compile(v, re.I) for k, v in _RULES.items()}
_START = re.compile(r"(?:活动(?:标注)?[标售]?价|售价|当前标价|原本|页面标价|页面价格|标价)(?:为|仅为|仅需|是)?$")
_HISTORY = re.compile(r"(?:此前|日常|上次|历史|前次|原价|平时|原先|对比|相比|较)[^，。！；,;0-9]{0,9}$")
_FINAL = re.compile(r"(?:实付(?:价)?|到手(?:价)?|券后价|折后价|低至|就能以)(?:仅需|仅为|只需|仅|为|是|低至)?$")
_CUT = re.compile(r"(?:直接减免|直减|减免|起减|立减|直降|立省|优惠省|减补贴优惠|抵扣|减价|减去|减)$")
_REWARD = re.compile(r"返(?:还)?(?:京豆|现金)?$|获赠$|赠送$")


def _span(p, m, kind):
    return dict(paragraph=p, start=m.start(), end=m.end(), role=kind)


def _terms(n, text):
    spans = []
    bands = []
    for match in _THRESHOLD.finditer(text):
        if match.start() and text[match.start()-1] in "不未":
            continue
        spans.append(dict(**_span(n, match, "threshold"), floor_fen=offer_math._fen(match[1]+"元"),
                          off_fen=offer_math._fen(match[2]+"元")))
        bands.append((match.start(), match.end()))
    rates = [m for m in _RATE.finditer(text) if not re.search(
        r"(?:性能|续航|电量|亮度|速度|色域|效率|占比|负载|功耗|容量|准确率|寿命)(?:[提高升级快降低至约达为涨幅减少了超越]{0,6})$",
        text[max(0, m.start()-14):m.start()])]
    for m in rates:
        spans.append(dict(**_span(n, m, "rate"), label=m[0]))
    for m in _AMOUNT.finditer(text):
        if any(a <= m.start() < b for a, b in bands):
            continue
        before = text[max(0, m.start()-16):m.start()]
        after = text[m.end():m.end()+10]
        if re.search(r"不超过$|上限(?:为)?$|封顶(?:为)?$|最高(?:可达|补贴|可减)?$", before):
            kind = "cap"
        elif re.search(r"(?:到手|实付|折后)价?(?:约为|大约|大概|预估|约)$", before):
            kind = "estimate"
        elif re.search(r"(?:过去|历史|近[0-9]+天).{0,9}(?:最低|最高)价(?:位)?(?:为)?$", before):
            kind = "reference"
        elif _REWARD.search(before) or after.startswith(("京豆", "购物卡", "礼品卡", "积分", "红包", "代金券", "消费券", "券", "E卡")):
            kind = "reward"
        elif _HISTORY.search(before):
            kind = "reference"
        elif _FINAL.search(before):
            kind = "claim"
        elif _CUT.search(before) or (before.endswith("叠加") and after.startswith(("会员礼金", "首购礼金"))):
            kind = "reduction"
        elif _START.search(before):
            kind = "asking"
        else:
            kind = "unclassified"
        spans.append(dict(**_span(n, m, kind), fen=offer_math._fen(m[0])))
    return sorted(spans, key=lambda item: item["start"])


def inspect(paragraphs, *, title=""):
    """Paragraphs are plain, whitespace-normalised strings from the original article."""
    if (not isinstance(paragraphs, list) or len(paragraphs) > 200
            or any(not isinstance(p, str) or len(p) > 8192 for p in paragraphs)
            or sum(map(len, paragraphs)) > 60_000):
        raise ValueError("unexpected text shape")
    fields = []
    if not isinstance(title, str) or len(title) > 300:
        raise ValueError("unexpected title")
    flags = {name: _span(0, found, name) for name, rx in _RULES.items()
             if (found := rx.search(title))}
    for n, p in enumerate(paragraphs, 1):
        if "元" in p or _RATE.search(p):
            fields.extend(_terms(n, p))
        for name, rx in _RULES.items():
            if found := rx.search(p):
                flags.setdefault(name, _span(n, found, name))
    if len(fields) > 96:
        raise ValueError("too many amounts")
    result = dict(gates=list(flags.values()), spans=fields, check="incomplete")
    roles = {}
    for f in fields:
        roles.setdefault(f["role"], []).append(f)
    # This is an audit of a paragraph, never a link between the card and a SKU.
    if "reward" in roles or "after_purchase" in flags:
        return dict(result, check="non_cash_or_delayed")
    if "estimate" in roles or "cap" in roles or any(
            g in flags for g in ("ambiguous", "cost", "bundle", "preorder")):
        return dict(result, check="needs_context")
    if (len(roles.get("asking", [])) != 1 or len(roles.get("claim", [])) != 1
            or "unclassified" in roles or len({x["paragraph"] for x in fields}) != 1):
        return result
    cuts = roles.get("reduction", [])
    coupons = roles.get("threshold", [])
    rates = roles.get("rate", [])
    start, end = roles["asking"][0], roles["claim"][0]
    base, final = start["fen"], end["fen"]
    text = paragraphs[start["paragraph"]-1]
    if (len(cuts) > 1 or len(coupons) > 1 or not (cuts or coupons)
            or start["end"] >= end["start"] or not 0 < final < base
            or any(c["floor_fen"] > base or not c["floor_fen"] for c in coupons)
            or len(rates) > len(cuts) or text.count("下单1件") != 1
            or "下单1件" not in text[start["end"]:end["start"]]
            or re.search(r"或可|任选|二选一|限[购量]|每满|最多|封顶|上限|第二件|[0-9]件起|任选其一", text)):
        return dict(result, check="needs_context")
    if coupons and cuts and "叠加" not in text[start["end"]:end["start"]]:
        return dict(result, check="needs_context")
    if any(not start["end"] <= f["start"] < end["start"] for f in cuts + coupons + rates):
        return dict(result, check="needs_context")
    delta = sum(f["fen"] for f in cuts) + sum(f["off_fen"] for f in coupons)
    if not 0 < delta < base or any(f["fen"] == 0 for f in cuts) or any(f["off_fen"] == 0 for f in coupons):
        return result
    return dict(result, check="listed_amounts_only", residual_fen=base - delta - final)


def review(root, pin):
    result = offer_math.analyze(root, pin, isolate=True)
    rows = []
    for page, (meta, text) in zip(result["pages"], zol._pages(root), strict=True):
        zol._require(page["file"] == meta["file"], "page changed")
        info = dict(file=page["file"], sha256=meta["sha256"], source=meta["source"],
                    prior_status=page["status"])
        if page["status"] in {"listing", "unsupported_article"}:
            rows.append(dict(info, check="not_parsed"))
            continue
        article = zol._Article()
        article.feed(text)
        article.close()
        parsed = article.result()
        info["published_local"] = parsed["published_local"]
        if (parsed["kind"] != "purchase_card" or parsed["system"] or parsed["multiple_products"]
                or len(parsed["cards"]) != 1 or parsed["rejected_links"] or parsed["body_links"]):
            rows.append(dict(info, check="attribution_uncertain"))
            continue
        try:
            data = inspect([zol._clean(p) for p in article.paragraphs], title=parsed["title"])
        except ValueError:
            rows.append(dict(info, check="unsupported_length"))
            continue
        rows.append(dict(info, **data))
    zol._require(offer_math.sha256(zol._read(root/"integrity.json", 128_000)).hexdigest() == pin,
                 "pin changed")
    return dict(evidence="historical_media_only", verified_retail=False, pages=rows)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--pin", required=True)
    args = cli.parse_args(argv)
    try:
        data = review(args.archive, args.pin)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError,
            AssertionError, OverflowError, IndexError):
        cli.error("invalid publisher archive, article or external pin")
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
