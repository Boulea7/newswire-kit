"""Reopen local qualifications in an extra=2 review packet, without changing the evidence."""

import argparse
import re
import unicodedata
from pathlib import Path

from . import paragraph_risk as risk

jobs = risk.base.jobs

# ASCII word boundaries also work when Chinese and English touch.
_PATTERNS = {
    "denial": r"无法|没法|未能|不受|不允许|并不能|不意味着|不保证|并无|并未|未获|未曾|"
              r"未(?:经|被)?(?:证实|确认|核实|批准|验证)|存疑(?!虑)|无证据|尚无|不成立|"
              r"驳回|拒绝|否决|驳斥|否认|质疑|反驳|反例|反证|"
              r"\b(?:den(?:y|ies|ied)|refut(?:e|es|ed)|disputed|unconfirmed|unverified|"
              r"\w+n't|cannot|no evidence|failed to|not (?!only\b|just\b)\w+)\b",
    "condition": r"只(?:有|能|在|限)|唯有|仅(?:当|在|限|适用)|必须|须在|不得|除非|"
                 r"如果|若非|一旦|即使|取决于|受制于|以[^。!?]{1,18}为前提|"
                 r"\b(?:if|unless|only (?:if|when|after|for|under|with)|provided that|"
                 r"subject to|requires?|must|depending on|except|conditional on)\b",
    "concession": r"尽管|虽然|虽说|即便|哪怕|纵然|固然|"
                  r"\b(?:although|though|even (?:if|when)|despite|in spite of|nevertheless)\b",
    "warning": r"警告|警示|告诫|提醒|谨防|须知|风险|隐患|疑虑|担忧|疑问|争议|约束|"
               r"\b(?:warn(?:s|ed|ing)?|caution|caveats?|risks?|concerns?|uncertain)\b",
    "turn": r"但是|然而|不过|反而|相反|(?<![冷退忘])却|而不是|反过来|反之|(?<!不)但(?!凡)|"
            r"\b(?:but|however|yet|instead|whereas|nonetheless|conversely)\b",
    "context": r"此前|原本|过去|一度|曾经|先前|源于|造成|原因|前提|测试环境|测试条件|测试.{0,8}版本|"
               r"\b(?:previously|formerly|prior to|background|baseline|test conditions|because)\b",
}
_CUES = {k: re.compile(v, re.I | re.ASCII) for k, v in _PATTERNS.items()}
_CONTINUATION = re.compile(r"^[\s“‘\"']*(?:但|然而|不过|尽管如此|反之|相反|这(?:一|个|种|些|意味着)|"
                           r"(?:but|however|yet|instead|this|these|that said)\b)", re.I | re.ASCII)
_TRAILING = re.compile(r"(?:[:;,]|\b(?:unless|provided that|only if)|除非|条件如下)$", re.I | re.ASCII)


def _normalize(raw):
    return " ".join(unicodedata.normalize("NFKC", raw).replace("’", "'").split())


def _navigation(text):
    return text.startswith(("点此前往", "相关阅读", "参考资料")) or re.fullmatch("《[^》]+》", text) is not None


def _signals(text):
    return [name for name, pattern in _CUES.items() if pattern.search(text)]


def _candidates(rows, missing):
    """Direct signals before weaker context. Add at most one hop, never cross a heading."""
    cues = {}
    adjacent = set()
    navigation = set()
    for row in rows:
        n = row["n"]
        text = _normalize(row["text"])
        if _navigation(text):
            navigation.add(n)
            continue
        signals = _signals(text)
        if not signals:
            continue
        if n in missing:
            cues[n] = signals
        for other, linked in ((n - 1, _CONTINUATION.search(text)), (n + 1, _TRAILING.search(text))):
            if linked and other in missing and all(
                row.get(k) == rows[other - 1].get(k) for k in ("section", "subheading")
            ):
                adjacent.add(other)
    for n in adjacent - navigation:
        cues.setdefault(n, ["adjacent"])
    return cues


def _priority(signals):
    if "denial" in signals or "concession" in signals or "condition" in signals:
        return 0
    return 1 if "warning" in signals or "turn" in signals else 2


def index(source, *, depth, max_bytes=None):
    """Depth 0 lists signals. Depths 1 and 2 reopen up to one and two paragraphs per article."""
    jobs._require(type(depth) is int and depth in (0, 1, 2), "invalid reading depth")
    jobs._require(max_bytes is None or type(max_bytes) is int and max_bytes >= 0, "invalid text budget")
    packet = risk.index(source, extra=2)
    docs = jobs._documents(source)
    packet.update(depth=depth, extra_text_bytes_per_doc=max_bytes)
    for item in packet["documents"]:
        doc = docs[item["id"]]
        rows = doc["paragraphs"]
        missing = set(item["missing_context"])
        if not missing:
            continue
        cues = _candidates(rows, missing)
        ranked = sorted(cues, key=lambda n: (_priority(cues[n]), -len(cues[n]),
                                             len(rows[n - 1]["text"].encode()), n))
        spent = 0
        added = []
        for n in ranked:
            if len(added) == depth or depth == 1 and _priority(cues[n]) > 0:
                break
            size = len(rows[n - 1]["text"].encode())
            if max_bytes is None or spent + size <= max_bytes:
                added.append(n)
                spent += size
        if cues:
            item["limit_cues"] = {str(n): cues[n] for n in ranked}
        if added:
            item["limit_added"] = added
            keep = {p["n"] for p in item["paragraphs"]}.union(added)
            item.update(risk.base._packet(doc, keep))
            for n in added:
                item["omitted_cues"].pop(str(n), None)
    return packet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--depth", type=int, required=True, choices=(0, 1, 2))
    parser.add_argument("--extra-text-bytes-per-doc", type=int,
                        help="cap added UTF-8 text per article, excluding metadata and the extra=2 baseline")
    args = parser.parse_args(argv)
    try:
        packet = index(jobs._read(args.source), depth=args.depth, max_bytes=args.extra_text_bytes_per_doc)
        body = jobs.compact(packet)
        jobs._require(len(body.encode()) < 16_000_000, "output too large, group fewer documents")
        print(body)
    except UnicodeError:
        parser.error("invalid text encoding")
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
