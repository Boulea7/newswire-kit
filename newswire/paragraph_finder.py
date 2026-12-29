"""Suggest where to read next in a saved article. No model, network or evidence promotion."""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

_CJK = r"[\u3400-\u9fff]"
_WORDS = re.compile(_CJK + r"+|[a-z0-9]+(?:[.-][a-z0-9]+)*")
_STOP = set("是否 能否 哪些 怎么 为什么 如何 哪个 多少 何时 什么 这个 其中 有没有 对于 他们 到底 具体 实际 主要 哪一 一个 关键".split())
_NUMBER = re.compile(r"(?<![A-Za-z0-9.-])(?=[a-zA-Z0-9.]*\d)[a-zA-Z0-9]+(?:[.,-][a-zA-Z0-9]+)*(?:/s|%|小时|[万亿]?元|[万亿千百倍年天片卡台])?")
_LABEL = re.compile(r"[a-zA-Z]+[a-zA-Z0-9.-]*|[\u4e00-\u9fff]{2,}")
_ANGLES = tuple(
    (re.compile(a, re.I), re.compile(b, re.I))
    for a, b in (
        (r"几时|何时|多久|时点|哪天|哪年|时间|日期|什么时候",r"\d{4}年|\d{1,2}月|季度|年底|年初|年末|日期|预计.{0,6}上市|起售日"),
        (r"价格|售价|价差|便宜|多少钱|成本|涨价|费用|优惠|降价|补贴",r"\d[\d.,]*\s*万?(?:元|美元|欧元)|定价|券后|叠加|到手|实际支付|补贴|合约价|现货价"),
        (r"速度|读写|写入|读取|读和写|带宽|传输|吞吐",r"读(?:取)?速度|写(?:入)?速度|带宽|吞吐|[GMT][Bb](?:/s|ps)|tokens?/s|每秒"),
        (r"测试|领先|差距|快多少|成绩|跑分|基准|提升|对比|多少倍|测法|表现",r"跑分|基准|实测|测试|对比|中位数|平均|\d[\d.]*\s*(?:倍|%|fps)"),
        (r"续航|电量|电池|多久|连续|使用时间",r"间歇|续航|待机|充电|每天|小时|毫安时|[Wm]h|mAh"),
        (r"模式|哪几档|几种|规格|每档|几档|分别|各是|[一二三四五六七八九0-9](?:档|种)|组合",r"\d+\s*[a-zA-Z]{1,6}|分别|模式|规格|版本"),
        (r"任务|解码|输出|生成|推理|量化|首字|预填充",r"模型|推理|预填充|tokens?/s|生成速度|解码|量化|上下文"),
        (r"开启|操作|启用|怎么用|如何打开|如何使用|在哪|生效",r"进入|设置|打开|开关|菜单|启用|点击|步骤|指令"),
        (r"限制|例外|前提|适用|范围|地区|哪些|涉及|排除|对象|影响|国家|项目",r"针对|涉及|范围|以下|仅限|对象|项目|分为|主要是|条件|限制|除了|不包括|不代表|豁免|尚未|部分|并非"),
        (r"谁|哪家|依据|怎么说|出处|证据|消息源|来源|确认|说过|回应",r"官方|公告|表示|公开|披露|发布会|回应|来源|否认|澄清|负责人|发言人|据.{1,12}报道"),
        (r"原因|为何|为什么|由于",r"原因|由于|因为|导致|有关|采用|得益于|为了|受制于"),
        (r"如何|怎么|原理|技术|方案|方法|实现|机制",r"采用|依靠|原理|通过|利用|借助|基于|方式|设计|实现|编写|接口|架构"),
        (r"互联|通信|怎么连|连起来|连接|接口|协议",r"速率|带宽|协议|接口|链路|架构|连接|互联|PCIe|以太网|总线|直连|交换"),
        (r"上市|发货|开卖|买到|出售|发布|预售|零售|量产|出货",r"开售|发售|上市|出货|发货|起售|预售|现货|量产|交付|送样|发售|试产|暂缓"),
    )
)


def _fold(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _terms(text):
    terms = set()
    for word in _WORDS.findall(_fold(text)):
        if word.isascii():
            if len(word) > 1:
                terms.add(word)
        else:
            terms.update(word[i:i+2] for i in range(len(word) - 1))
    return terms - _STOP


def rank(question: str, texts: list[str]) -> list[int]:
    """Zero-based positions ranked by a literal character match and generic reporting cues."""
    words = _terms(question)
    probes = [b for a, b in _ANGLES if a.search(question)]
    by = [_terms(p) for p in texts]
    freq = Counter(t for found in by for t in found)
    amount = re.search(r"([二三四五六七八九2-9])(?:档|组|种|款|套|项|级|个)(?!月|星期|季度)", question)
    requested_count = 0 if not amount else int(amount[1].translate(str.maketrans("二三四五六七八九","23456789")))
    scores = []
    for i, (p, found) in enumerate(zip(texts, by)):
        shared = found & words
        direct = sum(1 + math.log((len(texts) + 1) / (1 + freq[t])) for t in sorted(shared))
        angles = [min(3, len({m[0] for m in probe.finditer(p)})) for probe in probes]
        clues = sum((2.25 + 1.25 * c) for c in angles if c)
        if requested_count:
            counts = Counter(re.findall(r"\d\s*(Hz|GHz|MB/s|GB/s|GB|TB|英寸|元|帧|毫秒|款|小时|W|fps)", p, re.I))
            if requested_count in counts.values():
                clues += 6
        score = (direct * 1.5 + clues) / (1 + max(0, len(p) - 125) / 380)
        scores.append((-score, i))
    return [i for value, i in sorted(scores) if value < 0]


def hints(texts: list[str]) -> list[str]:
    """Short literal search aids only. No fact or quotation should be made from these."""
    fragments = [_LABEL.findall(t) for t in texts]
    numbers = [_NUMBER.findall(t) for t in texts]
    freq = Counter(v for row in numbers for v in set(row))
    labels = Counter(v for row in fragments for v in set(row))
    rows = []
    for tokens, nums, p in zip(fragments, numbers,texts):
        numbers_used = sorted(dict.fromkeys(n for n in nums if len(n) > 1), key=lambda n: freq[n])[:2]
        cues = []
        for _, probe in _ANGLES:
            cues.extend(m[0] for m in probe.finditer(p) if len(m[0]) <= 6)
        clues = [s for s in dict.fromkeys(cues) if not any(s in n for n in numbers_used)]
        words = [s for s in tokens if labels[s] == 1 and s.strip() and len(s) <= 12 and not s.isdigit()]
        choices = clues[:2] + numbers_used[:2] + clues[2:3] + words[:2]
        if not choices:
            choices = tokens
        row = []
        for item in dict.fromkeys(choices):
            if len(item) <= 15 and len(" ".join([*row, item])) <= 19:
                row.append(item)
        rows.append(" ".join(row) or "…")
    return rows
