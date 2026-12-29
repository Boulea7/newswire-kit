"""Observe CFM's weekly channel table. Keep the quote date, snapshot clock and review date separate."""

import argparse
import http.client
import re
import time
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from . import article, fetch, files, ledger, model
from .brand_store import Page, content, one
from .dealer_table import fields
from .market_quotes import CN, body, instant, only, put, read
from .quote_http import BOT, CHANNEL, MAX_BYTES, MEMORY, get, require, rules

SCOPE = {"policy": MEMORY + "/robots.txt", **CHANNEL}
TYPE = "cfm-weekly-1"
HEADERS = ["产品", "本周价", "涨跌额", "涨跌幅", "上周价", "周高点", "周低点", "走势"]
NAMES = {"ram": "内存条", "ssd": "SSD"}
MODELS = {
    "ram": r"DDR[45] UDIMM [1-9][0-9]{0,2}GB [1-9][0-9]{3,4}",
    "ssd": r"SSD\((?:SATA 3|PCIe [345]\.0)\) [1-9][0-9]{0,3}[GT]B",
}


def cents(value):
    require(re.fullmatch(r"\$(?:0|[1-9][0-9]{0,5})\.[0-9]{2}", value), "ambiguous USD")
    price = int(Decimal(value[1:]) * 100)
    require(price > 0, "non-positive USD")
    return price


def parse_row(tr, kind):
    name, current, change, percent, previous, high, low, graph = tr
    link = only(name, "./a")
    ref = link.get("href", "")
    require(re.fullmatch(r"/price/ews/[1-9][0-9]{4,8}", ref)
            and only(graph, "./a").get("href") == ref, "product link mismatch")
    title = content(link)
    require(title == content(name) and re.fullmatch(MODELS[kind], title), "product label")
    now, then, hi, lo = map(cents, map(content, (current, previous, high, low)))
    require(lo <= now <= hi, "weekly range")
    delta = now - then
    require(re.fullmatch(r"[+-]?[0-9]{1,6}\.[0-9]{2}", content(change))
            and Decimal(content(change)) * 100 == delta, "change does not reconcile")
    rate = content(percent)
    require(re.fullmatch(r"[+-]?[0-9]{1,7}\.[0-9]{2}%", rate)
            and abs(Decimal(rate[:-1]) * then - delta * 100) <= Decimal("0.005") * then
            and Decimal(rate[:-1]) * delta >= 0, "percentage does not reconcile")
    return {"model": title, "url": MEMORY + ref, "current": now, "previous": then,
            "delta": delta, "high": hi, "low": lo}


def parse(raw, kind, observed):
    require(kind in CHANNEL and 0 < len(raw) <= MAX_BYTES, "page out of scope")
    text = raw.decode("utf-8-sig")
    require(not article._GATE.search(text), "unavailable page")
    doc = Page()
    doc.feed(text)
    doc.close()
    name = NAMES[kind]
    require(content(only(doc.root, ".//title")) == name + "(渠道)_报价中心_CFM闪存市场",
            "wrong market")
    path = CHANNEL[kind][len(MEMORY):]
    box = one((b for b in fields(doc.root, "price-box") if b.find(f"./nav//a[@href='{path}']") is not None),
              "channel")
    require(content(only(box, f"./nav//a[@href='{path}']")) == name + "(渠道市场)"
            and content(one(fields(box, "hb-box"), "currency")) == "$美元", "channel or unit")
    label = content(one(fields(box, "setup"), "publication"))
    require(re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2} 11:00", label), "unexpected time")
    reported = datetime.strptime(label, "%Y-%m-%d %H:%M").replace(tzinfo=CN)
    footer = re.sub(r"\s", "", content(doc.root))
    require(reported.weekday() == 1 and reported <= observed and "每周二11:00AM(GMT+8)更新" in footer
            and "上一个报价周" in footer, "week, timezone or publication date")
    table = one(fields(box, "price-table"), "table")
    data = [parse_row(tr, kind) for tr in body(table, HEADERS)]
    require(len(data) == len({r["url"] for r in data}) == len({r["model"] for r in data}),
            "duplicated model or reference")
    return {"source": CHANNEL[kind], "quoted": reported.isoformat(), "rows": data}


