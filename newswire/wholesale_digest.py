"""Read a dated wholesale movers table. Audit yesterday's column against a sealed API list."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re

from .model import CONTROL, parse_time
from .wholesale import CN, NOTICE, ORIGIN, check, now, read_raw, replay

_CATEGORIES = {"gpu": "显卡", "ram": "内存", "cpu": "CPU", "ssd": "固态", "mb": "主板",
               "hdd": "机械硬盘", "monitor": "显示器", "psu": "电源", "case": "机箱"}
_HEADER = "<thead><tr><th>品类</th><th>型号</th><th>昨日</th><th>今日</th><th>幅度</th></tr></thead>"
_ROW = re.compile(
    r'<tr><td>([^<>]{1,16})</td><td><a href="/p/(([a-z]{2,10})-[a-z0-9]{10})\.html">'
    r'([^<>]{1,500})</a></td><td>¥([0-9,]{1,10})</td><td>¥([0-9,]{1,10})</td>'
    r'<td class="nw-(up|down)">([+-][0-9]{1,5}\.[0-9])%</td></tr>')
_LIMIT = 300_000


def _name(text):
    check(not CONTROL.search(text) and not re.search(r"[<>]", text), "unsafe label")
    return "".join(text.upper().split())


def _amount(text):
    value = int(text.replace(",", ""))
    check(0 < value < 100_000_000 and text in (str(value), format(value, ",")), "invalid yuan")
    return value


def _read_cells(table):
    body = re.fullmatch(re.escape(_HEADER) + r"\s*<tbody>(.*)</tbody>", table.strip(), re.S)
    check(body, "unexpected movers table")
    rest = body[1].strip()
    check(rest and len(rest) <= 50_000, "empty or too large movers table")
    n = 0
    while rest:
        match = _ROW.match(rest)
        check(match and n < 50, "unexpected mover")
        category, key, code, name, left, right, sign, rate = match.groups()
        name = unescape(name)
        check(_CATEGORIES.get(code) == category and _name(name), "unknown category or empty model")
        old, new = _amount(left), _amount(right)
        delta = new - old
        check(delta and sign == ("up" if delta > 0 else "down"), "wrong direction")
        exact = (Decimal(100) * delta / old).quantize(Decimal(".1"), rounding=ROUND_HALF_UP)
        check(rate == format(exact, "+.1f"), "inconsistent percentage")
        yield dict(id=key, category=code, model=name, previous_column=old, channel_cny=new,
                   difference=delta, percent=rate, direction=sign)
        n += 1
        rest = rest[match.end():].lstrip()


def _match(row, before):
    if before is None:
        return "not_checked"
    if row["category"] not in {"cpu", "gpu", "ram", "ssd"}:
        return "outside_list"
    items = before["items"]
    same_name = [k for k, v in items.items() if v["cat"] == row["category"] and
                 _name(v["name"]) == _name(row["model"])]
    prior = items.get(row["id"])
    if not prior:
        return "similar_name_other_id" if same_name else "id_missing"
    if row["id"] not in same_name or prior["name"] != row["model"]:
        return "changed_name"
    if len(same_name) > 1:
        return "ambiguous_name"
    if prior["exclude"]:
        return "prior_held"
    if prior["channel_cny"] != row["previous_column"]:
        return "price_conflict"
    return "same_id_name_price"


def parse(raw, *, day, observed, cutoff, pin, previous=None):
    check(type(raw) is bytes and 0 < len(raw) <= _LIMIT and sha256(raw).hexdigest() == pin,
          "unverified digest")
    end = date.fromisoformat(day)
    seen, stop = parse_time(observed), parse_time(cutoff)
    check(end.isoformat() == day and end <= seen.astimezone(CN).date() and seen <= now(), "invalid date")
    prior_hash = sha256(read_raw(previous / "receipt.json", 64_000)).hexdigest() if previous else None
    before = replay(previous) if previous is not None else None
    if before is not None:
        check(sha256(read_raw(previous / "receipt.json", 64_000)).hexdigest() == prior_hash,
              "changed previous receipt")
        check(before["date"] == (end - timedelta(days=1)).isoformat() and not before["lag_days"]
              and parse_time(before["available_at"]) < seen, "wrong previous list")
    text = raw.decode("utf-8-sig")
    text = re.sub(r"(?is)<!--.*?-->|<(script|style|template|noscript)\b[^>]*>.*?</\1\s*>", "", text)
    check(re.findall(r"<title>([^<]*)</title>", text) == [day + " 电脑硬件渠道行情日报｜电脑报价网"]
          and re.findall(r'<time datetime="([^"]+)">([^<]+)</time>', text) == [(day, day)]
          and re.findall(r"数据快照\s+([0-9-]+)", text) == [day]
          and "未税" in text, "unconfirmed quote date or basis")
    tables = text.split('<table class="nw-tbl">')[1:]
    moves = []
    for block in tables:
        table, delim, _ = block.partition("</table>")
        check(delim and len(table) <= 51_000, "invalid table")
        if "昨日" in table or "今日" in table or "幅度" in table:
            moves.append(list(_read_cells(table)))
    check(1 <= len(moves) <= 2, "missing or duplicated tables")
    directions = []
    for group in moves:
        signs = {r["direction"] for r in group}
        check(len(signs) == 1 and not signs.intersection(directions), "mixed or duplicated directions")
        directions.extend(signs)
    rows = [r for group in moves for r in group]
    check(len({r["id"] for r in rows}) == len(rows), "repeated item")
    for row in rows:
        row["check"] = _match(row, before)
    return dict(kind="wholesale_movers_only", date=day, observed=observed, cutoff=cutoff,
                post_cutoff=seen >= stop, sha256=pin, url=f"{ORIGIN}/news/{day}.html",
                previous_receipt=prior_hash,
                notice=NOTICE, verified_checkout=0, counts=dict(Counter(r["check"] for r in rows)), rows=rows)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("html", type=Path)
    for key in ("day", "observed", "cutoff", "sha256"):
        cli.add_argument("--" + key, required=True)
    cli.add_argument("--previous", type=Path, help="previous day's complete newswire.wholesale folder")
    args = cli.parse_args(argv)
    try:
        record = parse(read_raw(args.html, _LIMIT), day=args.day, observed=args.observed,
                       cutoff=args.cutoff, pin=args.sha256, previous=args.previous)
        print(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError, KeyError, OverflowError, OSError, IndexError, RecursionError):
        cli.error("unverified daily movers or previous receipt")


if __name__ == "__main__":
    main()
