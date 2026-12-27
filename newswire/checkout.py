"""Audit a local pre-submit receipt, including blocked and incomplete attempts."""
import argparse
from collections import Counter, defaultdict
import json
import re
from pathlib import Path
from unicodedata import normalize

from . import files, promo_check, witness
from .model import parse_time

FAILURES = {"login", "challenge", "sold_out", "unclear", "personal", "mismatch", "incomplete", "identity_missing", "clock_anomaly"}


def _check(ok):
    if not ok:
        raise ValueError("invalid checkout receipt or inconsistent price breakdown")


ACTUAL = {"actual_sku": "sku_id", "actual_item_id": "item_id", "actual_shop": "shop"}


def _coupon(review, goods, discount):
    conditions = ["".join(normalize("NFKC", review[k]).split()) for k in ("member", "coupon", "subsidy")]
    rules = [v for v in conditions if "满" in v]
    if not rules:
        return
    money = r"¥?([0-9]{1,7}(?:\.[0-9]{1,2})?)元?"
    match = re.fullmatch(f"满{money}[-减]{money}", rules[0])
    if not match or len(rules) != 1:
        raise ValueError("unverified reduction rule")

    def fen(value):
        whole, _, fraction = value.partition(".")
        return int(whole) * 100 + int(fraction.ljust(2, "0"))

    threshold, off = map(fen, match.groups())
    _check(off > 0)
    # Only the arithmetic is observed. Never imply eligibility or scope from a watchlist.
    result = promo_check.check(dict(
        pack_fen=goods, packs=1, claim=dict(basis="goods", amount_fen=goods-discount),
        steps=[dict(id="reduction", kind="reduction", threshold_fen=threshold, off_fen=off)]))
    if "reduction.below_threshold" in result["reasons"]:
        raise ValueError("below_threshold")
    if result["delta_fen"] != 0:
        raise ValueError("discount_mismatch")


def _spec_conflict(product):
    """Compare model and sales-unit tokens without treating part numbers or rates as sizes."""
    def norm(value):
        return normalize("NFKC", value).upper()

    labels = [norm(product[k]) for k in ("model", "variant", "selection")]
    text = "".join("|".join(labels).split())
    if re.search(r"请选择|待选择|未选择|未选定|选择规格|规格不明|待确认|尚未选择", text):
        return True
    for left, right in re.findall(r"(?:数量|购买件数|共)[:：]?([0-9]+|[一二两三四五六七八九十]+)|([0-9]+|[一二两三四五六七八九十]+)(?:件|套|份)(?:装|包)?", text):
        if (left or right) not in ("1", "一"):
            return True
    cold = r"无散热片|不带散热片|无散热马甲|裸盘"
    if re.search(cold, text) and re.search(r"带散热片|含散热片|自带散热|带散热马甲", re.sub(cold, "", text)):
        return True
    models = set()
    gpu = re.search(r"(?:RTX|GTX|RX)\s*[0-9]{4}", labels[0])

    def collect(match):
        key = "".join(match[0].split())
        models.add(re.sub(r"^(RTX|GTX|RX|I[3579]-?)", "", key))
        return " "

    def separate(label):
        clean = re.sub(r"(?<![A-Z0-9])(?:SN\s*[0-9]{3,4}[A-Z]?|(?:RTX|GTX|RX)\s*[0-9]{4}(?:\s*(?:TI|XTX?|D))?(?:\s*(?:SUPER|V2))?|(?:I[3579]-?)?[0-9]{5}(?:KF|KS|K|F))", collect, label)
        return re.sub(r"(?<![A-Z0-9])(?:[2-5]0[5-9]0|[679][0-9][0-9]0)(?:\s*(?:TI|XTX?|D))?(?:\s*(?:SUPER|V2))?(?![0-9]|\s*(?:MHZ|MT|MB|GB|RPM))", collect, clean) if gpu else clean

    def sizes(label):
        pattern = r"(?<![A-Z0-9.])(?:([0-9]+)\s*[×X*]\s*)?([0-9]+(?:\.[0-9]+)?)\s*([MGT])B?(?![A-WYZ]|\s*[/／]\s*(?:S|秒)|\s*每秒)(?:\s*[×X*]\s*([0-9]+))?"
        return {(n, unit, before or after or "1", after if before and after else "1")
                for before, n, unit, after in re.findall(pattern, label)}

    values = [sizes(separate(label)) for label in labels]
    expected = sizes(norm(product["capacity"]))
    # A factory kit is one sale unit. Its multiplier must be visible in the selection.
    if any(count != "1" for _, _, count, _ in expected) and values[2] != expected:
        return True
    return len(models) > 1 or len(expected) > 1 or any(value - expected for value in values)


