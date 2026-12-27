"""Conservative, local-only triage of ButtonScan output. No purchase or approval."""

import argparse
from collections import Counter
import json
import re
import sys

BLOCK = {"售罄", "抢光", "售完", "缺货", "无货", "补货", "到货通知", "不可选", "选择规格",
         "请选择", "暂不可", "已下架", "库存不足", "不可购买"}
OTHER = {"会员", "拼团", "成团", "人团", "人拼", "拼购", "拼价", "团长", "拼着买", "专属", "满减", "限时", "团购", "团价", "参团", "直播", "专享", "新客", "新人", "首单", "粉丝", "补贴", "券后", "立即购买", "立即拼单", "单独购买", "发起拼单", "参与拼单", "拼单", "单买", "单价",
         "定金", "分期", "每月", "预售", "月供", "开团"}
MONEY = re.compile(r"[¥￥]([1-9][0-9]{0,5}(?:\.[0-9]{1,2})?)")


def fen(token):
    whole, _, fraction = token.partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def marked(row):
    result = []
    for box in row:
        for token in box["prices"]:
            match = MONEY.fullmatch(token)
            if match and box["confidence"] >= 25:
                result.append((fen(match[1]), box["box"]))
            elif token != "1" or result:
                return []
    return result


def decide(scan):
    """Return one unverified button amount or a reason to withhold it."""
    if scan.get("error") or len(scan["passes"]) != 3:
        return None, "decode_or_ocr_error"
    a, b, c = scan["passes"]
    retry = scan.get("retry", [])
    tags = {tag for row in (a, b, c, retry) for box in row for tag in box["labels"]}
    if tags & BLOCK:
        return None, "stock_or_selection_warning"
    if tags & OTHER:
        return None, "other_purchase_terms"
    if not 55 <= scan["redPercent"] <= 85:
        return None, "not_single_red_tray"
    x, y = marked(a), marked(b)
    width = scan["width"]
    h = round(width * 120 / 924)
    if not x or not y:
        # A tighter crop can replace one pass that lost the currency sign.
        # Never vote away a marked conflict or a second marked price.
        z = marked(retry)
        failed = b if x else a
        if (not z or not (x or y) or
                any(t.startswith(("¥", "￥")) for box in failed for t in box["prices"])):
            return None, "missing_or_ambiguous_currency"
        if not x:
            # The enlarged monochrome pass is horizontally inset. Restore
            # full-width coordinates for comparison with the strike.
            inset = (width - int(width * .78)) // 2
            x = [(value, [l + inset, top, r + inset, bottom])
                 for value, (l, top, r, bottom) in y]
        y = z
        # The retry crop starts one eighth of the tray below its top.
        l, top, r, bottom = y[0][1]
        if (abs(r - x[0][1][2]) > width * .035 or bottom - top < h * .22
                or abs(top + bottom + 2*(h//8) - x[0][1][1] - x[0][1][3]) > h * .3):
            return None, "retry_box_conflict"
    if len(x) != len(y) or len(x) > 2:
        return None, "price_count_conflict"
    amount, box = x[0]
    if amount != y[0][0]:
        return None, "price_conflict"
    if not (box[3] - box[1] >= h * .22 and .25 <= (box[1]+box[3]) / (2*h) <= .7):
        return None, "outside_price_band"
    if len(x) == 2:
        if not scan["strike"]:
            return None, "two_prices_no_strike"
        left, right, center, ink = scan["strike"]
        # The reference must be on the right and visibly struck through.
        # Never infer which amount applies merely because one is cheaper.
        if not (.54 < left / width < .79 and .07 < (right-left)/width < .24
                and .32 < center / h < .58 and ink >= 10
                and abs(right - x[1][1][2]) <= width * .025 and amount < x[1][0]):
            return None, "ambiguous_strike"
    elif scan["strike"] or "原价" in tags:
        return None, "unresolved_reference_price"
    # A separate recognition language often preserves a small final digit that
    # the two mixed-language passes miss. Absence is not affirmative evidence.
    numeric = {fen(s) for item in c for tok in item["prices"]
               if re.fullmatch(r"[¥￥]?[1-9][0-9]{0,5}(?:\.[0-9]{1,2})?", tok)
               for s in [tok.lstrip("¥￥")]}
    if amount not in numeric:
        return None, "numeric_pass_not_confirmed"
    # An inset tray can still show a crossed-out offer before a SKU is
    # confirmed. Price geometry alone cannot distinguish this state.
    if len(x) == 2 and scan.get("offset", 0):
        return None, "inset_dual_offer_needs_review"
    return amount, "right_price_struck" if len(x) == 2 else "single_price"


def review(scans):
    counts = Counter(s["image"] for s in scans if s["image"])
    for s in scans:
        image = s["image"]
        amount, reason = decide(s)
        if counts[image] > 1:
            amount, reason = None, "reused_image"
        yield dict(line=s["line"], image_sha256=image or None, candidate_fen=amount,
                   status="candidate" if amount is not None else "review", reason=reason,
                   stock="unknown", approved=False, time_observations=0, independent_images=int(bool(image)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, required=True, help="Expected number of input images, including duplicates")
    args = parser.parse_args()
    try:
        scans = [json.loads(line) for line in sys.stdin]
        if (args.rows <= 0 or len(scans) != args.rows or
                any(s["line"] != i or (s["image"] and not re.fullmatch("[0-9a-f]{64}", s["image"]))
                    for i, s in enumerate(scans, 1))):
            raise ValueError
        output = list(review(scans))
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        parser.error("invalid or incomplete ButtonScan input")
    for row in output:
        print(json.dumps(row, separators=(",", ":")))


if __name__ == "__main__":
    main()
