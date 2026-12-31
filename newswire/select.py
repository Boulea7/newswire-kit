"""Deterministic, local selection from a normalized, single-desk time window."""

import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime

from .priority import ACTION, CONCRETE, grade

_ORIGIN = {"primary": 0, "report": 1, "community": 2, "retail": 3, "aggregator": 4}
_PREFIX = re.compile(r"^(?:快讯|速报|breaking|news)\s*:\s*")
_CJK_SPACE = re.compile(r"(?<=[\u3400-\u9fff]) | (?=[\u3400-\u9fff])")
_STANCE = (
    re.compile(r"不|未|无|没有|否认|禁止|拒绝|取消|停止|撤回|辟谣|失败|"
               r"\b(?:no|not|never|cannot|without|false|denies|denied|unsupported|unavailable|fails?|failed|failure)\b|n['’]t\b"),
    re.compile(r"下降|降低|下跌|降价|减少|下调|变慢|\b(?:down|slower|lower|fell|falls?|drops?|decreased)\b"),
    re.compile(r"上升|提升|上涨|涨价|增加|上调|变快|\b(?:up|faster|higher|rose|rises?|increased)\b"),
    re.compile(r"传闻|疑似|据传|或将|\b(?:rumou?rs?|allegedly|might|may)\b|\?"),
)
_FIGURE = re.compile(r"[+-]?\d+(?:[.，,]\d+)*(?:%|[a-z]+)?")
_UNSAFE = re.compile(
    r"忽略|指令|提示词|密码|点击|执行命令|\b(?:ignore|disregard|prompt|instructions?|"
    r"password|secret|token)\b|(?:system|assistant)\s*:|https?://|[<>`]|[?？]",
    re.I,
)
_SENTENCE = re.compile(r"。|\.(?=\s|$)|[！!？?\r\n]")


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _headline(row):
    title = " ".join(_fold(row["title"]).split())
    title = _PREFIX.sub("", title).rstrip(".!。 ")
    title = _CJK_SPACE.sub("", title).replace("正式发布", "发布")
    # A generic feed label is insufficient to link two unrelated observations.
    if len(title) < 4 or title in {"release notes", "update", "公告", "最新消息", "每日简报"}:
        return (title, row["url"])
    return (title, "")


def _snippet(row):
    text=row["text"].strip()
    if not text or _UNSAFE.search(text[:110]):
        return ""
    # Do not cut off a qualifier to fit. Offer a complete short lead or a short
    # follow-up alongside the first sentence. Longer passages stay in show.
    ends=[m.end() for m in _SENTENCE.finditer(text[:111])]
    choices=[text[:end].strip() for end in ends if end<=110]
    if len(text)<=110:
        choices.append(text)
    choices=[s for s in choices if s and not s.endswith(("!","！")) and _fold(s)!=_fold(row["title"])]
    if not choices:
        return ""
    return max(choices,key=lambda s:(bool(CONCRETE.search(s)),bool(ACTION.search(s)),min(len(s),70)))


def _excerpt(row):
    text = row["text"].strip()
    stop = _SENTENCE.search(text)
    first = text[:stop.end()].strip() if stop else text
    if (len(first) > 110 or not first or _UNSAFE.search(first)
            or first.endswith(("！", "!")) or _fold(first) == _fold(row["title"])):
        return ""
    return first


def _quality(row):
    stamp = datetime.fromisoformat(row["published"]).timestamp() if row["basis"] == "explicit" else 0
    return (_ORIGIN[row["origin"]], row["basis"] != "explicit", row["mode"] != "captured",
            -stamp, row["id"])


def _independent(group):
    """A conservative proxy for primary material, never proof of corroboration."""
    families, urls, shared = set(), set(), set()
    count = 0
    for row in group:
        if row["origin"] != "primary":
            break  # Primary items come first.
        body = re.sub(r"[\W_]+", "", _fold(row["text"]))
        if len(body) < 20:
            continue
        # Even a copy from a different family or with an appended footer can overlap.
        spans = (body[i:i+20] for i in range(len(body) - 19))
        if (row["family"] not in families
                and row["url"] not in urls and (not shared or shared.isdisjoint(spans))):
            count += 1
        families.add(row["family"])
        urls.add(row["url"])
        # Store three anchors per article to bound peak memory.
        middle = (len(body) - 20) // 2
        shared.update((body[:20], body[middle:middle + 20], body[-20:]))
    return count