def _issue(entry, product):
    """Detect conflicting claims. The operator still owns the underlying evidence."""
    v, r = entry.get("verification"), entry["review"]
    if not isinstance(v, dict) or v.keys() != {
        "final_sku", "list_sku", "seller_key", "purchase", "delivery", "spec_verified", "self_verified"
    }:
        return "verification_missing"
    region = product["region"]
    if (not re.fullmatch(r"CN-[1-9][0-9]{5}", region) or region.endswith("00")
            or any(x.get("actual_region") != region for x in entry["witness"]["samples"])):
        return "region_unverified"
    sku = product["sku_id"]
    if v["final_sku"] != sku or v["list_sku"] != (sku if r["list_fen"] is not None else None):
        return "sku_changed"
    if (v["delivery"] is not True or v["spec_verified"] is not True
            or not isinstance(v["seller_key"], str)
            or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", v["seller_key"])
            or v["seller_key"] in {"unknown", "none", "na", "null", "unsure"}
            or type(v["self_verified"]) is not bool):
        return "verification_missing"
    if (not v["self_verified"] and (re.search(r"自营|self[-_]?operated", product["shop"]+"/"+product["channel"], re.I)
                                    or product["channel"].lower() in ("self", "direct"))):
        return "seller_unverified"

    def compact(value):
        return "".join(normalize("NFKC", value).upper().split())

    labels = [compact(product[k]) for k in ("model", "variant", "selection", "channel")]
    text = "/".join(labels)
    details = [compact(r[k]) for k in ("member", "coupon", "subsidy")]
    channel = compact(product["channel"])
    markers = r"会员|拼单|拼团|成团|人团|人拼|拼购|拼价|团长|拼着买|开团|参团|团购|团价|直播|新客|新人|首单|专享|补贴|券后|粉丝|百亿|支付立减|满减|限时|专属|VIP"
    restricted = re.search(r"(?:^|[-_])(?:PLUS|MEMBER|COUPON|GROUP|SUBSIDY)(?:$|[-_])", channel)
    if (v["purchase"] not in ("single", "conditional")
            or (not r["starts_at"] and (v["purchase"] != "single" or restricted or re.search(markers, text)))
            or any("SKU" in value for value in details)):
        return "terms_unverified"
    payment = r"定金|订金|预售|尾款|首付|月供|月付|每期|分期|[0-9]+期|元/月|以旧换新|换购|抵扣价|PRE[-_]?(?:SALE|ORDER)|DEPOSIT|INSTAL{1,2}MENT|MONTHLY"
    if (any(re.search(payment, value) for value in labels + details)
            or (not r["starts_at"] and re.search(r"券|满¥?[0-9]|[0-9.]+折|立减|PLUS(?:价|专享|会员)|限购|仅限|秒杀", text))):
        return "terms_unverified"
    if _spec_conflict(product):
        return "spec_conflict"
    return None


def _validate(entry, catalog, practice, v2, v3):
    _check(isinstance(entry, dict) and entry.keys() == {"witness", "review", "failure", "parts"} | ({"verification"} if v3 else set()))
    w, r, reason, parts = (entry[k] for k in ("witness", "review", "failure", "parts"))
    _check(isinstance(w, dict) and w.keys() == witness.CAPTURE | {"product"})
    _check(w["via"] == "manual" and type(w["v"]) is int and w["v"] == 2)
    _check(isinstance(r, dict) and isinstance(r.get("watch"), str) and r["watch"] in catalog)
    product = catalog[r["watch"]]
    _check(witness._same_product(w["product"], product) and witness._same_product(r.get("product"), product))
    _check(w["platform"] == product["platform"] and w["evidence"] == r.get("evidence"))
    prefix = "practice-" if practice else "manual-"
    _check(witness._id(w["evidence"]) and w["evidence"].startswith(prefix))
    observed = parse_time(w["observed_at"])
    _check(parse_time(r.get("checked_at")) >= observed)
    _check(isinstance(w["samples"], list) and len(w["samples"]) <= 2)
    keys = witness.SAMPLE | ACTUAL.keys() if v2 else witness.SAMPLE
    if v3:
        keys = keys | {"actual_region"}
    for s in w["samples"]:
        _check(isinstance(s, dict) and s.keys() == keys and parse_time(s["at"]) <= observed)
        if v2:
            _check(all(s[k] == product[target] and witness.known_product_label(s[k])
                       for k, target in ACTUAL.items()))
        _check(s["selection"] == product["selection"] and s["stock"] in ("in_stock", "sold_out", "unknown"))
        _check(all(v is None or witness._positive(v) for v in (s["button_fen"], s["top_fen"])))
    if reason is not None:
        _check(not v3 or entry["verification"] is None)
        _check(isinstance(reason, str) and reason in FAILURES and parts is None)
        _check(r.keys() == {"watch", "evidence", "product", "checked_at", "approved"}
               and r["approved"] is False)
        return
    _check(r.keys() == witness.CHECKS and r["approved"] is True and r["origin"] == "captured"
           and r["condition_source"] == "checkout")
    _check(all(witness._text(r[k]) for k in ("member", "coupon", "subsidy")))
    _check(isinstance(parts, dict) and parts.keys() == {"goods_fen", "discount_fen"})
    goods, discount, fee = parts["goods_fen"], parts["discount_fen"], r["shipping_fen"]
    _check(witness._positive(goods) and type(discount) is int and 0 <= discount < goods)
    _check(type(fee) is int and fee >= 0 and goods - discount + fee == r["confirmed_total_fen"])
    conditional = any(r[k] != "none" for k in ("member", "coupon", "subsidy"))
    _check(not discount or conditional)
    _check(conditional == bool(r["starts_at"] or r["ends_at"]))
    if conditional:
        _check(parse_time(r["starts_at"]) < parse_time(r["ends_at"]))
        if v2 or practice:
            _coupon(r, goods, discount)


