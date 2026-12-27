"""Prioritize passages worth verifying before the final slate is fixed. Works on local evidence only."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import sqlite3

from . import beats, desk_index, files, ledger, worker

# These are cues for reading, never classifications of truth or market impact.
_FACT = re.compile(
    r"发布|解禁|确认|宣布|采购|承诺|出货|供应|推迟|中止|签署|关停|让利|更正|修复|恢复|阻止|停售|撤回|"
    r"终止|拒绝|取消|支持|部署|限额|验证|交付|改用|启用|调价|涨价|降价|回滚|收回|断供|改为|合并|"
    r"合作|定价|配额|投产|折扣|授权|上线|开放|販売|発表|供給|量產|採購|"
    r"\b(?:announc\w*|confirm\w*|tested|replaced|roll(?:ed|ing)? out|suspend\w*|change[ds]?|"
    r"recalled|cancel\w*|discontinued|restor\w*|licen[cs]\w*|cut|release[ds]?|fixe[ds]|"
    r"launch\w*|ship\w*|support\w*|resumed|ramped|introduced|approved|reject\w*|offer\w*)\b", re.I | re.ASCII)
_CONDITION = re.compile(
    r"除非|条件|前提|限于|只限|仅|仍未|不含|尚未|上限|以外|并非|不支持|不适用|无法|异常|失败|"
    r"不包括|不超过|不足|可能|预计|预期|推测|展望|据称|传闻|指出|否认|警告|例外|待确认|"
    r"\b(?:only|except|unless|if|until|excluding|despite|limited|not|no longer|cannot|"
    r"may|could|reportedly|unlikely|expects?|predicted|forecast\w*|alleg\w*|denied|warn\w*)\b", re.I | re.ASCII)
_LINK = re.compile(
    r"从而|因此|导致|以致|换取|取决于|受制于|为了|由于|原因|因为|引发|使得|令其|以换|带来|缘于|"
    r"造成|拉动|推动|加剧|替代|影响|有助于|转向|进而|拖累|伴随|换来|背后|衝擊|影響|要因|"
    r"\b(?:because|due to|in return|in exchange|in order to|as a result|resulting|"
    r"prompted|caused|leading to|drove|driven by|in response|attributed|allows?|so that)\b", re.I | re.ASCII)
_STUDY = re.compile(
    r"测试|实测|对照|样本|开销|延迟|提升|下降|相比|测得|成本|统计|环比|同比|收盘|调查|"
    r"\b(?:benchmarks?|survey|testing|measured|latency|dataset|samples?|average|compared|vs\.?|median)\b",
    re.I | re.ASCII)
_CHANGE = re.compile(r"澄清|更正|撤回|修正|变更|更新说明|更改|改口|误报|回滚|\b(?:erratum|clarification|correction|retraction|rollback)\b", re.I | re.ASCII)
_CHAPTER = re.compile(r"(?<![\d:])(?:(?:\d{1,2}):)?[0-5]?\d:[0-5]\d(?![\d:])")
_END = re.compile(r"(?<=[。！？])(?=[^”’」』])|(?<=[.!?])\s+(?=[A-Z0-9\u3400-\u9fff])|\n+")
_SKIP = re.compile(r"(?:https?://|www\.|[\w.+-]+@[\w.-]+\.[a-z]{2,}|[<>])", re.I)
_SOURCE = {"primary": 5, "report": 4, "retail": 1, "community": 0, "aggregator": 0}
_TOPICS = ("supply", "access", "interviews", "tests", "industry", "research", "tools", "drivers", "models")


def _spans(text):
    """Exact Python string offsets, with no reconstruction of missing context."""
    start = 0
    for m in _END.finditer(text):
        if text[start:m.start()].strip():
            yield start, m.start()
        start = m.end()
    if text[start:].strip():
        yield start, len(text)


def _safe(text):
    return not (_SKIP.search(text) or worker._unsafe(text))


def passage(row, *, limit=245):
    """Return a literal passage and offsets. Do not present isolated percentages as outcomes."""
    body = row["text"]
    if not body or desk_index._hold(row) or worker._unsafe(body):
        return None
    spans = list(_spans(body))
    candidates = []
    for i, (start, end) in enumerate(spans):
        text = body[start:end].strip()
        if not 12 <= len(text) <= limit or not _safe(text):
            continue
        start = body.index(text,start,end)
        end = start + len(text)
        hints = dict(action=_FACT.search(text), condition=_CONDITION.search(text),
                     change=_CHANGE.search(text), link=_LINK.search(text),
                     comparison=_STUDY.search(text), number=worker._DETAIL.search(text))
        if not any(hints.values()):
            continue
        score = (10 * bool(hints["change"]) + 5 * bool(hints["link"]) +
                 3 * bool(hints["action"]) + 2 * bool(hints["comparison"]) +
                 2 * bool(hints["number"]) + 2 * bool(hints["condition"]))
        if (row["desk"] == "hardware" and beats._CHIP.search(text)
                and (beats._FLOW.search(text) or hints["comparison"])):
            score += 4
        if row["desk"] == "ai" and (beats._ACCESS.search(text) or beats._DEV.search(text)):
            score += 2
        if hints["action"] and hints["link"]:
            score += 3
        if text.rstrip("。 .") == row["title"].rstrip("。 ."):
            score -= 6
        # Never glue distant quotes together. Also include an immediately
        # adjacent caveat or consequence when it fits the same card.
        prior = i and _CONDITION.search(body[slice(*spans[i-1])])
        other = False
        if i + 1 < len(spans):
            a,b = spans[i+1]
            next_text = body[a:b].strip()
            other = bool(_CONDITION.search(next_text) or _LINK.search(next_text))
            joined = body[start:b].rstrip()
            if other and len(joined) <= limit and _safe(joined):
                text, end = joined, start + len(joined)
                hints["adjacent"] = True
                score += 2
                other = False
        candidates.append((score, -i, dict(span=[start,end], text=text, score=score,
                           hints=[k for k,v in hints.items() if v], check_next=other,
                           check_previous=bool(prior))))
    if candidates:
        return max(candidates)[2]
    return None


def _collect(db, folders):
    if not 1 <= len(folders) <= 4:
        raise ValueError("supply 1–4 desk index folders")
    selected = {}
    runs = []
    window = None
    for folder in folders:
        old = files.read(folder/"local.json")
        local, wire = desk_index.build(db, **old["config"])
        if (ledger.compact(local) != ledger.compact(old) or
                ledger.compact(wire) != ledger.compact(files.read(folder/"index.json"))):
            raise ValueError("changed desk or evidence")
        cfg = local["config"]
        key = (cfg["desk"], cfg["cutoff"], cfg["view"], local["pool_digest"])
        if (window is not None and window != key) or local["batch"] in runs:
            raise ValueError("need distinct indices for one observation window")
        window = key
        runs.append(local["batch"])
        for n, k in enumerate(local["ids"], 1):
            selected.setdefault(k, (len(runs), n, local["audit"][k]))
    desk, cutoff, view, signature = window
    rows = ledger.window(db,desk,cutoff,hours=168,view=view)
    if ledger.fingerprint(rows) != signature:
        raise ValueError("changed pool")
    return [desk,cutoff,view,signature], runs, selected, {r["id"]:r for r in rows}


def build(db, folders, *, budget=6400, per_beat=3):
    """Attach a bounded secondary reading list; do not replace the original two indices."""
    if type(budget) is not int or not 256 <= budget <= 100000:
        raise ValueError("budget must be between 256 and 100000 bytes")
    if type(per_beat) is not int or not 1 <= per_beat <= 25:
        raise ValueError("per beat must be 1–25")
    window, runs, selected, rows = _collect(db, folders)
    desk, cutoff, view, signature = window
    audit, queues = {}, defaultdict(list)
    for key, (run,n,meta) in selected.items():
        row = rows[key]
        hidden = bool(meta.get("contact_hidden")) or desk_index._hold(row) or bool(worker._unsafe(row["text"]))
        beat = meta.get("beat") or beats.classify(dict(row,text="" if hidden else row["text"]))
        cue = passage(row) if not hidden else None
        chapter = beat == "interviews" and not hidden and len(_CHAPTER.findall(row["text"])) >= 3
        rec = audit[key] = dict(index=run, number=n, beat=beat, status="waiting", family=row["family"],
                                source=row["source"], body="hidden" if hidden else "summary" if row["text"] else "empty",
                                mode=row["mode"], basis=row["basis"], auto_publish=False)
        if not _safe(row["title"]):
            rec["status"]="held"
            continue
        flags = []
        if chapter:
            flags.append("chapters")
        if "repost" in meta["flags"]:
            flags.append("repost")
        if "version" in meta["flags"]:
            flags.append("versions")
        if "price" in meta["flags"] or beat=="offers":
            flags.append("check_price")
        if hidden:
            flags.append("body_held")
        if cue:
            rec["span"]=cue["span"]
            rec["hints"]=cue["hints"]
            if cue["check_previous"]:
                flags.append("read_previous")
            if cue["check_next"]:
                flags.append("read_next")
            flags.append("excerpt")
        else:
            flags.append("open_source")
        score = (cue["score"] if cue else 0) + _SOURCE[row["origin"]] + int(chapter)*8
        score += 2 if meta["lane"]=="today" else 0
        score += 3 if "version" in meta["flags"] else 0
        rec["score"]=score
        # A high-value paragraph and an otherwise uninformative interview title
        # require different next steps. The latter must stay visible as a lead.
        item = [run,n,meta["lane"],beat,row["origin"],flags,row["title"]]
        if cue:
            item.append(cue["text"])
        queues[beat].append((-score, run, n, key, item))
    groups = sorted(queues,key=lambda b: (_TOPICS.index(b) if b in _TOPICS else len(_TOPICS), b))
    # Rotate by beat and show different families first.
    for b in groups:
        encountered = Counter()
        ranked = []
        for c in sorted(queues[b]):
            family = rows[c[3]]["family"]
            ranked.append((encountered[family], c))
            encountered[family] += 1
        queues[b] = [c for _,c in sorted(ranked)]
    wire = dict(batch="0"*16,desk=desk,view=view,cutoff=cutoff,indices=runs,rows=[])
    size=len(ledger.compact(wire).encode())+1
    if size>budget:
        raise ValueError("header exceeds budget")
    sent = Counter()
    for i in range(max(map(len, queues.values()),default=0)):
        for beat in groups:
            if i>=len(queues[beat]):
                continue
            _,_,_,key,item=queues[beat][i]
            rec=audit[key]
            if sent[beat]>=per_beat:
                rec["status"]="beat_limit"
                continue
            amount=len(ledger.compact(item).encode())+int(bool(wire["rows"]))
            if size+amount>budget:
                rec["status"]="byte_limit"
                continue
            wire["rows"].append(item)
            rec["status"]="included"
            size+=amount
            sent[beat]+=1
    wire["batch"]=ledger.fingerprint([1,signature,budget,per_beat,wire])[:16]
    counts=dict(items=len(selected), included=len(wire["rows"]), bytes=size, by_beat=dict(sent),
                status=dict(Counter(x["status"] for x in audit.values())),
                bodies=dict(Counter(x["body"] for x in audit.values())))
    assert size==len(ledger.compact(wire).encode())+1 and "waiting" not in counts["status"]
    return wire, dict(version=1, pool_digest=signature, batch=wire["batch"], indices=runs,
                      budget=budget, per_beat=per_beat, counts=counts, audit=audit)


def main(argv=None):
    p=argparse.ArgumentParser(prog="python -m newswire.context",description=__doc__)
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("--index",type=Path,action="append",required=True,help="one desk folder, repeat up to four times")
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--budget",type=int,default=6400)
    p.add_argument("--per-beat",type=int,default=3)
    a=p.parse_args(argv)
    try:
        if a.out.exists() and any(a.out.iterdir()):
            raise ValueError("new output required")
        with ledger.connect(a.db) as db:
            db.execute("BEGIN")
            wire,info=build(db,a.index,budget=a.budget,per_beat=a.per_beat)
        files.save(a.out/"context.json",wire)
        files.save(a.out/"local.json",info)
        print(ledger.compact(info["counts"]))
    except (OSError,sqlite3.Error,TypeError,ValueError,KeyError,OverflowError,RecursionError):
        p.exit(2,"Invalid or changed desk, incompatible windows, budget or output.\n")


if __name__=="__main__":
    main()
