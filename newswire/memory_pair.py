"""Route DDR4 and DDR5 desktop pair listings by visible kit size and speed. No price inference."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from .display_cards import need

# Numeric filters select possible rows. Do not promote them into evidence about a title.
CAPACITIES = {"4": {"16", "32"}, "5": {"32", "48", "64", "96", "128"}}
SPEEDS = {
    "4": r"2133|2400|2666|2800|2933|3000|3200|3333|3466|3600|3733|3800|4000",
    "5": r"[4-9][0-9]00|10000",
}
# Check both generations even when the search only requests one.
RATE = re.compile(r"(?<![\d.])(" + "|".join(SPEEDS.values()) + r")(?![\d.])")
CAP = re.compile(r"(?<![\d.])(\d{1,4})(?:\.0)?\s*G(?:B)?(?!HZ)")
LEFT = re.compile(r"(?<![\d.])(\d{1,3})\s*(GB|G)?\s*[*X×]\s*(\d+)(?![\d.])")
RIGHT = re.compile(r"(?<![\d.])(\d+)\s*[*X×]\s*(\d{1,3})\s*GB?(?![A-Z0-9])")
EXCLUDE = re.compile(
    r"(?:SO[\s-]*DIMM|RDIMM|ECC|服务器|笔记本|便携|工控|单条|单根|四条|四根|双通道拆|拆卖|"
    r"拆散|拆套|拆分|不含|空马甲|马甲壳|内存贴|散热器|灯罩|灯壳|模拟条|假条|仅售|搭配|主板|"
    r"电脑主机|配件|不支持|损坏|坏条|淘汰条|故障|单卖|散卖|服务器|只卖|样品|测试品|不发货|空包|(?:LP?|G)DDR|(?:[013-9]\d*|[一三四八])件套|混合|升级至|扩容|二选|适[用配])"
)


def filters(url):
    params = parse_qsl(urlsplit(url).query, keep_blank_values=True, max_num_fields=24)
    q = dict(params)
    need(len(q) == len(params), "duplicate filter")
    if q.get("category") != "memory":
        return None
    generation = q.get("p_ddr")
    if (set(q) - {"category", "p_ddr", "p_count", "p_capacity", "p_speed", "sort", "page", "platform"}
            or generation not in CAPACITIES or q.get("p_count") != "2"
            or q.get("p_capacity") not in CAPACITIES[generation]
            or q.get("sort", "updated") != "updated"
            or q.get("page", "1") not in {"1", "2", "3"}
            or q.get("platform") not in {None, "tb", "jd", "pdd"}
            or ("p_speed" in q and not re.fullmatch(SPEEDS[generation], q["p_speed"]))):
        return ()
    return generation, int(q["p_capacity"]), q.get("p_speed"), q.get("platform")


def match(queries, body, platform=None):
    """Check every occurrence. A broad result must not clear a narrower disagreement."""
    errors = set()
    if any(x is None for x in queries):
        errors.add("cross_query")
    if () in queries:
        errors.add("unsupported_search")
    if errors:
        return None, errors
    kits = {(g, t) for g, t, _, _ in queries}
    requested = {r for _, _, r, _ in queries if r is not None}
    platforms = {p for _, _, _, p in queries if p is not None}
    if len(kits) != 1 or len(requested) > 1 or platforms - {platform}:
        return None, {"cross_query"}
    generation, total = kits.pop()
    half = total // 2
    if not re.search("台式|桌面|UDIMM", body) or "内存" not in body:
        errors.add("no_desktop_memory")
    if set(re.findall(r"DDR[\s-]*(\d+)", body)) != {generation}:
        errors.add("wrong_generation")
    if EXCLUDE.search(body):
        errors.add("other_product_or_condition")
    counts = re.findall(r"(\d+)\s*[条根]", body)
    clocks = set(re.findall(r"C(?:L)?\s*(\d{2})(?!\d)", body))
    if (any(c != "2" for c in counts) or len(clocks) > 1
            or len(set(re.findall("黑色|白色|银色|灰色|金色", body))) > 1
            or re.search(r"黑白|银黑|黑银|白黑|四根|[一三四八]条|不同频率", body)):
        errors.add("assortment")
    sizes = {int(s) for s in CAP.findall(body)}
    right = RIGHT.findall(body)
    other = RIGHT.sub(" ", body)
    left = LEFT.findall(other)
    residue = LEFT.sub(" ", other)
    if (not (left or right)
            or any(int(n) != half or k != "2" or not (u or total in sizes) for n, u, k in left)
            or any(k != "2" or int(n) != half for k, n in right)
            or sizes - {total, half}
            or re.search(r"[*×+]|\bX\s*\d|\d\s*T(?:B)?(?![A-Z])", residue)):
        errors.add("kit_size_unconfirmed")
    # Catch single-module labels outside the confirmed pair, e.g. '16G 16Gx2'.
    if any(int(n) != total for n in CAP.findall(residue)):
        errors.add("multiple_capacities")
    rates = re.sub(r"[¥￥$]\s*\d+|\d+\s*(?:元|件|单|笔)|\d{4,}\s*MB/S", " ", body)
    speeds = set(RATE.findall(rates))
    labelled = set(re.findall(r"(\d{3,5})\s*(?:MT/S|MHZ)", body))
    if (len(speeds) != 1 or requested - speeds or labelled - speeds
            or not all(re.fullmatch(SPEEDS[generation], n) for n in speeds)):
        errors.add("speed_unconfirmed")
    if errors:
        return None, errors
    return (f"DDR{generation}-{total}G-{half}Gx2-{speeds.pop()}", f"{total}G"), set()
