"""Review a repost against public plain text, or rank passages locally without a model.

Accepts only explicit local JSON. No network, command execution, claims of
independent corroboration or publication. A clock check uses supplied metadata,
not the filesystem clock or the current article as a proxy for an older version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

from .article import _GATE, _key, _safe
from .files import decode
from .model import parse_time, public_url

_RULES = {
    "attribution": (
        4,
        (
            r"记者|表示|透露|称|提到|指出|承认|受访|采访|走访|回复|证实|披露|解释|根据|据悉|"
            r"数据显示|according to|reported|\bsaid\b|survey"
        ),
    ),
    "cause": (
        5,
        (
            r"原因|因为|导致|造成|带动|由于|影响|推动|拖累|抑制|得益于|驱动|源于|促使|"
            r"because|due to|caused by|driven by|resulted in"
        ),
    ),
    "negative": (
        3,
        (
            r"尚未|未能|并非|未见|不再|没有|无法|否认|拒绝|不含|暂停|未必|不会|不代表|取消|"
            r"未获|不适用|失败|未证实|仍未|不能|不支持|无效|未经|\b(?:not|never|denied|failed)\b"
        ),
    ),
    "contrast": (
        2,
        (
            r"但|却|反而|不过|相反|转向|然而|即使|甚至|尽管|相对|仍然|转为|反超|"
            r"\b(?:however|instead|but|whereas|despite|although)\b"
        ),
    ),
    "condition": (
        3,
        (
            r"仅|除外|除非|除了|适用|条件|限制|限定|限于|至少|至多|可能|预计|预测|如果|部分|"
            r"前提|上限|下限|才可|才会|只有|只要|尚待|受限|若|豁免|"
            r"\b(?:only|except|unless|limited to|if|may|subject to|forecast)\b"
        ),
    ),
    "market": (
        2,
        (
            r"供给|供应|需求|供需|采购|交付|库存|订单|产能|备货|进口|出口|出货|存货|渠道|"
            r"\b(?:supply|demand|stock|inventory|orders?|shipment|capacity|lead time)\b"
        ),
    ),
    "delta": (
        2,
        (
            r"同比|环比|涨|跌|增长|减少|变化|增加|下滑|降低|下降|减缓|松动|反弹|延长|推迟|提升|"
            r"\b(?:increase|decline|rise|fall|change|decrease|reduced|delayed)\w*"
        ),
    ),
    "number": (
        2,
        (
            r"\d{1,18}(?:[.,]\d{1,12})?(?:[%％万亿倍元千成]|\s*(?:TB|GB|USD))|"
            r"[零〇一二两三四五六七八九十百千万亿廿半]{1,18}(?:点[零一二三四五六七八九]{1,12})?"
            r"(?:万|亿|兆|成|倍|元|台|月|年|天|家|件|条|套|吨|个百分点|分之)|"
            r"百分之[零一二两三四五六七八九十百千万亿点]+|\b\d+(?:\.\d+)?\b"
        ),
    ),
}
_RULES = {tag: (score, re.compile(pattern, re.IGNORECASE)) for tag, (score, pattern) in _RULES.items()}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rows(paragraphs):
    if isinstance(paragraphs, str):
        paragraphs = [p for p in paragraphs.splitlines() if p.strip()]
    if not isinstance(paragraphs, list) or not 1 <= len(paragraphs) <= 4000:
        raise ValueError("expected 1–4000 paragraphs or nonblank lines")
    if any(not isinstance(p, str) or not p.strip() or len(p) > 32000 for p in paragraphs):
        raise ValueError("invalid or oversize paragraph")
    if sum(map(len, paragraphs)) > 1_000_000:
        raise ValueError("article too long")
    return paragraphs


def _text(value, size, *, optional=False):
    if not isinstance(value, str) or len(value) > size or (not optional and not value.strip()):
        raise ValueError("invalid metadata")
    if not _safe(value):
        raise ValueError("unsafe metadata")
    return value


def _literal(text):
    # Keep sign, decimal point and unit punctuation for duplicate and quote checks.
    folded = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    return "".join(c for c in folded if c.isalnum() or c in ".%+-/≈≤≥")


def _tags(s):
    return [k for k, (_, pat) in _RULES.items() if pat.search(s)]


def _passage(n, text, seed):
    tags = _tags(text)
    score = sum(_RULES[tag][0] for tag in tags)
    key = _literal(text)
    if len(key) < 10:
        score -= 4
    if seed and key and key in seed:
        score -= 8
    return {"n": n, "text": text, "score": score, "tags": tags, "sha256": _sha(text)}


def _usable(p):
    return _safe(p) and not _GATE.search(p)


def rank_paragraphs(paragraphs, summary="", limit=3):
    """Rank complete original paragraphs, retaining one-based locations. No time assertion."""
    if type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("limit must be 1–12")
    seed = _literal(_text(summary, 4096, optional=True))
    ranked, seen = [], set()
    for n, text in enumerate(_rows(paragraphs), 1):
        if not _usable(text):
            continue
        key = _literal(text)
        if not key or key in seen:
            continue
        seen.add(key)
        ranked.append(_passage(n, text, seed))
    return sorted(ranked, key=lambda p: (-p["score"], p["n"]))[:limit]


def _date(raw, errors, field):
    if not raw:
        errors.append(field + "_missing")
        return None
    try:
        if isinstance(raw, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
            date.fromisoformat(raw)
            errors.append(field + "_date_only")
            return None
        return parse_time(raw)
    except ValueError:
        errors.append(field + "_invalid")
        return None


def _clocks(row, cutoff):
    errors = []
    published = _date(row.get("published"), errors, "published")
    observed = _date(row.get("observed_at"), errors, "observed")
    available = _date(row.get("available_at"), errors, "available")
    status = row.get("http_status", 200)
    if type(status) is not int or status != 200:
        errors.append(
            "http_" + str(status) if type(status) is int and 100 <= status <= 599 else "http_invalid"
        )
    if row.get("basis", "explicit") != "explicit":
        errors.append("non_explicit_publication")
    if row.get("precision", "second") not in ("second", "minute"):
        errors.append("publication_precision")
    if published:
        if published >= cutoff:
            errors.append("after_cutoff")
        elif cutoff - published > timedelta(days=1):
            errors.append("outside_24h")
        if row.get("precision") == "minute":
            if published.second or published.microsecond:
                errors.append("precision_conflict")
            if cutoff - published < timedelta(minutes=1):
                errors.append("minute_straddles_cutoff")
        if observed and published > observed:
            errors.append("future_at_observation")
    if observed and observed >= cutoff:
        errors.append("observed_late")
    if available and available >= cutoff:
        errors.append("available_late")
    if available and observed and observed > available:
        errors.append("available_before_observation")
    if "modified" in row:
        changed = _date(row["modified"], errors, "modified")
        if changed and (
            changed >= cutoff
            or (published and changed < published)
            or (observed and changed > observed)
        ):
            errors.append("version_time_conflict")
    return errors


def _times(row):
    result = {}
    for key in ("published", "modified", "observed_at", "available_at"):
        raw = row.get(key)
        why = []
        if _date(raw, why, key) or why == [key + "_date_only"]:
            result[key] = raw
    if row.get("precision") == "minute":
        result["precision"] = "minute"
    return result


def _article(row):
    if not isinstance(row, dict) or ("paragraphs" in row) == ("text" in row):
        raise ValueError("use one of paragraphs or text")
    return _rows(row.get("paragraphs", row.get("text")))


def review(row, cutoff, *, summary="", limit=3, whole=False, numbers=None, live=False):
    status = row.get("http_status", 200)
    failed = type(status) is not int or status != 200
    pars = [] if failed else _article(row)
    url = public_url(row["url"]) if "url" in row else None
    title = _text(row.get("title", ""), 512, optional=True)
    issues = _clocks(row, parse_time(cutoff))
    if not url or not title.strip():
        issues.append("source_incomplete")
    omitted = [i for i, s in enumerate(pars, 1) if not _usable(s)]
    if omitted:
        issues.append("filtered_paragraphs")
    if whole and numbers is not None:
        raise ValueError("select paragraph numbers or full text")
    if numbers is not None and (
        not numbers
        or any(type(n) is not int or not 1 <= n <= len(pars) for n in numbers)
        or len(set(numbers)) != len(numbers)
    ):
        raise ValueError("invalid paragraph selection")
    if failed or (live and issues):
        focus = []
    elif whole or numbers is not None:
        focus = [
            _passage(i, pars[i - 1], "")
            for i in (numbers or range(1, len(pars) + 1))
            if i not in omitted
        ]
    else:
        focus = rank_paragraphs(pars, summary, limit)
    if failed or (live and issues):
        # Do not leak a future headline or locator via the time-filtered view.
        title, url = "", None
    digest = _sha(json.dumps(pars, ensure_ascii=False, separators=(",", ":")))
    return {
        "title": title,
        "url": url,
        "cutoff": cutoff,
        "paragraphs": len(pars),
        "body_sha256": None if failed or (live and issues) else digest,
        "times": _times(row),
        "clocks": issues,
        "clock_ready": not issues,
        "filtered": omitted,
        "focus": focus,
        "mode": "live_filter" if live else "offline_review",
    }


def _anchor(seed, pars):
    """Longest shared 16–64-character window; never concatenate adjacent paragraphs."""
    if len(seed) < 16:
        return 0, None
    indexed = [(i, _literal(p)) for i, p in enumerate(pars, 1) if _usable(p)]
    for width in (64, 32, 24, 16):
        if len(seed) < width:
            continue
        grams = {seed[i : i + width] for i in range(len(seed) - width + 1)}
        for n, key in indexed:
            if any(key[i : i + width] in grams for i in range(len(key) - width + 1)):
                return width, n
    return 0, None


def match(lead, article, cutoff):
    """Conservative attribution, independent of whether a claim is true or timely."""
    stop = parse_time(cutoff)
    pars = _article(article)
    lead_url = public_url(lead.get("url"))
    article_url = public_url(article.get("url"))
    summary = _text(lead.get("summary"), 4096)
    origin_title = _text(article.get("title"), 512)
    title = _text(lead.get("title"), 512)
    ratio = SequenceMatcher(None, _key(title), _key(origin_title), autojunk=False).ratio()
    width, n = _anchor(_literal(summary), pars)
    issues = []
    if lead_url.split("#")[0] == article_url.split("#")[0]:
        issues.append("self_reference")
    publisher = _text(article.get("publisher", ""), 120, optional=True)
    desired = _text(lead.get("attributed_to", ""), 120, optional=True)
    if not _key(desired) or _key(desired) != _key(publisher):
        issues.append("publisher_unknown_or_conflicting")
    if lead.get("expected_host") != urlsplit(article_url).hostname:
        issues.append("host_unknown_or_conflicting")
    if lead.get("credited_author"):
        writer = _text(lead["credited_author"], 120)
        if not _key(writer) or _key(writer) != _key(
            _text(article.get("author", ""), 120, optional=True)
        ):
            issues.append("author_unknown_or_conflicting")
    if ratio < 0.72 or min(len(_key(title)), len(_key(origin_title))) < 5:
        issues.append("title_mismatch")
    if not n:
        issues.append("insufficient_body_overlap")
    polarity = _RULES["negative"][1]
    if bool(polarity.search(title)) != bool(polarity.search(origin_title)):
        issues.append("headline_negation_differs")
    values = re.compile(
        r"[+-]?\d{1,18}(?:\.\d{1,12})?(?:%|元|成|万|亿|倍|台|GB|TB|USD)?", re.IGNORECASE
    )

    def quantities(text):
        return set(values.findall(unicodedata.normalize("NFKC", text).casefold().replace("−", "-")))

    reversal = re.compile(r"上涨|增加|增长|提高|提升|恢复|批准|同意|上升")
    decline = re.compile(r"下跌|减少|下降|下滑|降低|暂停|拒绝|反对|下调")
    if (
        (reversal.search(title) and decline.search(origin_title))
        or (decline.search(title) and reversal.search(origin_title))
    ) and _key(title) != _key(origin_title):
        issues.append("headline_direction_review")
    if quantities(title) != quantities(origin_title):
        issues.append("headline_numbers_differ")
    if any(not _usable(p) for p in pars):
        issues.append("filtered_paragraphs")
    clocks = ["origin_" + v for v in _clocks(article, stop)] + [
        "lead_" + v for v in _clocks(lead, stop)
    ]
    start = _date(article.get("published"), [], "")
    relay = _date(lead.get("published"), [], "")
    if start and relay:
        lag = (relay - start).total_seconds()
        lower = lag - (60 if article.get("precision") == "minute" else 0)
        upper = lag + (60 if lead.get("precision") == "minute" else 0)
        if lag < 0 and upper <= 0:
            issues.append("origin_newer_than_repost")
        elif lower < 0:
            clocks.append("publication_order_uncertain")
        if lag >= 7 * 86400:
            issues.append("stale_origin")
    return {
        "url": article_url,
        "times": {"lead": _times(lead), "article": _times(article)},
        "cutoff": cutoff,
        "title_similarity": round(ratio, 4),
        "common_at_least": width,
        "anchor": n,
        "anchor_sha256": _sha(pars[n - 1]) if n else None,
        "reasons": issues,
        "source_match": not issues,
        "clocks": clocks,
        "clock_ready": not clocks,
        "status": "candidate" if not issues else "unresolved",
    }


def _load(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
        raise ValueError("need a regular JSON file under 4 MB")
    data = decode(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise TypeError("expected a JSON object")
    return data


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("rank", help="Find useful paragraphs in local plain text")
    r.add_argument("article", type=Path)
    r.add_argument("--cutoff", required=True, help="ISO 8601 with seconds and UTC offset")
    r.add_argument("--limit", type=int, default=3, choices=range(1, 13))
    r.add_argument("--live", action="store_true", help="Hide text if time or source checks fail")
    r.add_argument("--lead", type=Path, help="Check source and deprioritize repeated summary")
    r.add_argument("--expect", help="Expected body_sha256 for follow-up reads")
    show = r.add_mutually_exclusive_group()
    show.add_argument("--all", action="store_true", help="Every safe paragraph, in order")
    show.add_argument("--paragraphs", nargs="+", type=int, help="One-based paragraph numbers")
    m = sub.add_parser("match", help="Check local repost and article provenance")
    m.add_argument("lead", type=Path)
    m.add_argument("article", type=Path)
    m.add_argument("--cutoff", required=True)
    args = p.parse_args(argv)
    try:
        article = _load(args.article)
        lead = _load(args.lead) if args.lead else None
        pair = match(lead, article, args.cutoff) if lead is not None else None
        if args.command == "match":
            result = pair
        else:
            result = review(
                article,
                args.cutoff,
                summary=lead["summary"] if lead else "",
                limit=args.limit,
                live=args.live,
                whole=args.all,
                numbers=args.paragraphs,
            )
            if args.expect is not None and args.expect != result["body_sha256"]:
                raise ValueError("article version changed")
            if pair:
                result["link"] = pair
                if args.live and not (
                    result["clock_ready"] and pair["source_match"] and pair["clock_ready"]
                ):
                    result.update(focus=[], title="", url=None, body_sha256=None, clock_ready=False)
                    pair.update(url=None, anchor=None, anchor_sha256=None)
    except (OSError, ValueError, OverflowError, UnicodeError, TypeError, RecursionError):
        p.error("invalid input, paragraph selection or article hash; inspect local JSON")
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