def report(batch, cutoff, *, start_at=None):
    """Keep failed attempts on the timeline so an old low cannot carry forward."""
    _check(isinstance(batch, dict))
    v3 = batch.get("schema") == "checkout-v3"
    _check(batch.keys() == {"schema", "watchlist", "practice", "entries"} | ({"clock_unsafe"} if v3 else set()))
    _check(not v3 or (type(batch["clock_unsafe"]) is bool and batch["practice"] is False))
    _check(batch["schema"] in ("checkout-v1", "checkout-v2", "checkout-v3"))
    _check(isinstance(batch["watchlist"], list) and batch["watchlist"])
    _check(isinstance(batch["entries"], list) and batch["entries"])
    catalog = witness.catalog(batch["watchlist"])
    practice = any(witness._practice(row) for row in catalog.values())
    _check(batch["practice"] is practice)
    v2 = v3 or batch["schema"] == "checkout-v2"
    legacy = not practice and not v3
    rows, reviews, failures = [], [], Counter()
    notes = {}
    stop = parse_time(cutoff)
    channels = defaultdict(set)
    previous = None
    clock_error = batch.get("clock_unsafe", False)
    sellers = {}
    for entry in batch["entries"]:
        _validate(entry, catalog, practice, v2, v3)
        w, r = entry["witness"], entry["review"]
        checked = parse_time(r["checked_at"])
        if v3 and parse_time(w["observed_at"]) < stop:
            item = catalog[r["watch"]]
            for field in ("item_id", "shop"):
                channels[item["platform"], item["region"], item["sku_id"], field, item[field]].add(r["watch"])
            first = parse_time(w["samples"][0]["at"] if w["samples"] else w["observed_at"])
            if (previous and first < previous) or entry["failure"] == "clock_anomaly":
                clock_error = True
            previous = checked
    repeated = {watch for group in channels.values() if len(group) > 1 for watch in group}
    for entry in batch["entries"]:
        w, r, reason = entry["witness"], entry["review"], entry["failure"]
        if v2:
            # Project to the shared witness format only after verifying the actual IDs.
            w = dict(w, samples=[{k: s[k] for k in witness.SAMPLE} for s in w["samples"]])
        if not reason and not practice:
            if legacy:
                reason = "legacy_verification_missing" if v2 else "legacy_identity_missing"
            elif clock_error:
                reason = "clock_anomaly"
            elif r["watch"] in repeated:
                reason = "duplicate_channel"
            else:
                reason = _issue(entry, catalog[r["watch"]])
            if reason:
                r = dict(r, approved=False)
            else:
                sellers[r["watch"], parse_time(w["observed_at"])] = entry["verification"]["seller_key"]
        rows.append(w)
        reviews.append(r)
        if reason and parse_time(r["checked_at"]) < stop:
            failures[reason] += 1
            notes[r["watch"], parse_time(w["observed_at"])] = reason
    result = witness.board(rows, reviews, batch["watchlist"], cutoff=cutoff, start_at=start_at)
    if legacy:
        result["warning"] = "旧版正式收据缺少区县或购买条件等复核信息，仅留待核，请重新观察。"
    if clock_error:
        result["warning"] = "时钟异常，整批待核。校时后重新观察。"
    for group in result["groups"]:
        distinct = defaultdict(set)
        for sample in group["samples"]:
            if v3 and sample["status"] == "included":
                key = (sample["brand"], sample["variant"], sample["pack"], sample["selection"])
                distinct[key].add(sellers[sample["watch"], parse_time(sample["observed"])])
            if sample["observed"] and sample["status"] != "conflicting_observations":
                reason = notes.get((sample["watch"], parse_time(sample["observed"])))
                if reason:
                    sample["failure"] = reason
        if v3:
            for option in group["variants"]:
                key = (option["brand"], option["variant"], option["pack"], option["selection"])
                option["distinct_sellers"] = len(distinct[key])
    result["failures_before_cutoff"] = dict(failures)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--start-at", help="narrow the last 24 hours from this inclusive timestamp")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        with args.receipt.open("rb") as fp:
            data = fp.read(16_777_217)
        _check(len(data) < 16_777_217)
        out = report(files.decode(data.decode("utf-8-sig")), args.cutoff, start_at=args.start_at)
        if args.out.exists() or args.out.is_symlink():
            parser.error("choose a new output path")
        files.save(args.out, out)
        summary = ("scope", "status", "failures_before_cutoff", "warning")
        print(json.dumps({k: out[k] for k in summary if k in out}, ensure_ascii=False))
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