def capture(folder):
    """Take one serial pass only. Stop the whole run on the first failure."""
    folder.mkdir(parents=True, mode=0o700)
    pages, reason = [], "end"
    robot = None
    for key, url in SCOPE.items():
        if robot:
            if not robot.can_fetch(BOT, url):
                reason = "robots"
                break
            time.sleep(delay + .05)
        report = {"url": url, "started": ledger.now()}
        pages.append(report)
        try:
            raw = get(url)
            require(0 < len(raw) <= MAX_BYTES, "page size")
        except (fetch.FetchError, OSError, http.client.HTTPException, ValueError) as exc:
            report.update(observed=ledger.now(), status=getattr(exc, "status", None),
                          error=type(exc).__name__, retry_after=getattr(exc, "retry_after", None))
            reason = "request"
            break
        report.update(status=200, observed=ledger.now(), sha256=sha256(raw).hexdigest())
        put(folder, key + ".raw", raw)
        report["saved"] = ledger.now()
        try:
            if key == "policy":
                robot, delay = rules(raw)
            else:
                parse(raw, key, instant(report["observed"]))
        except ValueError:
            reason = "layout"
            break
    receipt = ledger.compact(dict(type=TYPE, pages=pages, reason=reason)) + "\n"
    put(folder, "receipt.json", receipt.encode())
    return dict(sha256=sha256(receipt.encode()).hexdigest(), pages=len(pages), reason=reason)


def validate(folder, pin):
    require(folder.is_dir() and not folder.is_symlink(), "session is not a directory")
    receipt = read(folder, "receipt.json")
    require(pin == sha256(receipt).hexdigest(), "unrecognized receipt")
    obj = files.decode(receipt)
    require(isinstance(obj, dict) and obj.get("type") == TYPE, "receipt version")
    reports = obj.get("pages")
    require(isinstance(reports, list) and 1 <= len(reports) <= len(SCOPE), "page count")
    pages = {}
    last = None
    reason = "end"
    for i, (kind, url) in enumerate(SCOPE.items()):
        if last is not None and not robot.can_fetch(BOT, url):
            reason = "robots"
            break
        require(i < len(reports), "truncated receipt")
        item = reports[i]
        require(isinstance(item, dict) and item.get("url") == url, "unexpected page")
        start, seen = instant(item.get("started")), instant(item.get("observed"))
        require(start <= seen and (last is None or start >= last + timedelta(seconds=delay)),
                "non-monotonic clock or rate limit")
        if "error" in item:
            require("saved" not in item and "sha256" not in item, "failed page has data")
            reason = "request"
            break
        raw = read(folder, kind + ".raw")
        require(item.get("status") == 200 and item.get("sha256") == sha256(raw).hexdigest(), "file mismatch")
        last = instant(item.get("saved"))
        require(seen <= last, "response after save")
        try:
            if kind == "policy":
                robot, delay = rules(raw)
            else:
                data = parse(raw, kind, seen)
                pages[kind] = dict(data, observed=item["observed"], saved=item["saved"], sha256=item["sha256"])
        except ValueError:
            reason = "layout"
            break
    used = i if reason == "robots" else i + 1
    require(obj.get("reason") == reason and used == len(reports), "unexpected stopping point")
    return pages


def replay(folder, pin, cutoff):
    require(cutoff.utcoffset() is not None, "cutoff offset")
    pages = {}
    for key, p in validate(folder, pin).items():
        if instant(p["saved"]) >= cutoff:
            continue
        gap = cutoff - model.parse_time(p["quoted"])
        freshness = "within_day" if gap <= timedelta(days=1) else (
            "earlier_week" if gap <= timedelta(days=7) else "check_date")
        pages[key] = dict(p, freshness=freshness)
    clocks = {p["quoted"] for p in pages.values()}
    return dict(currency="USD", unit="cent", basis="channel_vs_previous_quoted_week",
                cutoff=cutoff.isoformat(), missing=sorted(set(CHANNEL) - set(pages)),
                aligned=len(pages) == len(CHANNEL) and len(clocks) == 1, pages=pages)


def digest(view):
    """Keep old observations out of news pitches. Preserve source and clock per category."""
    result = {k: v for k, v in view.items() if k != "pages"}
    result["fields"] = ["model", "current", "delta", "low", "high"]
    result["pages"] = {}
    for kind, p in view["pages"].items():
        header = {k: p[k] for k in ("source", "quoted", "saved", "freshness")}
        fresh = p["freshness"] == "within_day"
        cards = [[r[k] for k in result["fields"]] for r in p["rows"]] if fresh else []
        result["pages"][kind] = dict(header, count=len(p["rows"]), cards=cards)
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    sub.add_parser("capture").add_argument("folder", type=Path)
    exp = sub.add_parser("replay")
    exp.add_argument("folder", type=Path)
    exp.add_argument("--sha256", required=True)
    exp.add_argument("--cutoff", required=True, type=model.parse_time)
    exp.add_argument("--digest", action="store_true")
    args = cli.parse_args(argv)
    if args.mode == "capture":
        result = capture(args.folder)
        print(ledger.compact(result))
        return int(result["reason"] != "end")
    result = replay(args.folder, args.sha256, args.cutoff)
    print(ledger.compact(digest(result) if args.digest else result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
