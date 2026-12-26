"""Offline editorial prior over one normalized desk window."""
from collections import Counter, defaultdict
from math import log1p, sqrt
import re
import unicodedata

from .model import parse_time
from .select import _candidate, _headline

_ORIGIN = dict(primary=4, report=3, retail=0, aggregator=-1, community=-2)
_TOPIC = {
    "ai": dict(model=4, product=3, policy=2, business=2, infrastructure=2, dev=1, research=1),
    "hardware": dict(gpu=4, cpu=3, memory=3, storage=3, supply=3, boards=2, drivers=2, retail=1, laptops=1),
}
_FOCUS = {
    "ai": r"模型|推理|智能体|多模态|大语言|生成式|编程助手|算力|训练|大規模言語|モデル|모델|(?a:\b(?:llms?|models?|agents?|inference|reasoning|multimodal|api|training|compute)\b)",
    "hardware": r"显卡|顯卡|显存|处理器|内存|記憶體|硬盘|主板|电源|散热|装机|芯片|グラボ|그래픽|(?a:\b(?:gpus?|cpus?|vram|motherboards?|processors?|graphics|ddr\d|dram|nand|ssds?|ram|rtx|radeon|ryzen)\b)",
}
_EVENT = r"发布|推出|上线|开源|开放|商用|实测|首测|上市|开售|解禁|停产|発表|発売|출시|(?a:\b(?:unveils?|introduc(?:e[sd]?|ing)|launch(?:es|ed|ing)?|announc(?:e[sd]?|ing)|now available|ships?|reviews?|benchmarks?|open[ -](?:weights?|source)|debuts?|releases?)\b)"
_EFFECT = r"降价|涨价|调价|售价|定价|免费|降费|限额|断供|缺货|召回|禁令|出口管制|制裁|关停|下架|宕机|收购|融资|値上げ|価格|(?a:\b(?:prices?|pricing|msrp|free tier|tariffs?|shortages?|recalls?|outage|bans?|export controls?|acquires?|acquisition|funding|raises|shutdown|discontinues?)\b)"
_LOCAL = r"中国|国内|国行|大陆|国产|人民币|中文|简中|京东|天猫|\d\s*元|[¥￥]|(?a:\b(?:china|chinese|cny|rmb|mainland|mandarin)\b)"
_DETAIL = r"[$€£¥]\s*\d|\d\s*(?:%|元|亿|万|倍|瓦|(?a:(?:gb|tb|gbps|mhz|ghz|w|fps|tokens?|billion|million|b)\b))"
_HYPE = r"抽奖|优惠券|限时抢|领券|带货|超值推荐|省钱攻略|团购|返现|(?a:\b(?:sponsored|giveaway|coupon|promo code|deals?|save up to|affiliate|buy now)\b)"
_META = r"周报|日报|汇总|教程|求助|如何|盘点|(?a:\b(?:roundup|weekly|digest|how to|tutorial|ask|showcase|opinion)\b)"
_UNCERTAIN = r"据传|传闻|爆料|疑似|或将|网传|[?]|(?a:\b(?:leaks?|leaked|rumou?rs?|allegedly|might|reportedly)\b)"
_PATCH = r"(?a:\bv?\d+\.\d+\.\d+|\b(?:nightly|changelog|release notes|bugfix|hotfix|dependabot|pre-release)\b)|修复版|更新日志"
_BARE = re.compile(r"(?:[a-z_./-]+\s+)?v?\d+(?:\.\d+){1,4}(?:[-+._a-z0-9]*)")
_WORD = re.compile(r"[a-z0-9]+(?:[.][0-9]+)*|[一-鿿ぁ-ヿ가-힣]+")
_STOP = set("the an on of for in new to and with is as at from by ai gpu cpu model release".split())


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _terms(title):
    terms = set()
    for word in _WORD.findall(title):
        if word.isascii():
            if len(word) > 1 and word not in _STOP:
                terms.add(word)
        else:
            terms.update(word[i:i+2] for i in range(len(word)-1))
    return terms


