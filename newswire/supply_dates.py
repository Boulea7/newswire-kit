"""Audit dates on archived ai.olbaba.com market and product pages offline."""
import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path

from .brand_store import Page, Rejected, check, content, digest, instant, one, read, unique_object

HOST = "https://ai.olbaba.com"
MARKETS = {
    "gpu": ("显卡", "显卡(GPU)"),
    "ram": ("服务器内存", "内存(RAM)"),
    "ssd": ("固态硬盘", "SSD(固态硬盘)"),
    "cpu": ("CPU处理器", "CPU处理器"),
}
ERRORS = (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError)


def fold(text):
    # For search and possible duplicate warnings only. Never use for identity or price joins.
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def day(value):
    try:
        result = date.fromisoformat(value)
        check(result.isoformat() == value, "expected YYYY-MM-DD")
        return result
    except (TypeError, ValueError):
        raise Rejected("invalid day, expected YYYY-MM-DD") from None


def amount(value):
    check(re.fullmatch(r"¥(?:[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})", value),
          "missing or invalid CNY amount")
    return int(value[1:].replace(",", ""))


def count(value):
    check(re.fullmatch(r"[1-9][0-9]{0,8}", value), "missing or invalid quote count")
    return int(value)


def batch(folder, prefix, limit, audit):
    manifest = read(folder, "integrity.json")
    metadata = json.loads(manifest, object_pairs_hook=unique_object)
    available = instant(metadata["available"])
    check(available <= limit, "batch unavailable by cutoff or in future")
    files = metadata["files"]

    def load(name):
        raw = read(folder, name)
        check(digest(raw) == files.get(name), f"{name} digest mismatch")
        return json.loads(raw, object_pairs_hook=unique_object)

    intent, requests = load("intent.json"), load("requests.json")
    targets = intent["targets"]
    check(isinstance(targets, list) and targets and len(set(targets)) == len(targets),
          "missing or duplicate targets")
    parent = intent.get("parent")
    if prefix == "d" and parent is not None:
        check(isinstance(parent, dict) and parent.get("manifest") == audit["b"]["manifest"],
              "wrong parent board")
        refs = parent.get("refs")
        check(isinstance(refs, list) and len(targets) == len(refs) == len(set(refs))
              and all(isinstance(ref, str) for ref in refs), "wrong row selection")
    pattern = r"/market/(gpu|ssd|cpu|ram)\.html" if prefix == "b" else r"/p/[a-z0-9-]+\.html"
    check(all(re.fullmatch(re.escape(HOST) + pattern, u) for u in targets), "unexpected target")
    check(isinstance(requests, list) and all(isinstance(r, dict) for r in requests), "bad log")
    if requests and requests[0]["url"] == HOST + "/robots.txt":
        requests = requests[1:]
    check([r["url"] for r in requests] == targets, "intent/request mismatch")
    audit[prefix] = dict(available=metadata["available"], manifest=digest(manifest),
                         intent=files["intent.json"], requests=files["requests.json"])
    if prefix == "d" and parent is not None:
        audit[prefix]["selected"] = refs
    for i, row in enumerate(requests):
        key = f"{prefix}{i}"
        audit[key] = {k: row.get(k) for k in ("url", "start", "end", "http", "server_date", "sha256")}
        yield key, folder, f"{i}.html", row, files, instant(intent["started_at"]), available


class StaticPage(Page):
    SKIP = Page.SKIP | {"details", "dialog", "object", "canvas"}

    def handle_starttag(self, tag, attrs):
        if tag in {"a", "link", "time", "tr", "td", "div", "table"}:
            check(len(attrs) == len(dict(attrs)), "duplicate HTML attribute")
        super().handle_starttag(tag, attrs)


