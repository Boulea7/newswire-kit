"""Recover a dated public wholesale chart from an archived product page, offline."""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
from xml.etree import ElementTree

from .files import decode
from .model import parse_time
from .wholesale import CN, HOST, LIMIT, NOTICE, PRODUCT, check

COST = r"(?:[1-9]\d{0,2}(?:,\d{3}){1,2}|[1-9]\d{0,7})"
DAY = r"20[0-9]{2}-[0-9]{2}-[0-9]{2}"


def amount(text):
    check(re.fullmatch(COST, text, re.ASCII), "invalid price")
    value = int(text.replace(",", ""))
    check(0 < value < 10**8, "price outside range")
    return value


def day(text):
    check(re.fullmatch(DAY, text) and date.fromisoformat(text).isoformat() == text, "invalid date")
    return date.fromisoformat(text)


def single(src, pattern):
    hits = re.findall(pattern, src, flags=re.S)
    check(len(hits) == 1, "missing or repeated element")
    return hits[0]


def plain(src):
    return " ".join(unescape(re.sub("<[^>]+>", " ", src)).split())


def geometry(svg):
    """Bind tooltip data to the actual vector marks. Never read the price from pixel height."""
    check(len(svg) < 60_000 and "<!" not in svg and "<?" not in svg and "&" not in svg, "unexpected markup")
    try:
        tree = ElementTree.fromstring(svg)
    except ElementTree.ParseError as exc:
        raise ValueError("invalid chart") from exc
    check(tree.get("aria-label") == "近几日报价走势" and tree.get("role") == "img", "different chart")
    check(tree.get("viewBox") == "0 0 660 190", "unexpected chart scale")
    for node in tree.iter():
        check(node.tag in {"svg", "defs", "linearGradient", "stop", "path", "polyline", "circle", "text"}
              and not node.attrib.keys() & {"display", "visibility", "style", "transform", "opacity", "hidden"}
              and all(not key.lower().startswith("on") for key in node.attrib),
              "unsupported chart structure")
    marks = list(tree.iter("circle"))
    lines = list(tree.iter("polyline"))
    check(len(lines) == 1 and 4 <= len(marks) <= 60 and len(marks) % 2 == 0, "chart size")
    coords = lines[0].get("points", "").split()
    check(len(coords)*2 == len(marks), "point count")
    points, heights = [], []
    last_x = None
    for i, token in enumerate(coords):
        visible, tip = marks[2*i:2*i+2]
        x, y = token.split(",")
        check(all(re.fullmatch(r"[0-9]{1,4}\.[0-9]", c) for c in (x, y)), "bad coordinate")
        check(all((m.get("cx"), m.get("cy")) == (x, y) for m in (visible, tip))
              and tip.get("class") == "tr-pt" and re.fullmatch(r"#[0-9A-Fa-f]{6}", visible.get("fill", ""))
              and visible.get("r") == "3.2" and tip.get("fill") == "transparent", "displaced point")
        check(0 < Decimal(x) < 660 and 0 < Decimal(y) < 190, "off chart")
        check(last_x is None or last_x < Decimal(x), "reordered marks")
        last_x = Decimal(x)
        d = tip.get("data-d", "")
        day(d)
        check(not points or points[-1][0] < d, "duplicate or out of order date")
        points.append([d, amount(tip.get("data-p", ""))])
        heights.append(Decimal(y))
    prices = [v for _, v in points]
    lo, hi = min(prices), max(prices)
    labels = [t.text or "" for t in tree.iter("text")]
    check(len(labels) == 4 and labels[0].startswith("¥") and labels[1].startswith("¥")
          and [amount(s[1:]) for s in labels[:2]] == [hi, lo]
          and labels[2:] == [points[0][0][5:], points[-1][0][5:]], "axis labels disagree")
    top, bottom = min(heights), max(heights)
    check((hi == lo) == (bottom == top), "collapsed chart")
    if hi > lo:
        for price, y in zip(prices, heights, strict=True):
            expected = top + (bottom-top)*(hi-price)/(hi-lo)
            # Printed coordinates have one decimal place. Check the affine scale, including rounding.
            check(abs(y-expected) <= Decimal("0.11"), "height disagrees with amount")
    return points