def _prior(row, title, stamp, latest, excerpt):
    # Body can clarify a terse headline, but repeated terms never add votes.
    lead = _fold(row["text"][:240])

    def signal(pattern):
        if re.search(pattern, title):
            return 1
        return .35 if re.search(pattern, lead) else 0

    desk = row["desk"]
    score = _ORIGIN[row["origin"]] + _TOPIC[desk].get(row["topic"], 0)
    score += 2.5 * signal(_FOCUS[desk]) + 2.5 * signal(_EVENT) + 3 * signal(_EFFECT)
    score += 2 * signal(_LOCAL) + 1.5 * signal(_DETAIL) + .5 * bool(excerpt)
    if stamp is not None:
        score += 1.5 - min(2, (latest - stamp) / 86400)
    score -= 6 * bool(re.search(_HYPE, title)) + 3 * bool(re.search(_META, title))
    score -= 2 * bool(re.search(_UNCERTAIN, title))
    if _BARE.fullmatch(title) or re.search(_PATCH, title):
        score -= 4 if re.search(_EFFECT, title) else 9
    return score


def rank(rows: list[dict], limit: int, byte_budget: int) -> list[str]:
    if type(limit) is not int or limit < 0 or type(byte_budget) is not int or byte_budget < 2:
        raise ValueError("expected integer limit >= 0 and byte_budget >= 2")
    if not rows or not limit:
        return []
    unique = {r["id"]: r for r in rows}
    stamps = {i: parse_time(r["published"]).timestamp() if r["basis"] == "explicit" else None
              for i, r in unique.items()}
    latest = max((s for s in stamps.values() if s is not None), default=None)
    pending, support = {}, defaultdict(set)
    freq = Counter()
    for i, row in unique.items():
        title = _fold(row["title"])
        _, card, _, size = _candidate([row], False)
        terms = _terms(title)
        key = _headline(row)
        if row["origin"] in ("primary", "report"):
            for term in terms:
                support[term].add(row["family"])
        freq.update(terms)
        if size + 2 <= byte_budget:
            score = _prior(row, title, stamps[i], latest, card["excerpt"])
            pending[i] = (row, size, terms, key, score)

    # A pair of uncommon terms appearing in another publisher's coverage is a
    # weak attention signal. It does not establish independent confirmation.
    weight = {t: log1p(len(unique) / n) for t, n in freq.items()}
    base, norm = {}, {}
    for i, (row, _, terms, _, score) in pending.items():
        votes = Counter(f for t in terms if freq[t] <= max(4, len(unique) / 10)
                        for f in support[t] if f != row["family"])
        base[i] = score + .75 * min(3, sum(n >= 2 for n in votes.values()))
        norm[i] = sqrt(sum(weight[t] for t in sorted(terms))) or 1

    families, topics, similarity = Counter(), Counter(), Counter()
    result, seen_titles, seen_urls = [], set(), set()
    room = byte_budget - 2
    while pending and len(result) < limit:
        def priority(i):
            r = pending[i][0]
            score = (base[i] - 2 * sqrt(families[r["family"]])
                     - .8 * sqrt(topics[r["topic"]]) - 8 * similarity[i])
            return -score, -_ORIGIN[r["origin"]], i

        best = min((i for i, (r, size, _, key, _) in pending.items()
                    if size <= room and key not in seen_titles and r["url"] not in seen_urls),
                   key=priority, default=None)
        if best is None:
            break
        r, size, terms, key, _ = pending.pop(best)
        result.append(best)
        room -= size + 1
        seen_titles.add(key)
        seen_urls.add(r["url"])
        families[r["family"]] += 1
        topics[r["topic"]] += 1
        for i, (_, _, other, _, _) in pending.items():
            common = terms & other
            if len(common) >= 2:
                overlap = sum(weight[t] for t in sorted(common)) / (norm[best] * norm[i])
                similarity[i] = max(similarity[i], overlap ** 2)
    return result