def page(folder, name, row, files, started, available):
    url = row["url"]
    status = row["http"]
    check(type(status) is int and status == 200, f"HTTP {status}" if type(status) is int else "bad HTTP")
    check(row["status"] == "ok" and row["mime"] == "text/html"
          and row.get("final_url", url) == url, "unexpected response")
    start, end = instant(row["start"]), instant(row["end"])
    server = parsedate_to_datetime(row["server_date"])
    check(started <= start <= end <= available and server.tzinfo
          and format_datetime(server, usegmt=True) == row["server_date"]
          and start.replace(microsecond=0) <= server <= end, "clock mismatch")
    raw = read(folder, name)
    check(digest(raw) == row["sha256"] == files.get(name), "page digest mismatch")
    parser = StaticPage()
    parser.feed(raw.decode("utf-8"))
    parser.close()
    root = parser.root
    canonical = one(root.findall('.//link[@rel="canonical"]'), "canonical")
    check(canonical.get("href") == url and root.find(".//base") is None
          and all(n.get("content") == url for n in root.findall('.//meta[@property="og:url"]')),
          "URL mismatch")
    return one(root.iter("body"), "body"), url[len(HOST):], end.astimezone(timezone(timedelta(hours=8))).date()


def table(body, headings, caption=None):
    rows = one((t for t in body.iter("table")
                if [content(h) for h in t.findall("thead/tr/th")] == headings), "price table")
    if caption is not None:
        parent = one((element for element in body.iter() if rows in element), "trend section")
        index = list(parent).index(rows)
        check(index and parent[index - 1].tag == "h2" and content(parent[index - 1]) == caption,
              "trend heading must immediately precede its table")
    data = one(rows.findall("tbody"), "table body").findall("tr")
    check(data, "empty table")
    return data


def stats(body, pattern, observed):
    line = one((content(n) for n in body.findall('.//div[@class="sub"]')
                if "行情统计截至" in content(n)), "statistics day")
    match = re.fullmatch(pattern, line)
    check(match, "unexpected statistics heading")
    result = day(match[1])
    check(result <= observed, "statistics after capture")
    return result


def board(body, path, observed):
    market = Path(path).stem
    check(content(one(body.iter("h1"), "board title")) == MARKETS[market][0] + "价格行情",
          "board mismatch")
    stamp = stats(body, r"行情统计截至 (\S+) · [0-9]+ 个型号有统计记录", observed)
    data = table(body, ["型号", "最新日均价", "报价数"])
    names = Counter(content(row[0]) for row in data if len(row))
    for i, row in enumerate(data, 1):
        for anchor in row.iter("a"):
            yield anchor.get("href"), (market, stamp, i, row, names[content(anchor)])


def metric(hero, label):
    block = one((d for d in hero.iter("div") if any(content(s) == label for s in d.findall("span"))),
                label)
    return content(one(block.findall("b"), label))


def detail(body, path, observed, link, target):
    source, (market, stamp, index, row, same) = link
    check([c.tag for c in row] == ["td"] * 3, "invalid board row")
    anchor = one(row.iter("a"), "model link")
    name = content(anchor)
    check(name and name == content(row[0]), "ambiguous model")
    price, quotes = amount(content(row[1])), count(content(row[2]))
    group = path.startswith("/p/group-")
    category = MARKETS[market][1]
    if group:
        check(path.startswith(f"/p/group-{market}-"), "group category mismatch")
    crumb = one(body.findall('.//div[@class="crumb"]'), "breadcrumb")
    check(content(crumb) == f"首页 / {category} / {name}"
          and [a.get("href") for a in crumb.iter("a")] == ["/", f"/market/{market}.html"],
          "breadcrumb mismatch")
    title = name + (" 价格走势" if group else " 价格与行情")
    check(content(one(body.iter("h1"), "title")) == title, "model or scope mismatch")
    prefix = category + (" · 分组日均价走势" if group else "")
    latest = stats(body, re.escape(prefix) + r" · 行情统计截至 (\S+)", observed)
    check(latest <= stamp, "quote after board date")
    hero = one(body.findall('.//div[@class="hero"]'), "main quote")
    label = "最新日均价（合并品牌）" if group else "最新报价（含税）"
    top = content(one(hero.findall('./div[@class="price"]'), "main amount"))
    check(top.endswith(label) and amount(top.removesuffix(label)) == price, "main price or scope mismatch")
    clock = one(hero.iter("time"), "listing or group day")
    recorded = day(content(clock))
    check(clock.get("datetime") == str(recorded) and recorded <= observed, "time mismatch")
    line = content(one((n for n in hero.findall('./div[@class="sub"]') if clock in n), "date label"))
    if group:
        models = count(metric(hero, "组内在架型号数"))
        check(recorded == latest and line == f"最近报价日：{latest} · 覆盖 {models} 个在架型号"
              and amount(metric(hero, "最新日均价")) == price, "group summary mismatch")
    else:
        check(line == f"成色：全新 · 在架记录更新日期：{recorded}"
              and count(metric(hero, "最近报价日价格数")) == quotes, "listing summary mismatch")
    heading = name + (" 近 7 天均价走势" if group else " 近 7 天报价走势")
    check([content(n) for n in body.iter("h2") if "走势" in content(n)] == [heading],
          "trend heading mismatch")
    headers = ["日期", "当日均价", "报价数"] if group else ["日期", "当日价格", "价格数"]
    previous, gaps = None, []
    for tr in table(body, headers, heading):
        check([c.tag for c in tr] == ["td"] * 3, "invalid trend row")
        when, value, number = map(content, tr)
        current = day(when)
        if previous is None:
            check(current == latest and amount(value) == price and count(number) == quotes,
                  "latest trend mismatch")
        else:
            check(current < previous, "duplicate or unordered trend day")
            if not re.fullmatch(r"[1-9][0-9]{0,8}", number):
                gaps.append(when)
        previous = current
    result = dict(ref=f"{source}:{index}", name=name, kind="group_mean" if group else "item_tax_in",
                  cny=price, n=quotes, price_day=str(latest),
                  state="stale" if latest < target else "future" if latest > target else "same_day")
    if not group:
        result["listing_day"] = str(recorded)
        if recorded != latest:
            result["different_dates"] = True
    if same > 1:
        result["same_name_rows"] = same
    if gaps:
        result["excluded_no_count"] = gaps
    return result