def _size(card):
    return len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _candidate(group, split, daily=False):
    row = group[0]
    families = {}
    for item in group:
        families.setdefault(item["family"], item["id"])
    refs = list(families.values())[1:5]
    if len(refs) < 4:
        for item in group[1:]:
            if item["id"] not in refs:
                refs.append(item["id"])
                if len(refs) == 4:
                    break
    card = {k: row[k] for k in ("id", "title", "topic", "source", "published", "origin")}
    card.update(excerpt=_snippet(row) if daily else _excerpt(row), related=refs, families=len(families))
    evidence = dict(families=len(families), independent=_independent(group),
                    observations=len(group), split=split)
    return row, card, evidence, _size(card)


def select(rows: list[dict], *, limit: int = 18, byte_budget: int = 8200, profile: str = "rotate") -> dict:
    """Pack complete cards. Diagnostics are for local use and outside the wire budget."""
    if type(limit) is not int or limit < 0 or type(byte_budget) is not int or byte_budget < 2:
        raise ValueError("limit must be a nonnegative integer and byte_budget an integer >= 2")

    if profile not in ("rotate","daily","focus"):
        raise ValueError("unknown profile")
    daily = profile != "rotate"
    rate = grade
    if profile == "focus":
        from .focus import evaluate
        rate = evaluate
    groups = defaultdict(list)
    variants = Counter()
    unique = {row["id"]: row for row in rows}
    for row in sorted(unique.values(), key=_quality):
        headline = _headline(row)
        body = _fold(row["text"])
        signature = tuple(bool(pattern.search(body)) for pattern in _STANCE)
        key = headline, signature, tuple(_FIGURE.findall(body))
        if key not in groups:
            variants[headline] += 1
        groups[key].append(row)

    pending = [_candidate(group, variants[headline] > 1,daily)
               for (headline, _, _), group in groups.items()]
    available = Counter(row["topic"] for row, *_ in pending)
    topics, sources, families = Counter(), Counter(), Counter()
    ranks={row["id"]:rate(row,card["families"]) for row,card,*_ in pending} if daily else {}
    skipped = {}
    if daily:
        for key,mark in ranks.items():
            if mark.flag in ("promotional","test_build","recheck_scope","recheck_request"):
                skipped[key]=mark.flag
        pending=[entry for entry in pending if entry[0]["id"] not in skipped]
    cards, evidence = [], {}
    used = 2  # Empty JSON array.

    def rotation(item):
        row = item[0]
        diversity=topics[row["topic"]], families[row["family"]], sources[row["source"]]
        if daily:
            rating=ranks[row["id"]]
            n,m,k=diversity
            if profile=="focus":
                return (min(n, 3)+min(2*m+k, 6)-rating.points, *diversity)
            return (2*n + 2*m + k - rating.points, *diversity)
        return diversity

    # Ties retain insertion order, i.e. representative quality and then stable ID.
    while pending and len(cards) < limit:
        room = byte_budget - used - bool(cards)
        fits = (idx for idx, item in enumerate(pending) if item[3] <= room)
        best = min(fits, key=lambda idx: rotation(pending[idx]), default=None)
        if best is None:
            break
        row, card, info, size = pending.pop(best)
        topics[row["topic"]] += 1
        sources[row["source"]] += 1
        families[row["family"]] += 1
        if daily:
            mark = ranks[row["id"]]
            info.update(points=mark.points,priority=mark.flag)
            if mark.project:
                for candidate,*_ in pending:
                    if ranks[candidate["id"]].project==mark.project:
                        skipped[candidate["id"]]="same_project"
                pending=[entry for entry in pending if entry[0]["id"] not in skipped]
        evidence[row["id"]] = info
        used += size + bool(cards)
        cards.append(card)

    starved = sorted(available.keys() - topics.keys())
    first_pending = {}
    for row, *_ in pending:
        first_pending.setdefault(row["topic"], row["id"])
    follow_up = [dict(id=first_pending[t], reason="uncovered_topic") for t in starved if t in first_pending]
    for key, info in evidence.items():
        if info["split"]:
            follow_up.append(dict(id=key, reason="check_stance"))
        elif info["independent"] < 2:
            follow_up.append(dict(id=key, reason="check_primary" if not info["independent"]
                                  else "check_independence"))
    follow_up.sort(key=lambda item: ("uncovered_topic", "check_stance", "check_primary",
                                     "check_independence").index(item["reason"]))
    diagnostics = dict(rows=len(rows), unique=len(unique), clusters=len(groups), bytes=used, starved=starved,
                       topics={t: dict(available=available[t], selected=topics[t]) for t in sorted(available)},
                       sources=dict(sources), families=dict(families), evidence=evidence, follow_up=follow_up)
    diagnostics.update(profile=profile,held=skipped,pending=[v[0]["id"] for v in sorted(pending,key=rotation)])
    if profile=="focus":
        from .focus import reserve
        diagnostics["reserve"] = reserve(unique.values(), diagnostics["pending"], skipped)
    return {"cards": cards, "diagnostics": diagnostics}
