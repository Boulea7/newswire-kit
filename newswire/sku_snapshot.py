"""Import one explicitly named private PDD CSV. Never read its referenced media."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import stat
import unicodedata

LOCAL = timezone(timedelta(hours=8))
LIMIT = 16 * 1024 * 1024
LABELS = {"品类": "category", "品牌": "brand", "型号": "model", "CPU包装": "packaging",
          "规格原文": "selection", "优惠条件": "terms", "限购": "purchase_limit"}
MONEY = {"商品列表价_元": "listing", "规格展示价_元": "option", "底栏读数_元": "bottom",
         "提交前确认金额_元": "pre_submit", "售罄选项标价_元": "sold_out_label"}
FIELDS = ["记录编号", "商品分组", "库存状态", "店铺", "采集时间_北京时间", "来源", "规格证据",
          *LABELS, *MONEY]
SENSITIVE = re.compile(
    r"@|://|www\.|[\\]|(?:^|\s)(?:/|~|\.\.?/)|/(?:Users|home|tmp|var)/|\.(?:jpg|png|mov|mp4|csv)\b"
    r"|收件|收货|姓名|手机号|地址|联系|电话|身份证|用户|账户|账号|密码|验证码|订单号|支付码|微信"
    r"|cookie|secret|token|password|authorization|bearer|api[_-]?key|[?&]\w+="
    r"|(?:\d[ -]?){11}|[a-z0-9_-]{40,}", re.I)
POLICY = dict(platform="pdd", scope="private_historical_only", public_eligible=False,
              live_eligible=False, proves_payment=False, evidence_files_opened=False)


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest() if value else None


def normalized(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def fen(value):
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", value):
        return None
    whole, _, fraction = value.partition(".")
    amount = int(whole) * 100 + int(fraction.ljust(2, "0"))
    return amount if amount > 0 else None


def timestamp(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", value):
        try:
            return datetime.fromisoformat(value).replace(tzinfo=LOCAL)
        except ValueError:
            pass
    return None


def parse(raw):
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError("expected UTF-8 BOM")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    header = next(reader, [])
    if not set(FIELDS) <= set(header) or len(set(header)) != len(header) or "" in header:
        raise ValueError("invalid CSV header")
    rows, ids = [], set()
    for index, values in enumerate(reader, 1):
        if len(values) != len(header) or index > 50000:
            raise ValueError("invalid CSV row count or width")
        row = {k: v.strip() for k, v in zip(header, values) if k in FIELDS}
        record = normalized(row["记录编号"])
        if not record or record in ids:
            raise ValueError("missing or duplicate record ID")
        ids.add(record)
        rows.append(row)
    if not rows:
        raise ValueError("no records")
    return rows


def observe(row, index, now):
    flags = []
    collected = timestamp(row["采集时间_北京时间"])
    if not collected or collected > now:
        flags.append("invalid_or_future_time")
    stock = row["库存状态"]
    if stock != "可选":
        flags.append("not_selectable")
        if stock not in ("已抢光", "暂不可选", "未确认"):
            stock = "未确认"
            flags.append("invalid_stock")
        if row["提交前确认金额_元"]:
            flags.append("unavailable_with_amount")
    if stock != "已抢光" and row["售罄选项标价_元"]:
        flags.append("contradictory_sold_out_label")
    if stock == "已抢光" and row["规格展示价_元"]:
        flags.append("sold_out_with_option_price")
    if not row["商品分组"]:
        flags.append("no_group")
    if not row["来源"]:
        flags.append("no_source")
    if not row["规格原文"]:
        flags.append("empty_selection")
    ref = unicodedata.normalize("NFKC", row["规格证据"]).replace("\\", "/")
    if not ref or ":" in ref or ref.startswith(("/", "~")) or ".." in ref.split("/"):
        flags.append("invalid_reference")
        ref = ""
    ref = "/".join(p for p in ref.split("/") if p not in ("", ".")).casefold()
    if not ref and "invalid_reference" not in flags:
        flags.append("invalid_reference")
    fields = {}
    for name, key in LABELS.items():
        value = row[name]
        # "颜色 / 容量" is a label separator. Never relax checks on a path prefix.
        probe = re.sub(r"(?<=\S) +/ +(?=\S)", " ", unicodedata.normalize("NFKC", value))
        if len(value) > 512 or not probe.isprintable() or SENSITIVE.search(probe):
            flags.append("redacted_" + key)
            value = None
        fields[key] = value or None
    amounts = {}
    for name, key in MONEY.items():
        amount = fen(row[name])
        if row[name] and amount is None:
            flags.append("invalid_" + key)
        amounts[key] = amount
    triple = [amounts[k] for k in ("option", "bottom", "pre_submit")]
    if None in triple:
        flags.append("missing_amount")
    elif len(set(triple)) != 1:
        flags.append("amount_mismatch")
    return dict(row=index, record_hash=digest(row["记录编号"]), group_hash=digest(normalized(row["商品分组"])),
                shop_hash=digest(row["店铺"]), source_hash=digest(row["来源"]), reference_hash=digest(ref),
                collected_at=collected.isoformat() if collected else None, stock=stock, **fields,
                amounts_fen=amounts, reasons=flags)


def encode(doc):
    return (json.dumps(doc, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def prepare(raw, now):
    rows = [observe(r, i, now) for i, r in enumerate(parse(raw), 1)]
    groups = Counter(r["group_hash"] for r in rows if r["group_hash"])
    refs = Counter(r["reference_hash"] for r in rows if r["reference_hash"])
    pairs = Counter((r["group_hash"], normalized(r["selection"])) for r in rows
                    if r["group_hash"] and r["selection"])
    reasons = Counter()
    for r in rows:
        if groups[r["group_hash"]] > 1:
            r["reasons"].append("shared_group")
        if refs[r["reference_hash"]] > 1:
            r["reasons"].append("shared_reference")
        if pairs[r["group_hash"], normalized(r["selection"] or "")] > 1:
            r["reasons"].append("duplicate_selection")
        reasons.update(r["reasons"])
        r["status"] = "needs_review" if r["reasons"] else "historical_candidate"
        r["historical_candidate_fen"] = None if r["reasons"] else r["amounts_fen"]["pre_submit"]
    clocks = sorted(r["collected_at"] for r in rows if "invalid_or_future_time" not in r["reasons"])
    meta = dict(schema="sku-snapshot-v1", **POLICY, input_sha256=sha256(raw).hexdigest(),
                imported_at=now.isoformat(), first_collected_at=clocks[0] if clocks else None,
                last_collected_at=clocks[-1] if clocks else None)
    observations = encode(dict(**meta, observations=rows))
    summary = dict(**meta, observations_sha256=sha256(observations).hexdigest(),
                   rows=len(rows), groups=len(groups), counts=dict(Counter(r["status"] for r in rows)),
                   reasons=dict(reasons))
    return observations, summary


def ingest(source, out):
    if source.suffix.lower() != ".csv" or not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("expected one regular CSV")
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fp:
        if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode):
            raise ValueError("expected a regular file")
        raw = fp.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("CSV too large")
    observations, summary = prepare(raw, datetime.now(LOCAL))
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    for name, data in (("observations.json", observations), ("summary.json", encode(summary))):
        with os.fdopen(os.open(out / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fp:
            fp.write(data)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    command = sub.add_parser("import", help="import one historical UTF-8 BOM snapshot")
    command.add_argument("source", type=Path)
    command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = ingest(args.source, args.out)
    except (OSError, ValueError, csv.Error):
        parser.error("import failed: check CSV format, permissions and unused output directory")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
