"""Optionally reopen up to two high-risk omissions per article in a local paragraph index."""

import argparse
import re
import unicodedata
from pathlib import Path

from . import paragraph_index as base

_CONTRARY = re.compile(r"质疑|反驳|否认|反而|相反|并不|不再|没有|未明确|未获|未必|仍未|不会|"
                       r"不排除|消失|一旦|除非|前提|仅当|才可|能否|是否|而非|不等于|"
                       r"\b(?:unless|only if|contrary|denied|disputed)\b", re.I)
_VERSION = re.compile(r"版本|更新日志|修订|回滚|\d+\.\d+\.\d+|\bversion\b", re.I)
_DATA = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:%|‰|[万亿]?(?:美元|元|港币)|[万亿倍成张台块套家名人户分层次个款小时秒吨枚]|"
                   r"[kmgtp]?(?:bps|flops|hz|wh|mm|b|w|m|s|n|g)(?![a-z])|tokens?)", re.I)
_ACTION = re.compile(r"宣布|完成|开始|交付|推出|引入|通过|要求|披露|调整|实施|更换|转向|部署|负责|决定|呼吁|取消|拒绝")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _risk(raw):
    text = unicodedata.normalize("NFKC", raw).strip()
    if text.startswith(("点此前往", "相关阅读", "参考资料")) or re.fullmatch("《[^》]+》", text):
        return 0
    numbers = set(_NUMBER.findall(text.replace(",", "")))
    return (8 * bool(_CONTRARY.search(text)) + 5 * bool(_VERSION.search(text))
            + 3 * min(2, len(_DATA.findall(text))) + min(3, len(numbers))
            + 3 * bool(base._LIMIT.search(text)) + 2 * bool(base._MECHANISM.search(text))
            + 3 * bool(_ACTION.search(text)))


def index(source, *, extra):
    base.jobs._require(type(extra) is int and 0 <= extra <= 2, "invalid extra paragraph count")
    if not extra:
        return base.index(source)
    documents = []
    for doc in base.jobs._documents(source).values():
        keep, signals = base._choose(doc)
        scores = {p["n"]: _risk(p["text"]) for p in doc["paragraphs"] if p["n"] not in keep}
        ranked = sorted((n for n in scores if scores[n] >= 3), key=lambda n: (-scores[n], n))
        added = ranked[:extra]
        packet = base._packet(doc, keep.union(added))
        packet["omitted_cues"] = {str(n): signals[n] for n in packet["missing_context"] if signals[n]}
        packet["added"] = added
        documents.append(packet)
    return {"review_only": True, "source_sha256": base.jobs._digest(source),
            "extra": extra, "documents": documents}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--extra", type=int, required=True, choices=(0, 1, 2),
                        help="maximum additional passages per article, 0 reproduces the original index")
    args = parser.parse_args(argv)
    try:
        body = base.jobs.compact(index(base.jobs._read(args.source), extra=args.extra))
        base.jobs._require(len(body.encode()) < 16_000_000, "output too large, group fewer documents")
        print(body)
    except UnicodeError:
        parser.error("invalid text encoding")
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