def parse(raw, *, sku, model, price, quoted, observed, cutoff, pin):
    check(isinstance(raw, bytes) and 0 < len(raw) <= LIMIT and sha256(raw).hexdigest() == pin,
          "unexpected archive")
    check(PRODUCT.fullmatch(sku) and type(price) is int and 0 < price < 10**8, "unexpected listing")
    check(isinstance(model, str) and 0 < len(model) <= 300 and model.isprintable(), "invalid model")
    received = parse_time(observed)
    check(received < parse_time(cutoff) and day(quoted) <= received.astimezone(CN).date(), "outside window")
    url = f"https://{HOST}/p/{sku}.html"
    raw_text = raw.decode("utf-8-sig")
    raw_text = re.sub(r"<!--.*?-->", "", raw_text, flags=re.S)
    check(not re.search(r"<!--|</?(?:template|noscript|iframe)\b", raw_text, flags=re.I),
          "ambiguous page content")
    records = [decode(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                                             raw_text, re.S)]
    check(all(isinstance(o, dict) for o in records), "unexpected structured records")
    dataset, = (r for r in records if r.get("@type") == "Dataset")
    product, = (r for r in records if r.get("@type") == "Product")
    offer = product.get("offers")
    check(isinstance(offer, dict) and url == dataset.get("url") == product.get("url") == offer.get("url")
          and quoted == dataset.get("dateModified") and product.get("name") == model
          and offer.get("priceCurrency") == "CNY" and offer.get("price") == str(price), "metadata mismatch")
    coverage = dataset.get("temporalCoverage")
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", raw_text, flags=re.S|re.I)
    check(not re.search(r"</?(?:script|style)\b", text, re.I), "incomplete document")
    check(single(text, r'<link rel="canonical" href="([^"]+)"\s*/?>') == url
          and plain(single(text, r"<h1\b[^>]*>(.*?)</h1>")) == model
          and single(text, r"<dt>报价日期</dt><dd>([^<]+)</dd>") == quoted
          and "未税" in text and "批发渠道" in text, "listing mismatch")
    points = geometry(single(text, r"<svg\b[^>]*>.*?</svg>"))
    check(coverage == points[0][0]+"/"+points[-1][0] and points[-1][0] < quoted, "chart coverage")
    body = single(text, r'<table class="tbl">.*?<tbody>(.*?)</tbody></table>')
    table = re.findall(r"<tr><td>("+DAY+r")</td><td>¥("+COST+r")</td></tr>", body, re.ASCII)
    check("".join(f"<tr><td>{d}</td><td>¥{v}</td></tr>" for d, v in table) == "".join(body.split())
          and len(table) == min(10, len(points)) and
          [[d, amount(v)] for d, v in table] == points[-len(table):][::-1], "table disagrees with chart")
    summary = plain(single(text, r'<div class="price-row">(.*?)</div>'))
    value = re.fullmatch(r"¥("+COST+r") (.*?) 上一报价 ¥("+COST+r")", summary, re.ASCII)
    check(value and amount(value[1]) == price and amount(value[3]) == points[-1][1], "conflicting previous price")
    delta = price-points[-1][1]
    if delta:
        check(value[2][:1] == ("↑" if delta > 0 else "↓") and amount(value[2][1:]) == abs(delta),
              "conflicting price change")
    else:
        check(value[2] in ("持平", "→0", "0"), "unknown change label")
    points.append([quoted, price])
    return dict(kind="wholesale_history_only", source=url, id=sku, observed=observed, quote_day=quoted,
                sha256=pin, table_rows=len(table), points=points, verified_checkout=0, notice=NOTICE)


def window(rows, start, end):
    """Return the complete calendar with nulls. Compare endpoints only when quoted."""
    first, last = day(start), day(end)
    span = (last-first).days+1
    check(isinstance(rows, (list, tuple)) and 1 <= span <= 366 and rows, "calendar range")
    dates = [(first+timedelta(days=i)).isoformat() for i in range(span)]
    out = {}
    for row in rows:
        check(row["kind"] == "wholesale_history_only" and row["id"] not in out, "unexpected or repeated row")
        prices = dict(row["points"])
        check(prices and len(prices) == len(row["points"]) and list(prices) == sorted(prices)
              and all(day(k) and type(v) is int and 0 < v < 10**8 for k, v in prices.items()), "invalid points")
        v = [prices.get(d) for d in dates]
        out[row["id"]] = dict(values=v, quoted=sum(x is not None for x in v),
                              delta=None if v[0] is None or v[-1] is None else v[-1]-v[0])
    return dict(dates=dates, series=out)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("html", type=Path)
    for key in ("sku", "model", "quoted", "observed", "cutoff", "sha256"):
        cli.add_argument("--"+key, required=True)
    cli.add_argument("--price", type=int, required=True)
    cli.add_argument("--from", dest="first", metavar="YYYY-MM-DD", help="first date of the optional window")
    cli.add_argument("--through", metavar="YYYY-MM-DD", help="last date of the optional window")
    args = cli.parse_args()
    if (args.first is None) != (args.through is None):
        cli.error("supply --from and --through together")
    try:
        check(args.html.is_file() and not args.html.is_symlink() and args.html.stat().st_size <= LIMIT,
              "unsafe file")
        row = parse(args.html.read_bytes(), sku=args.sku, model=args.model, price=args.price,
                    quoted=args.quoted, observed=args.observed, cutoff=args.cutoff, pin=args.sha256)
        if args.first is not None:
            check(day(args.through) <= day(args.quoted), "range ends after listing")
            row["window"] = window([row], args.first, args.through)
            del row["points"]
        print(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError):
        cli.error("unverified chart, receipt mismatch or incomplete source")


if __name__ == "__main__":
    main()
