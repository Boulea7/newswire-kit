"""Read an extra bounded set of title leads, with no change to either verified index."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from . import desk_index, gaps, ledger, model, reread

RULE = re.I | re.ASCII
PART = re.compile(
    r"主板|主機板|显卡|顯卡|顯示卡|显存|显芯|独显|内存|硬盘|記憶體|固态|固態|存储芯片|闪存|"
    r"处理器|處理器|晶圆|电源|主機電源|散热器|显示器|插槽|晶片|メモリ|半導体|グラフィック|메모리|"
    r"\b(?:motherboards?|mainboards?|gigabyte|asrock|intel|amd|radeon|nvidia|ryzen|geforce|"
    r"graphics cards?|processors?|chipsets?|memory|ram|ssd[s]?|nvme|hdd[s]?|cpus?|gpus?|"
    r"(?:g|lp)?ddr\d\w*|vram|[gs]?dram|nand|hbm\d?\w*|[lruc]?dimm[s]?|bios|uefi|"
    r"rtx[ -]?\d{4}|rx[ -]?\d{4}|am[45]|lga[ -]?\d{4}|power suppl(?:y|ies))\b", RULE)
MAKER = re.compile(r"华硕|微星|技嘉|华擎|聯發科|三星|海力士|铠侠|威剛|南亞科|美光|英伟达|英特尔|"
                   r"\b(?:asus|acer|msi|kingston|micron|sk hynix|wd|sandisk|lenovo|dell|samsung|tsmc)\b", RULE)
CHAIN = re.compile(
    r"库存|庫存|囤货|备货|備貨|分销|通路|砍价|合同|原厂|采购|供给|供需|禁售|禁令|管制|清单|"
    r"限制出口|供货|退货|停供|撤出|缺席|取消|砍掉|缺料|良率|产能|转单|保修|质保|召回|"
    r"\b(?:inventor(?:y|ies)|unsold|stockpile\w*|stockpiling|warehouse\w*|supply|supplies|"
    r"channel|contracts?|overpriced|blacklist\w*|bans?|cancels?|cancelled|withdraw\w*|"
    r"warrant(?:y|ies)|rma|recall\w*|yields?|production|discontinued|price[s]?)\b", RULE)
PLATFORM = re.compile(r"内存支持|板卡|主板|主機板|插槽|兼容|驱动|固件|晶片組|芯片组|频率墙|"
                      r"\b(?:motherboards?|mainboards?|chipsets?|socket[s]?|uefi|bios|drivers?|firmware|"
                      r"compatibility|pcie|am[45]|lga[ -]?\d{4})\b", RULE)
NUM = re.compile(r"\d+(?:[.]\d+)?\s*(?:元|美元|万|亿|颗|瓦|%|％|gb|tb|mhz|ghz|w\b|million|billion)|[$€¥￥]\s*\d", RULE)
MODEL = re.compile(r"(?<![A-Z0-9])[A-Z]{1,7}[- ]?[0-9]{3,5}[A-Z\d-]{0,6}(?![A-Z0-9])|锐龙|酷睿|型号|系列|架构", RULE)
TEST = re.compile(r"首测|对比|复测|实测|拆解|拆机|暴跌|实装|掉速|跑分|装机|性能损失|定位变化|"
                  r"\b(?:test(?:ed|s)?|benchmarks?|tear-?down|review|latency|retail sample|hands-on)\b", RULE)
EXIT = re.compile(
    r"退出|告别|放弃|将缺席|恐缺席|停供|撤销|撤出|停售|停止支持|不再推出|召回|阉割|砍掉|"
    r"停產|退場|中止|中断供货|生産終了|販売終了|断供|停止供货|转投|转向|"
    r"\b(?:cancell?ed|exit\w*|skips?|forego\w*|abandon\w*|scraps?|withdraw\w*|discontinu\w*|"
    r"recalls?|drops? (?:support|plans)|end of life|shelve[sd])\b", RULE)
AI_TERMS = re.compile(
    r"上下文|窗口|计费|配额|回退|门槛|区域|许可证|限额|中断|撤销|撤回|并发|权重|调用量|"
    r"\b(?:context window|rates?|quotas?|pricing|licenses?|deprecat\w*|sunset|limits?|open.weights?|"
    r"roll.?back|downtime|restrictions?|retire\w*|withdraw\w*)\b", RULE)


def classify(desk, title, old=False):
    """A lead warrants a read, not an assertion. Topic detection only uses current visible titles."""
    if gaps._LOOKBACK.search(title) or gaps._DISCOUNT.search(title):
        return None
    if desk == "ai":
        if AI_TERMS.search(title) or gaps._CONTRACT.search(title):
            return "terms"
        if gaps._BREAK.search(title):
            return "reliability"
        if gaps._ROLL.search(title) and (MODEL.search(title) or NUM.search(title)):
            return "release"
        return "prior" if old else None
    if desk != "hardware":
        raise ValueError("unknown desk")
    component = PART.search(title)
    if component or MAKER.search(title):
        if EXIT.search(title):
            return "withdrawal"
        if gaps._BREAK.search(title):
            return "reliability"
        if CHAIN.search(title) or gaps._CHANGE.search(title):
            return "supply"
    if gaps._DEVICE.search(title):
        return "prior" if old else None
    if component and PLATFORM.search(title):
        return "platform"
    if component and TEST.search(title):
        return "test"
    if component and (gaps._READY.search(title) or MODEL.search(title) or NUM.search(title)):
        return "component"
    return "prior" if old else None


def build(shelf, prior=None, *, budget=2400, skip_gaps=False):
    if type(budget) is not int or not 200 <= budget <= 16000:
        raise ValueError("expected a row budget of 200..16000 UTF-8 bytes")
    selected = set()
    if prior is not None:
        if (shelf.desk != prior.desk or shelf.view != prior.view
                or model.parse_time(prior.cutoff) >= model.parse_time(shelf.cutoff)):
            raise ValueError("expected an earlier cutoff of the same desk and view")
        # Only the intersection of stable evidence IDs can be promoted. No titles come from the old index.
        selected = prior.base & set(shelf.visible)
    shown = set(shelf.base)
    if skip_gaps:
        shown.update(shelf.lookup[r[1]] for r in gaps.build(shelf, previous=True)["rows"])
    def identity(k):
        row = shelf.rows[k]
        return (row["url"], desk_index._literal(row["title"]),
                model.parse_time(row["published"]).replace(microsecond=0))
    excluded = {identity(k) for k in shown}
    counts = Counter()
    queue = defaultdict(list)
    for key, row in shelf.visible.items():
        if key in shown:
            continue
        lane = shelf.audit[key]["lane"]
        if lane not in ("today", "previous"):
            counts["outside"] += 1
            continue
        old = key in selected
        tag = classify(shelf.desk, row["title"], old)
        if tag is None:
            counts["skip"] += 1
            continue
        quality = (lane != "today", row["origin"] == "community", not old, row["origin"] != "primary",
                   not NUM.search(row["title"]), not MODEL.search(row["title"]),
                   -model.parse_time(row["published"]).timestamp(), key)
        queue[tag].append(quality)
    lanes = {tag: deque(sorted(q)) for tag, q in queue.items()}
    used = Counter()
    items = []
    size = 2
    returned = 0
    # Round robin avoids allocating the whole budget to the busiest hardware feed.
    while any(lanes.values()):
        for tag in ("supply", "terms", "withdrawal", "platform", "reliability", "test", "component", "release", "prior"):
            if not lanes.get(tag):
                continue
            key = lanes[tag].popleft()[-1]
            signature = identity(key)
            if signature in excluded:
                counts["duplicate"] += 1
                continue
            family = shelf.rows[key]["family"]
            if used[tag, family] >= 3:
                counts["source_limit"] += 1
                continue
            item = [tag, *shelf._title(key)]
            cost = len(ledger.compact(item).encode()) + bool(items)
            if size + cost > budget:
                counts["overflow"] += 1
                continue
            used[tag, family] += 1
            returned += int(key in selected)
            items.append(item)
            excluded.add(signature)
            size += cost
            counts["displayed"] += 1
    if size != len(ledger.compact(items).encode()) or sum(counts.values()) + len(shown) != len(shelf.visible):
        raise ValueError("invalid byte or coverage count")
    return dict(batch=shelf.batch, earlier=prior.batch if prior is not None else None, counts=dict(counts),
                surfaced_again=returned, row_bytes=size, rows=items)


def shelf_from(path, folders):
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return reread.bind(db, folders)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--index", type=Path, action="append", required=True)
    parser.add_argument("--earlier-db", type=Path)
    parser.add_argument("--earlier-index", type=Path, action="append")
    parser.add_argument("--skip-gaps", action="store_true", help="skip the standard gaps --previous output")
    parser.add_argument("--budget", type=int, default=2400)
    args = parser.parse_args()
    if args.earlier_db and not args.earlier_index:
        parser.error("--earlier-db requires an index")
    try:
        current = shelf_from(args.db, args.index)
        before = shelf_from(args.earlier_db or args.db, args.earlier_index) if args.earlier_index else None
        print(ledger.compact(build(current, before, budget=args.budget, skip_gaps=args.skip_gaps)))
    except (OSError, KeyError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
