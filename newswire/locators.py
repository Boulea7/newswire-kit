"""Find interview chapters and conditions worth opening before the editorial shortlist."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import sqlite3

from . import context, desk_index, files, ledger, worker

# The outgoing list contains numbers and fixed vocabulary only. Never copy a chapter
# title, contact address, URL, or model response. A heading cannot substantiate a claim.
_STAMP = re.compile(
    r"(?<![\w:/])(?:[（(【\[])?(?P<time>(?:(?:\d{1,2}:)[0-5]\d|\d{1,3}):[0-5]\d)"
    r"(?![:\d])(?:[）)】\]])?(?=\s|[–—|｜-])", re.ASCII)
_BLOCK = re.compile(r"(?i)(?:\b(?:chapters?|timestamps?|time codes?)\b|章节(?:时间)?|时间轴|节目时间线)\s*[:：]?\s*(?=[（(【\[]?\d{1,3}:)")
_NAME = re.compile(r"(?i)访谈|采访|对话|对谈|播客|深聊|专访|问答|"
                   r"\b(?:interview|conversation|podcast|episode|speaks?|in discussion|q&a|talks? with)\b")
_RULES = {
    "价格条件": r"优惠|折扣|补贴|搭售|捆绑|返利|价差|合同价|合约价|长约|限购|"
               r"\b(?:rebates?|discounts?|bundl\w+|long.term agreement|contract prices?)\b",
    "供需": r"产能|供过于求|供需|供货|缺货|减产|缩产|断供|库存|交付周期|"
           r"\b(?:capacity|shortage|oversupply|inventory|suppl(?:y|ies)|allocation)\b",
    "采购": r"采购|预付|订货|买家|违约|承诺量|大单|"
           r"\b(?:orders?|purchas\w+|prepay\w*|buyers?|procure\w+|commitments?)\b",
    "制造": r"代工|晶圆|制程|封装|良率|先进工艺|"
           r"\b(?:fabrication|fab|foundr\w+|wafers?|packaging|manufactur\w+|yields?)\b",
    "授权": r"授权|许可|开源|开放权重|可商用|商业用途|"
           r"\b(?:open[- ](?:source|weight\w*)|licen[cs]\w+|commercial use)\b",
    "训练": r"训练|微调|蒸馏|"
           r"\b(?:train(?:ing|ed|s)?|pre[- ]?training|post[- ]?training|fine[- ]?tun\w+|distill\w+)\b",
    "专业领域": r"领域模型|专用模型|垂直模型|专门任务|"
              r"\b(?:speciali[sz](?:ed|ation)|domain[- ]specific|vertical models?)\b",
    "战略": r"战略|布局|\b(?:strateg(?:y|ies)|priorities|long.term plans?)\b",
    "部署": r"端侧|推理|部署|工作负载|量化|适配|"
           r"\b(?:inference|serving|deployment|quantization|workloads?|on.device)\b",
    "评测": r"测评|评测|实测|基准|对照组|样本量|盲测|"
           r"\b(?:benchmarks?|baselines?|test(?:ed|s|ing)?|measure\w+|sampling)\b",
    "合作": r"合作|交易|并购|联手|认购|联合开发|合资|"
           r"\b(?:partnerships?|mergers?|acquisi\w+|licensing|collaborat\w+|deals?)\b",
    "产品": r"路线图|产品线|首发|新品|停产|停售|"
           r"\b(?:roadmap|product\w*|released?|launch\w*|discontinued)\b",
}
_TOPICS = {k: re.compile(v, re.I | re.ASCII) for k, v in _RULES.items()}
_LIMIT = re.compile(r"但|然而|仅限|除外|不适用|风险|可能|若|前提|条件|未能|未必|"
                    r"\b(?:except|only|unless|subject to|conditional|however|may|might|not yet)\b", re.I | re.ASCII)
_NOTE = re.compile(r"采访|分析师|援引|据.{1,14}(?:报道|称)|报告|调研|调查|访谈|"
                   r"\b(?:research|report|study|survey|according to|says?)\b", re.I | re.ASCII)


def tags(segment):
    return [word for word, pattern in _TOPICS.items() if pattern.search(segment)]


def chapters(text, maximum=5, *, stats=None):
    """Pairs from an ordered chapter block, never ordinary wall-clock news times."""
    block = _BLOCK.search(text)
    stamps = list(_STAMP.finditer(text, block.end() if block else 0))
    if not block:
        # A show description may name a broadcast time before its chapter list.
        zero = next((i for i, m in enumerate(stamps) if not m["time"].strip("0:")), None)
        if zero is not None:
            stamps = stamps[zero:]
    if not 3 <= len(stamps) <= 100:
        return []
    times = []
    for stamp in stamps:
        parts = [int(v) for v in stamp['time'].split(':')]
        t = sum(n * m for n, m in zip(reversed(parts), [1, 60, 3600]))
        if t > 8 * 3600 or (times and t - times[-1] < 3):
            return []
        times.append(t)
    if times[0] > (600 if block else 45) or times[-1] - times[0] < 20:
        return []
    chosen = []
    covered = Counter()
    matches = 0
    for i, stamp in enumerate(stamps):
        end = stamps[i + 1].start() if i + 1 < len(stamps) else len(text)
        label = text[stamp.end():end].strip(" \t\n.,·|-:–—（）()[]")
        if (len(label) < 2 or len(label) > 120 or "@" in label or
                not context._safe(label) or re.search(r"[\d.]{8,}", label)):
            continue
        topics = tags(label)
        if not topics:
            continue
        matches += 1
        if all(covered[t] >= 2 for t in topics):
            continue
        chosen.append((int(all(covered[t] for t in topics)), -len(topics), times[i], topics[:3]))
        covered.update(topics[:3])
    if stats is not None:
        stats.update(chapters=len(stamps), matched=matches, repeated=matches-len(chosen),
                     over_cap=max(0, len(chosen)-maximum))
    return sorted([sec, labels] for _, _, sec, labels in sorted(chosen)[:maximum])


def sections(text):
    """Find nearby business actions with their possible qualifying sentences."""
    if not text or len(text) < 60 or worker._unsafe(text):
        return []
    spans = list(context._spans(text))
    parts = [text[a:b].strip() for a, b in spans]
    result = []
    for i, part in enumerate(parts):
        if len(part) > 560 or not context._safe(part):
            continue
        found = tags(part)
        if not found:
            continue
        nearby = parts[max(0, i - 1):i + 2]
        limit = any(_LIMIT.search(s) for s in nearby)
        note = any(_NOTE.search(s) for s in nearby)
        if len(found) == 1 and not (note and limit):
            continue
        flags = (["边界"] if limit else []) + (["归属"] if note else [])
        result.append((-(min(3, len(found)) * 2 + int(limit) + int(note)), i, found[:3], flags))
    if not result:
        return []
    _, i, found, flags = min(result)
    return [list(spans[i]), found, flags]


def build(db, folders, *, budget=1800):
    if type(budget) is not int or not 256 <= budget <= 32768:
        raise ValueError("invalid byte budget")
    (desk, cutoff, view, signature), indices, selected, rows = context._collect(db, folders)
    packet = dict(batch="0"*16, desk=desk, view=view, cutoff=cutoff, indices=indices, rows=[])
    audit, queue = {}, []
    for key, (index, pos, meta) in selected.items():
        row = rows[key]
        info = audit[key] = dict(index=index, number=pos, status="no_locator", auto_publish=False)
        if not context._safe(row["title"]):
            info["status"] = "held_title"
            continue
        text = row["text"]
        if worker._unsafe(text):
            info["status"] = "held_body"
            continue
        kind = "chapter"
        points = chapters(text, stats=info) if meta.get("beat") == "interviews" or _NAME.search(row["title"]) else []
        if not points:
            if meta.get("contact_hidden") or desk_index._hold(row):
                info["status"] = "held_body"
                continue
            kind, points = "span", sections(text)
        if not points:
            continue
        info.update(kind=kind, points=points, mode=row["mode"], basis=row["basis"])
        # One interview and one report get a chance before additional rows from a family.
        weight = len(points) if kind == "chapter" else len(points[1]) + len(points[2])
        queue.append((kind, -weight, index, pos, key, row["family"], [index, pos, kind, points]))
    size = len(ledger.compact(packet).encode()) + 1
    if size > budget:
        raise ValueError("budget smaller than header")
    seen, rank, staged = Counter(), defaultdict(int), []
    for kind, weight, ix, n, key, family, item in sorted(queue):
        staged.append((seen[family], rank[kind], kind, weight, ix, n, key, item))
        seen[family] += 1
        rank[kind] += 1
    for *_, key, item in sorted(staged):
        amount = len(ledger.compact(item).encode()) + int(bool(packet["rows"]))
        if amount + size > budget:
            audit[key]["status"] = "byte_limit"
            continue
        size += amount
        packet["rows"].append(item)
        audit[key]["status"] = "included"
    packet["batch"] = ledger.fingerprint([1, signature, budget, packet])[:16]
    assert size == len(ledger.compact(packet).encode()) + 1
    counts = dict(items=len(selected), bytes=size, sent=len(packet["rows"]),
                  status=dict(Counter(x["status"] for x in audit.values())))
    return packet, dict(version=1, pool_digest=signature, indices=indices, batch=packet["batch"],
                        counts=counts, audit=audit, budget=budget)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m newswire.locators", description=__doc__)
    p.add_argument("--index", type=Path, action="append", required=True)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--budget", type=int, default=1800)
    a = p.parse_args(argv)
    try:
        if a.out.exists() and any(a.out.iterdir()):
            raise ValueError("new output required")
        with ledger.connect(a.db) as db:
            db.execute("BEGIN")
            packet, info = build(db, a.index, budget=a.budget)
        files.save(a.out/"locators.json", packet)
        files.save(a.out/"local.json", info)
        print(ledger.compact(info["counts"]))
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, OverflowError, RecursionError):
        p.exit(2, "Invalid index, budget, ledger or output directory.\n")


if __name__ == "__main__":
    main()
