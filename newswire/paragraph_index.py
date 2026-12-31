"""Build a local review index or reopen original paragraphs by source hash and document ID."""

import argparse
import re
import unicodedata
from pathlib import Path

from . import paragraph_jobs as jobs

# Detect cues on a normalized copy only. Scores do not certify any claim.
_CORRECTION = re.compile(r"更正|勘误|修正为|纠正|撤回|澄清|有误|误报|作废|以.{1,12}为准|"
                         r"\b(?:erratum|correction|retracted|corrected)\b", re.I)
_PRICE = re.compile(r"售价|定价|标价|到手价|结算|券后|限购|限免|限时|优惠|会员价|补贴|"
                    r"涨价|降价|收费|免费|付费|标准价|不含税|含税|运费|仅限|只限|不适用|[¥$€£]\s*\d|\d\s*(?:美元|元|港币)|"
                    r"\b(?:usd|cny|coupon|members only)\b", re.I)
_LIMIT = re.compile(r"尚未|暂未|未能|并非|否认|不代表|不支持|不包括|不含|不能|无法|不会|没有|除外|"
                    r"例外|反例|受限|限制|只供|只在|仅|若|如果|需[要在]|必须|前提|截至|但|然而|"
                    r"不过|相反|预计|可能|计划|\b(?:unless|only|not|except|however|if|may)\b", re.I)
_EXCEPTION = re.compile(r"不在此列|暂未|尚未|不适用|不支持|不包括|不含|不享受|不能叠加|除外|例外|反例|并非|不代表|否认|而非")
_UNIT = re.compile(r"(?:\d|[一二三四五六七八九十两])\s*(?:[%‰万亿倍成张台块套家名人户分层次个款小时秒吨枚]|"
                   r"[kmgtp]?(?:b|bps|hz|w|wh|m|s|flops)\b|tokens?\b)", re.I)
_MECHANISM = re.compile(r"通过|利用|依靠|采用|基于|为了解决|由于|因为|导致|取决于|对比|实测|"
                        r"相比|其中|原理|\b(?:using|because|versus)\b", re.I)
_NUMBER = re.compile(r"\d")
_CELL = re.compile(r"[+−-]?\d[\d,.]*%?")
_CUES = {"correction": _CORRECTION, "price": _PRICE, "condition": _LIMIT,
         "unit": _UNIT, "number": _NUMBER, "process": _MECHANISM}


def _choose(doc):
    rows = doc["paragraphs"]
    if len(rows) <= 3:
        return {p["n"] for p in rows}, {}
    keep = {1, 2}
    signals, scores = {}, {}
    headline = set(re.findall(r"\d+(?:\.\d+)?", doc["title"].replace(",", "")))
    for p in rows:
        n = p["n"]
        text = unicodedata.normalize("NFKC", p["text"]).strip()
        cues = {k for k, pattern in _CUES.items() if pattern.search(text)}
        signals[n] = sorted(cues)
        if "correction" in cues:
            keep.update((max(1, n - 1), n))
        if "price" in cues or _EXCEPTION.search(text):
            keep.add(n)
        # Preserve unlabelled cells together with the preceding header or value.
        if _CELL.fullmatch(text):
            keep.update((max(1, n - 1), n))
        if text.startswith(("点此前往", "相关阅读", "参考资料")) or re.fullmatch("《[^》]+》", text):
            continue
        if len(text) < 6 and not cues:
            continue
        numbers = set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))
        scores[n] = (4 * bool(numbers & headline) + 5 * ("condition" in cues) + 4 * ("unit" in cues)
                     + 2 * ("process" in cues) + ("number" in cues))
    # Protected passages may exceed the soft target. Reserve one slot per risk
    # if earlier protected material did not already cover it.
    ranked = sorted(scores, key=lambda n: (-scores[n], n))
    for cue in ("condition", "unit", "process"):
        candidates = [n for n in ranked if cue in signals[n]]
        if candidates and keep.isdisjoint(candidates):
            keep.add(candidates[0])
    for n in ranked:
        if len(keep) >= max(3, (len(rows) + 1) // 2):
            break
        keep.add(n)
    return keep, signals


def _packet(doc, keep):
    return {**doc, "count": len(doc["paragraphs"]),
            "paragraphs": [p for p in doc["paragraphs"] if p["n"] in keep],
            "missing_context": [p["n"] for p in doc["paragraphs"] if p["n"] not in keep]}


def index(source):
    docs = jobs._documents(source)
    result = []
    for doc in docs.values():
        keep, signals = _choose(doc)
        packet = _packet(doc, keep)
        packet["omitted_cues"] = {str(n): signals[n] for n in packet["missing_context"] if signals[n]}
        result.append(packet)
    return {"review_only": True, "source_sha256": jobs._digest(source), "documents": result}


def reopen(source, expected, doc_id, numbers):
    docs = jobs._documents(source)
    jobs._require(jobs._digest(source) == expected and doc_id in docs, "source or document mismatch")
    doc = docs[doc_id]
    jobs._require(isinstance(numbers, list) and numbers and
                  all(type(n) is int and 1 <= n <= len(doc["paragraphs"]) for n in numbers)
                  and len(set(numbers)) == len(numbers), "invalid paragraph numbers")
    return {"review_only": True, "source_sha256": expected, "documents": [_packet(doc, set(numbers))]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--expect", help="source SHA-256 required to reopen")
    parser.add_argument("--id", help="document ID to reopen")
    parser.add_argument("--pick", nargs="+", type=int, help="original paragraph numbers to reopen")
    args = parser.parse_args(argv)
    selectors = (args.expect, args.id, args.pick)
    if any(v is not None for v in selectors) and not all(selectors):
        parser.error("use --expect, --id and --pick together")
    try:
        source = jobs._read(args.source)
        body = jobs.compact(reopen(source, *selectors) if args.pick else index(source))
        jobs._require(len(body.encode()) < 16_000_000, "output too large, group fewer documents")
        print(body)
    except UnicodeError:
        parser.error("invalid text encoding")
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
