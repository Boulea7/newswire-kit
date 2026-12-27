"""Optional breadth-first reading order. Topic hints never establish facts or provenance."""

from collections import Counter, defaultdict, deque
import re
from unicodedata import normalize

from .model import parse_time
from .priority import grade, HARDWARE


def terms(expr):
    return re.compile(expr, re.I | re.ASCII)


_CHIP = terms(
    r"芯片|晶圆|半导体|存储|内存|显[存卡]|算力|台积电|英伟达|英特尔|美光|铠侠|闪迪|三星|海力士|"
    r"記憶體|儲存|半導體|半導体|메모리|반도체|\b(?:nand|wafer|dram|hbm|gpu|ssd|flash|memory)\b")
_FLOW = terms(
    r"供应|庫存|库存|厂商|合约|价格|现货|出货|产能|采购|折扣|资本开支|供需|过剩|"
    r"减产|扩产|报价|涨价|跌幅|跌价|涨幅|停产|缺货|保供|调查|供货|短缺|调研|產能|直近|"
    r"\b(?:stockpiles?|capex|inventory|pricing|prices?|shortage|capacity|supply|shipments?|"
    r"contracts?|orders?|production|demand|oversupply|discounts?|tariffs?)\b")
_TALK = terms(
    r"访谈|接受采访|对话|表态|称将|放话|播客|创始人|创办人|首席|掌门|执行长|总裁|战略|"
    r"内部信|董事长|财报|業績|專訪|インタビュー|\b(?:podcasts?|interview\w*|conversation|"
    r"founders?|president|ceo|cto|cfo|executive|admits?|earnings|strateg(?:y|ic)|transcript|keynote)\b")
_BENCH = terms(
    r"实测|横评|评测|对比|跑分|帧率|散热|功耗|温度|噪[音声]|拆解|実測|測試|テスト|ベンチ|"
    r"\b(?:review(?:ed|ing|s)?|benchmarks?|tested|tests?|teardown|fps|thermals?|overclock\w*)\b")
_DEV = terms(
    r"驱动|修复|工具|支持|更新|兼容|编译|开源|编程|开发者|代码|智能体|工作流|"
    r"\b(?:agents?|code|coding|cli|sdk|ide|compilers?|drivers?|cuda|linux|mesa|tooling|"
    r"workflow|fix(?:ed|es)?|patch(?:es)?|libraries|open.source|github|api|integrations?)\b")
_ACCESS = terms(
    r"限制|免费|付费|降价|停服|暂停|中断|宕机|恢复|退款|撤回|权限|风险|事故|套餐|定价|额度|订阅|"
    r"\b(?:access|rate.limit\w*|pricing|quotas?|subscription|banned|outage|incident|disruption|deprecat\w*|"
    r"discontinu\w*|refund\w*|billing|availability)\b")
_RESEARCH = terms(
    r"评测|测评|实验|论文|研究|数据集|实测|基准|实验室|复现|"
    r"\b(?:research|papers?|dataset|benchmarks?|leaderboard|scientists?|evals?|replication)\b")
_MODEL = terms(
    r"模型|权重|参数|开源|微调|推理|量化|多模态|图像|视频|语音|机器人|"
    r"\b(?:weights?|models?|transformers?|quantiz\w*|training|inference|audio|vision|video|robots?|multimodal)\b")
_BIZ = terms(
    r"上市公司|收购|交易所|融资|估值|并购|监管|资本|政策|法案|法院|判决|投资|起诉|"
    r"\b(?:policy|govern\w*|regulat\w*|lawsuit|acquisition|invest\w*|funding|valuation|court|licensing)\b")
_COMMERCE = terms(
    r"直降|拼单|抢购|爆料价|好价|领券|促销|满减|优惠券|首发价|折后|打折|折扣|立减|优惠|"
    r"(?:[1-9](?:[.]?\d)?|[一二三四五六七八九])折|\b\d+(?:\.\d+)?\s*%\s*off\b|\bdiscount(?:ed|s)?\b|"
    r"\b(?:deal[s]?|sale|coupon|save|promo|bundle)\b.{0,25}(?:[$£€]|\d+%)")


def offer(text):
    return bool(_COMMERCE.search(normalize("NFKC", text)))


def classify(row):
    title = normalize("NFKC", row["title"])
    text = title + " " + normalize("NFKC", row["text"][:650])
    if row["origin"] == "retail" or offer(title):
        return "offers"
    if _TALK.search(title) or (_TALK.search(text) and row["origin"] == "primary"):
        return "interviews"
    if row["desk"] == "hardware":
        if (_CHIP.search(text) or HARDWARE.search(title)) and _FLOW.search(text):
            return "supply"
        pairs = [(_BENCH, "tests"), (_DEV, "drivers")]
    else:
        pairs = [(_ACCESS, "access"), (_DEV, "tools"), (_RESEARCH, "research"), (_MODEL, "models")]
    for pattern, beat in pairs:
        if pattern.search(title):
            return beat
    return "industry" if _BIZ.search(title) else "other"


def order(pool, audit):
    """Rotate topics within one age band. Defer repeated titles, never discard a version."""
    queues = defaultdict(list)
    for row in pool:
        info = audit[row["id"]]
        beat = info["beat"] = classify(row)
        title = normalize("NFC", row["title"]).strip()
        delta = 0
        if row["desk"] == "hardware" and _CHIP.search(title):
            delta += 7
        if beat == "interviews" and row["origin"] == "primary":
            delta += 11  # Direct Q&A and prepared remarks often have no product or number in the title.
        if row["origin"] == "community" and not row["text"]:
            delta -= 4
        if row["origin"] == "aggregator":
            delta -= 5
        if beat in ("interviews", "industry", "supply") and row["text"]:
            delta += 2
        if grade(row).flag in ("promotional", "test_build") or beat == "offers":
            delta -= 12
        info["mix_score"] = info["score"] + delta
        flags = info["flags"]
        sort = ("watch" not in flags, "linked" not in flags, -info["mix_score"],
                -parse_time(info["first_report"]).timestamp(), row["id"])
        queues[beat].append((sort, title, row))
    # Repeated titles may still describe corrections or distinct offers.
    ranked = []
    for entries in queues.values():
        families, titles = Counter(), Counter()
        tier = []
        for sort, title, row in sorted(entries):
            plain, unlinked, neg, stamp, key = sort
            family_cost = min(9, 3 * families[(plain, row["family"])])
            tier.append(((plain, unlinked, bool(titles[title]), neg + family_cost, stamp, key), row))
            titles[title] += 1
            families[(plain, row["family"])] += 1
        for i, (fields, row) in enumerate(sorted(tier)):
            plain, unlinked, repeat, neg, stamp, key = fields
            rank = (plain, unlinked, repeat, neg + 5 * i, stamp, key)
            ranked.append((rank, row))
    return deque(row for _, row in sorted(ranked))
