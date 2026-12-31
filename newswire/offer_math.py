"""Compare literal amounts in a pinned local ZOL archive, without pricing a cart."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from . import zol_promos as zol


_AMOUNT = r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?元(?![素件器数据年旦宇起余多左右上下至到约0-9~～—+-])"
_START = r"活动[标售]?价(?:为|仅需)?"
_CUT = r"(?:直接减免|减免|立减|直降|直减|(?<=起)减)"
_END = r"(?:实付(?:价)?|到手价)(?:仅需|仅为|仅|为|低至)?|低至"
_GIFT = r"(?:首购礼金|会员礼金)"
_ROLES = re.compile(
    rf"(?P<start>{_START})|(?P<original>原价)|(?P<cut>{_CUT}|立省)|(?P<claim>{_END})|(?P<gift>叠加)(?={_AMOUNT}{_GIFT})"
)
_MONEY = re.compile(_AMOUNT)
_TERMS = re.compile(r"首购|首单|新客|会员|信用卡|支付|补贴|国补|限时|限量|领券|满减|低至|[0-9]{1,3}(?:\.[0-9]{1,2})?(?:%|折(?!叠))起?")
_UNSAFE = re.compile(
    r"京豆|红包|获赠|赠送|礼品卡|购物卡|好评|晒单|返还|返券|返后|折算|次单|下次|下笔|每期|每月|/月|[×*x][0-9]+期|"
    r"另付|另收|补差|服务费|附加费|快递费|邮资|含税|两款|二款|两种|秒杀|限购|多买|买一|买二|套餐|套包|打包|组合价|另款|换购|另购|其它款|第二|多件|另有|套装|组合装|捆绑|任选|多款|另一款|其他款|分别|加购|凑单|赠品|买赠|"
    r"运费|邮费|包邮|配送费|税费|手续费|返现|定金|尾款|预售|以旧换新|"
    r"或享|可能|部分用户|视情况|随机|预计|大约|约为|不确定|不详|不明|待核|二选一|不可叠加|不含|不适用|不支持|不参与|不享|不再|待定|未知|另计|"
    r"最高|至多|封顶|满减|满\d|券|信用卡|支付|分期|折扣|"
    r"淘宝|京东国际|美团|考拉|苏宁|快手|唯品会|亚马逊|闲鱼|小红书|"
    r"[两二三四五六七八九十多几](?:件|台|套|个|条装)|(?<!\d)(?!1件)\d+(?:件|台(?!式)|套|个装|条装)|"
    r"\d(?:GB|TB)?[x×*]\d|[¥￥$]|https?://", re.I
)
# A subsidy percentage alongside a literal reduction is descriptive only.
_RATE = r"(?:[1-9][0-9]?)(?:\.[0-9]{1,2})?%起?"
_BEFORE_CUT = re.compile(
    rf"[，,]?(?:现在)?(?:参与|叠加)?(?:平台)?(?:专属的)?(?:补贴活动[，,]可享受)?"
    rf"(?:补贴)?(?:{_RATE})?(?:的)?(?:补贴|立减)?(?:优惠)?[，,]?"
    r"(?:下单1件)?(?:即可|可以|可)?"
)
_BEFORE_CLAIM = re.compile(
    rf"(?:优惠|{_GIFT}后)?[，,]?(?:下单1件)?(?:即可享受到|就能以|最终)?"
)


def _fen(value):
    whole, _, part = value[:-1].partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0"))


def _amounts(text):
    found = []
    for token in _ROLES.finditer(text):
        match = _MONEY.match(text, token.end())
        if match:
            role = "cut" if token.lastgroup == "gift" else token.lastgroup
            found.append((role, _fen(match[0]), token.start(), match.end()))
    return found


def _same_item(product, text):
    # Require both the leading brand and a second model or capacity marker.
    brand = re.match(r"[一-龥]{2,}|[A-Za-z]{2,}", product)
    if not brand or brand[0].lower() not in text.lower():
        return False

    # A capacity or brand alone cannot identify an item. Keep discriminating
    # parts such as the Ti/XT suffix, DDR generation, transfer rate and latency.
    gpu = re.compile(r"(?<![A-Z])(?:RTX|GTX|RX)\s*[- ]?\s*[0-9]{3,4}(?:\s*(?:TI\s*SUPER|SUPER|XTX|XT|TI|GRE|D))?(?![A-Z0-9])")
    ddr = re.compile(r"(?:LP)?DDR\s*[3-9]X?(?:\s*[- ]?\s*[0-9]{4,5})?|(?<![A-Z])CL\s*[0-9]{2,3}")

    def models(s):
        upper = s.upper()
        codes = set()
        for rx in (gpu, ddr):
            codes.update(re.sub(r"[-\s]", "", v) for v in rx.findall(upper))
            upper = rx.sub(" ", upper)
        codes.update(re.findall(r"[A-Z]+[0-9]{2,}[A-Z0-9]*", upper))
        # The description often repeats the generation without its speed.
        for value in list(codes):
            if m := re.fullmatch(r"((?:LP)?DDR[3-9]X?)[0-9]{4,5}", value):
                codes.discard(m[1])
        return codes

    def capacities(s):
        return {re.sub(r"\s", "", v) for v in re.findall(r"[0-9]+\s*[GT]B", s.upper())}

    left, right = models(product), models(text)
    return bool(left) and left == right and capacities(product) == capacities(text)


_KIT = re.compile(r"(?<!\d)([1-9][0-9]{0,3})GB[(（]([1-9][0-9]{0,3})GB[x×]2[)）]", re.I)
_SPECS = re.compile(r"DDR[3-9]\s*[0-9]{4,5}|CL[0-9]{2,3}", re.I)
_SINGLE_RATE = re.compile(
    rf"(?<![0-9.])1件(?P<rate>[1-9](?:\.[0-9]{{1,2}})?)折(?:优惠)?活动[，,]"
    rf"原价(?P<base>{_AMOUNT})[，,]到手价(?:仅需|仅|为)?(?P<claim>{_AMOUNT})"
)
_HISTORY = re.compile(
    rf"(?:[，,](?:较|也?低于)(?:此前|上次|历史)(?:售价|爆料价|价格){_AMOUNT}"
    r"(?:直降[0-9]{1,2}(?:\.[0-9]{1,2})?%)?){1,3}"
)
_OTHER = re.compile(r"元|优惠|减免|实付|活动价|低至|叠加|礼金|立减|补贴|[%％]|减价|直降|降价|到手价|立省|\d折")
_NEGATED = re.compile(r"未|非|无|约|假设|如果|比如|预计|曾经|昨日|不是|取消|原先")


def _kit(product, text):
    """Two matching modules as a single sales unit, never a per-module price."""
    a, b = _KIT.findall(product), _KIT.findall(text)
    if (len(a) != 1 or a != b or int(a[0][0]) != 2 * int(a[0][1])
            or text.count("套装") != 1 or re.search("单条|每条|拆卖|另售|单根|每根", text + product)):
        return False

    def specs(value):
        return {t.replace(" ", "").upper() for t in _SPECS.findall(value)}
    fields = specs(product)
    return (fields == specs(text) and any(t.startswith("DDR") for t in fields)
            and any(t.startswith("CL") for t in fields))


def _formula(text):
    """Return prefix length, base, claim, signed residual and check type."""
    rate = _SINGLE_RATE.search(text)
    if rate:
        suffix = text[rate.end():]
        history = _HISTORY.match(suffix)
        tail = suffix[history.end():] if history else suffix
        start, claim = _fen(rate["base"]), _fen(rate["claim"])
        factor = int(rate["rate"].replace(".", ""))
        scale = 10 ** (1 + len(rate["rate"].partition(".")[2]))
        expected, remainder = divmod(start * factor, scale)
        if (not remainder and start and claim and text.count("1件") == 1
                and not _OTHER.search(text[:rate.start()] + tail)
                and re.match(r"[，,。；！!]|$", tail)):
            return rate.start(), start, claim, expected - claim, "single_rate"
        return None

    amounts = _amounts(text)
    roles = [item[0] for item in amounts]
    if roles not in (["start", "claim", "cut"], ["start", "cut", "claim"]):
        return None
    (_, start, a, b), (_, second, c, d), (_, third, e, f) = amounts
    if roles[1] == "claim":
        claim, cut = second, third
        if (not re.fullmatch(r"[，,]?(?:叠加补贴)?下单1件[，,]?", text[b:c])
                or text[d:e] not in (",", "，") or not text.startswith("立省", e)):
            return None
    else:
        cut, claim = second, third
        if (not _BEFORE_CUT.fullmatch(text[b:c]) or not _BEFORE_CLAIM.fullmatch(text[d:e])
                or text.startswith("立省", c)):
            return None
    suffix = re.sub(r"^(?:的到手价|的价格入手)", "", text[f:])
    tail = re.sub(r"^[，,](?:相比|对比|较)(?:日常|平时|原价)[^，。0-9]{0,12}(?:省下|节省|便宜)(?:近|约)[一二三四五六七八九十百千]+元", "", suffix)
    if (not 0 < cut < start or not claim or text.count("下单1件") != 1
            or "下单1件" not in text[b:e] or not re.match(r"[，,。；！!]|$", suffix)
            or _OTHER.search(text[:a] + tail) or re.search(r"\d折", text)):
        return None
    return a, start, claim, start - cut - claim, "explicit_cut"


def _named_body(title, prefix):
    # A model and variant repeated in title and paragraph allow a body-only check.
    # This provides no translation between brand names.
    def labels(s):
        return re.findall(r"[\u4e00-\u9fff]{2,}[A-Z][0-9]+|[A-Z]{2,}\s*[0-9]{4,}[A-Z]*", s.upper())
    tokens = labels(prefix)
    return (len(tokens) == 2 and tokens == labels(title)
            and tokens[0][0] >= "\u4e00" and tokens[1][0].isascii())


def _check(row, paragraphs):
    cards = row["cards"]
    if any(len(p) > 8192 for p in paragraphs):
        return {"status": "unresolved", "observations": []}
    money = [(i, p) for i, p in enumerate(paragraphs, 1) if "元" in p]
    result = {"status": "unresolved", "observations": []}
    for i, p in money:
        rate = _SINGLE_RATE.search(p)
        historical = _HISTORY.match(p, rate.end()) if rate else None
        current = p[:historical.start()] + p[historical.end():] if historical else p
        result["observations"].append({
            "paragraph": i, "conditions": list(dict.fromkeys(_TERMS.findall(current))),
            "amounts": [{"role": k, "fen": f} for k, f, _, _ in _amounts(current)]
        })
        if historical:
            result["observations"][-1]["history_excluded"] = True
    if (row["kind"] != "purchase_card" or len(cards) != 1 or row["multiple_products"]
            or row["rejected_links"] or row["system"] or row["body_links"]):
        return dict(result, status="unattributed")
    card = cards[0]
    label = card["card_label"].lstrip("￥¥")
    if not _MONEY.fullmatch(label) or not _fen(label):
        return dict(result, status="invalid_card")
    result["card_fen"] = _fen(label)
    result["card_relation"] = "unresolved"
    if len(money) != 1 or any(_TERMS.search(p) for p in paragraphs if "元" not in p):
        return result
    i, p = money[0]
    product = card["product"]
    context = "\n".join([row["title"], product, *paragraphs])
    if len(p) > 4096 or len(context) > 12000:
        return result
    kit = _kit(product, p)
    if kit:
        if "套装" in row["title"] or "套装" in product or any(
                "套装" in other for other in paragraphs if other != p):
            return result
        context = "\n".join([row["title"], _KIT.sub("", product),
                             *(_KIT.sub("", other).replace("套装", "") if other == p else other
                               for other in paragraphs)])
    if _UNSAFE.search("".join(context.split())):
        return result
    formula = _formula(p)
    if not formula:
        return result
    a, start, claim, gap, method = formula
    prefix = p[:a]
    if (_NEGATED.search(prefix[-5:]) or zol._MARKETS[card["platform"]] not in prefix
            or any(v in context for k, v in zol._MARKETS.items() if k != card["platform"])):
        return result
    matched = _same_item(product, prefix)
    if not matched and (kit or not _named_body(row["title"], prefix)):
        return result
    result.update(status="compared", paragraph=i, body_gap_fen=gap, method=method,
                  unit="kit" if kit else "item", card_relation="identity_unknown")
    if matched:
        price = result["card_fen"]
        result["card_gap_fen"] = price - start
        result["card_relation"] = ("both" if price == start == claim else
                                   "start" if price == start else
                                   "claim" if price == claim else "neither")
    return result


def analyze(root: Path, pin: str, isolate=False):
    if not re.fullmatch("[0-9a-f]{64}", pin):
        raise ValueError("invalid SHA-256")

    def verify():
        zol._require(":" not in str(root) and not str(root).startswith(("//", "\\"))
                     and not root.is_symlink(), "local directory required")
        seal = zol._read(root / "integrity.json", 128_000)
        zol._require(sha256(seal).hexdigest() == pin, "pin mismatch")
        return zol._json(seal)["files"]

    files = verify()
    results = []
    for row, html in zol._pages(root):
        zol._require(files[row["file"]] == row["sha256"], "page outside pin")
        path = zol._SOURCE.fullmatch(row["source"])[2]
        if path == "list.html" or path.startswith("more/"):
            check = {"status": "listing"}
        else:
            try:
                article = zol._Article()
                article.feed(html)
                article.close()
                parsed = article.result()
            except UnicodeError:
                raise
            except (ValueError, TypeError, AttributeError, KeyError, AssertionError, IndexError):
                if not isolate:
                    raise
                check = {"status": "unsupported_article"}
            else:
                check = _check(parsed, [zol._clean(p) for p in article.paragraphs])
        results.append(dict(file=row["file"], **check))
    verify()
    return {"evidence": "historical_media_only", "verified_retail": False, "pages": results}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--pin", required=True, help="external SHA-256 of integrity.json")
    cli.add_argument("--isolate", action="store_true", help="skip unsupported article structures")
    args = cli.parse_args(argv)
    try:
        report = analyze(args.archive, args.pin, isolate=args.isolate)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError,
            AssertionError, OverflowError, IndexError):
        cli.error("invalid archive, article or external pin")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
