"""Convert authorized, local product exports into unapproved file witnesses."""

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path
from secrets import token_hex
from unicodedata import normalize

from .model import parse_time
from .witness import IDENTITY, catalog

_REQUIRED = {"pair", *IDENTITY, "at", "selection", "stock"}
_PRIVATE = re.compile(
    r"地址|收件|收货|联系|电话|手机号码?|邮箱|姓名|订单|账号|帐号|买家|客户|用户|"
    r"证件|身份证|密码|密钥|凭据|令牌|链接|网址|授权|签名|验证码|"
    r"address|recipient|contact|(?<!i)phone|email|order|account|buyer|customer|user|"
    r"password|passwd|cookie|token|session|auth|secret|credential|(?:access|api|private)[_ -]?key|signature|url|https?|"
    r"www\.|@|[0-9]{11,}", re.I,
)
_UNITS = {"yuan": ("元", "yuan"), "fen": ("分", "fen")}


def _mapping(columns):
    if (not isinstance(columns, dict) or not _REQUIRED <= columns.keys()
            or len(columns) != len(_REQUIRED) + 2):
        raise ValueError("invalid column mapping")
    names = []
    for name in columns.values():
        if not isinstance(name, str) or not 1 <= len(name) <= 80:
            raise ValueError("invalid column name")
        label = normalize("NFKC", name).casefold()
        if (not re.fullmatch(r"[\w\u4e00-\u9fff][\w ()-]*", label)
                or label.strip() != label or _PRIVATE.search(label)
                or re.search(r"手机|mobile|name|设备号|住址|姓名|买方|卖家|昵称|快递|物流|微信|邮编|身份证|邮寄", label)):
            raise ValueError("unsafe column name")
        names.append(label)
    if len(set(names)) != len(names):
        raise ValueError("duplicate column mapping")

    for role in ("top", "button"):
        fields = [f"{role}_{unit}" for unit in _UNITS if f"{role}_{unit}" in columns]
        if len(fields) != 1:
            raise ValueError("explicit yuan or fen mapping required")
        field = fields[0]
        unit = field.split("_")[1]
        label = normalize("NFKC", columns[field]).casefold()
        marks = re.findall(r"元|分|角|块|厘|yuan|fen|jiao|cent|dollar|美金|欧币|港币|"
                           r"usd|eur|hkd|twd|jpy|krw|gbp|cad|aud|sgd|inr", label)
        if (len(marks) != 1 or marks[0] not in _UNITS[unit]
                or not label.endswith((f"({marks[0]})", f"_{marks[0]}"))):
            raise ValueError("missing or conflicting CNY unit in header")
    return {header: field for field, header in columns.items()}


def _amount(row, role):
    if role + "_yuan" in row:
        value = row[role + "_yuan"]
        if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", value):
            raise ValueError("invalid_amount")
        whole, _, fraction = value.partition(".")
        fen = int(whole) * 100 + int(fraction.ljust(2, "0"))
    else:
        value = row[role + "_fen"]
        if not re.fullmatch(r"[0-9]{1,9}", value):
            raise ValueError("invalid_amount")
        fen = int(value)
    if not 0 < fen <= 100_000_000:
        raise ValueError("invalid_amount")
    return fen


def _read(path, headers):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a local regular CSV file")
    groups = defaultdict(list)
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            names = next(reader, [])
            if len(names) != len(headers) or set(names) != headers.keys():
                raise ValueError("CSV headers must match the mapping exactly")
            fields = [headers[n] for n in names]
            for values in reader:
                if len(values) != len(fields):
                    raise ValueError("wrong CSV row width")
                row = dict(zip(fields, values))
                if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", row["pair"]):
                    raise ValueError("invalid sample group")
                groups[row["pair"]].append((reader.line_num, row))
    except (UnicodeError, csv.Error):
        raise ValueError("invalid UTF-8 CSV") from None
    return groups


def _sample(row, watches):
    item = watches.get(tuple(row[k] for k in IDENTITY))
    if not item or row["selection"] != item["selection"]:
        raise ValueError("watch_mismatch")
    label = normalize("NFKC", row["selection"])
    if _PRIVATE.search(label) or label.startswith(("=", "+", "-", "@")):
        raise ValueError("unsafe_selection")
    if row["stock"] not in ("in_stock", "sold_out", "unknown"):
        raise ValueError("invalid_stock")
    try:
        instant = parse_time(row["at"])
    except ValueError:
        raise ValueError("invalid_time") from None
    sample = dict(at=row["at"], selection=row["selection"], stock=row["stock"],
                  top_fen=_amount(row, "top"), button_fen=_amount(row, "button"))
    return item["watch"], instant, sample


def convert(path: Path, columns: dict, watchlist: list[dict]) -> dict:
    """Keep each pair in source order and never promote leads to observations."""
    watches = {tuple(w[k] for k in IDENTITY): w for w in catalog(watchlist).values()}
    groups = _read(path, _mapping(columns))
    witnesses, pending, issues = [], [], []
    leads = 0
    # Reject reuse across groups too, including equivalent UTC representations.
    seen = Counter()
    for group in groups.values():
        for _, row in group:
            try:
                seen[tuple(row[k] for k in IDENTITY), parse_time(row["at"])] += 1
            except ValueError:
                pass  # Report malformed timestamps during group validation.

    for group in groups.values():
        line = group[0][0]
        try:
            if len(group) > 2:
                raise ValueError("too_many_samples")
            samples = []
            for line, row in group:
                watch, instant, sample = _sample(row, watches)
                if seen[tuple(row[k] for k in IDENTITY), instant] > 1:
                    raise ValueError("duplicate_instant")
                if samples:
                    if watch != first_watch:
                        raise ValueError("watch_mismatch")
                    if not 0.8 <= (instant - start).total_seconds() <= 30:
                        raise ValueError("wrong_interval")
                else:
                    first_watch, start = watch, instant
                samples.append(sample)
        except ValueError as exc:
            issues.append(dict(line=line, reason=str(exc)))
            continue
        if len(samples) == 1:
            leads += 1
            issues.append(dict(line=line, reason="single_read"))
            continue

        evidence = "file-" + token_hex(12)
        witnesses.append(dict(v=2, via="file", platform=row["platform"], evidence=evidence,
                              product=watches[tuple(row[k] for k in IDENTITY)].copy(),
                              observed_at=samples[1]["at"], samples=samples))
        pending.append(dict(evidence=evidence, watch=watch, approved=False))
        if any(s["stock"] != "in_stock" for s in samples):
            issues.append(dict(line=line, reason="stock_not_confirmed"))
        if len({s[k] for s in samples for k in ("top_fen", "button_fen")}) != 1:
            issues.append(dict(line=line, reason="price_conflict"))

    counts = dict(rows=sum(map(len, groups.values())), leads=leads, witnesses=len(witnesses),
                  pending=len(pending), issues=len(issues))
    return dict(witnesses=witnesses, pending=pending, issues=issues, counts=counts)