def review(boards, details, target, cutoff=None, audit=False):
    target = day(target)
    limit = datetime.now(timezone.utc)
    if cutoff:
        limit = min(limit, instant(cutoff))
    sources, stamps, rows, failures = {}, {}, {}, {}
    links = defaultdict(list)
    similar = defaultdict(list)
    for prefix, folder in (("b", boards), ("d", details)):
        for key, *args in batch(folder, prefix, limit, sources):
            try:
                body, path, observed = page(*args)
                if prefix == "b":
                    entries = list(board(body, path, observed))
                    check(entries, "no visible board links")
                    stamps[key] = str(entries[0][1][1])
                    for href, data in entries:
                        links[href].append((key, data))
                        market, _, pos, row, _ = data
                        label = fold(content(row[0])) if len(row) else ""
                        if label:
                            similar[(market, label)].append(f"{key}:{pos}")
                else:
                    link = one(links[path], "board link")
                    verified = detail(body, path, observed, link, target)
                    if "selected" in sources["d"]:
                        check(verified["ref"] == sources["d"]["selected"][int(key[1:])],
                              "wrong selected board row")
                    possible = similar[(link[1][0], fold(verified["name"]))]
                    peers = [ref for ref in dict.fromkeys(possible) if ref != verified["ref"]]
                    if peers:
                        verified["check_other_rows"] = peers
                    rows[key] = verified
            except ERRORS as exc:
                failures[key] = str(exc) if isinstance(exc, Rejected) else "invalid page or response"
    known = max(instant(sources[k]["available"]) for k in ("b", "d"))
    snapshot = known.astimezone(timezone(timedelta(hours=8)))
    labels = {"board": "最新日均价", "item_tax_in": "最新报价（含税）／最近报价日价格数",
              "group_mean": "最新日均价（合并品牌）／报价数"}
    result = dict(day=str(target), cutoff=cutoff, publishable=False, scope="供应行情，非零售或成交",
                  available=snapshot.isoformat(), known_by_day_end=snapshot.date() <= target,
                  labels=labels, boards=stamps, counts=Counter(r["state"] for r in rows.values()),
                  rows=rows, failures=failures)
    if audit:
        result["sources"] = sources
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boards", type=Path)
    parser.add_argument("details", type=Path)
    parser.add_argument("--day", required=True, help="comparison date YYYY-MM-DD")
    parser.add_argument("--cutoff", help="archive availability cutoff with timezone")
    parser.add_argument("--audit", action="store_true", help="include URLs, timestamps and hashes")
    args = parser.parse_args()
    try:
        result = review(args.boards, args.details, args.day, args.cutoff, args.audit)
    except ERRORS as exc:
        reason = str(exc) if isinstance(exc, Rejected) else "invalid receipt"
        result = dict(publishable=False, rows={}, failures={"input": reason})
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return int(bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
