"""Read dated GeForce and Radeon quotes on cdgpu.cn without inferring prices or filling missing dates."""

from __future__ import annotations

import argparse
import http.client
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from . import article, fetch, files, ledger, model
from .brand_store import Page, content
from . import quote_http
from .quote_http import BOT, MAX_BYTES, SLUG, require, rules

HOST = "cdgpu.cn"
ORIGIN = "https://" + HOST
INDEX = ORIGIN + "/market/"
POLICY = ORIGIN + "/robots.txt"
CN = timezone(timedelta(hours=8))
LIMIT = 32
DISPLAY = "全新挂牌价"
USED = "二手成交均价"


def only(node, selector):
    result = node.findall(selector)
    require(len(result) == 1, "missing or duplicate " + selector)
    return result[0]


def root(raw, url):
    text = raw.decode("utf-8-sig")
    require(len(raw) <= MAX_BYTES and not article._GATE.search(text), "unavailable page")
    doc = Page()
    doc.feed(text)
    doc.close()
    canonical = only(doc.root, ".//link[@rel='canonical']")
    require(canonical.get("href") == url, "unexpected canonical link")
    return only(doc.root, ".//main")


def matches(slug, title):
    key = title.lower().replace(" ", "-")
    return slug == key or (not slug.endswith("gb") and re.fullmatch(slug + r"-[1-9][0-9]?gb", key))


def directory(raw):
    page = root(raw, INDEX)
    require(content(only(page, ".//h1")) == "显卡行情中心", "unexpected market heading")
    selected = {}
    for a in page.iter("a"):
        href = a.get("href", "")
        if not href.startswith("/market/") or not href.endswith("/"):
            continue
        slug = href[8:-1]
        if not SLUG.fullmatch(slug):
            continue
        name = content(a).removesuffix(" 价格走势")
        require(matches(slug, name), "wrong label on directory")
        require(selected.setdefault(slug, name) == name, "conflicting models")
    require(0 < len(selected) <= 120, "directory size")
    return selected


def get(url):
    require(url in (INDEX, POLICY) or (
        url.startswith(INDEX) and url.endswith("/") and SLUG.fullmatch(url[len(INDEX):-1])
    ), "invalid request")
    return quote_http.get(url)


def put(folder, name, body):
    with (folder / name).open("xb") as out:
        out.write(body)
    (folder / name).chmod(0o600)


def capture(folder, limit=12):
    require(type(limit) is int and 1 <= limit <= LIMIT, "detail limit")
    folder.mkdir(mode=0o700, parents=True)
    records = []
    delay = 0
    robot = None
    plan = [POLICY, INDEX]
    reason = "end"
    for index, url in enumerate(plan):
        if robot and not robot.can_fetch(BOT, url):
            reason = "robots"
            break
        if delay:
            time.sleep(delay + .05)
        receipt = {"url": url, "started": ledger.now()}
        try:
            raw = get(url)
            require(0 < len(raw) <= MAX_BYTES, "empty or oversized response")
        except (fetch.FetchError, OSError, http.client.HTTPException, ValueError) as e:
            receipt.update(observed=ledger.now(), error=type(e).__name__, status=getattr(e, "status", None),
                           retry_after=getattr(e, "retry_after", None))
            records.append(receipt)
            reason = "request"
            break
        receipt.update(status=200, observed=ledger.now(), sha256=sha256(raw).hexdigest())
        put(folder, f"{index:02d}.raw", raw)
        receipt["saved"] = ledger.now()
        records.append(receipt)
        try:
            if url == POLICY:
                robot, delay = rules(raw)
            elif url == INDEX:
                plan.extend(INDEX + k + "/" for k in list(directory(raw))[:limit])
            else:
                root(raw, url)
        except ValueError:
            reason = "layout"
            break
    receipt = {"type": "cdgpu-public-1", "limit": limit, "pages": records, "reason": reason}
    body = (ledger.compact(receipt) + "\n").encode()
    put(folder, "receipt.json", body)
    return {"sha256": sha256(body).hexdigest(), "pages": len(records), "reason": reason}

def row_day(node, observed):
    tag = only(node, "./time")
    s = tag.get("datetime", "")
    require(re.fullmatch(r"20\d\d-\d\d-\d\d", s) and s == content(node), "invalid quote date")
    day = date.fromisoformat(s)
    require(day <= observed.astimezone(CN).date(), "future quote")
    return s


def money(cell):
    s = content(cell)
    require(re.fullmatch(r"¥(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]{0,6})(?:\.[0-9]{1,2})?", s),
            "ambiguous CNY quote")
    value = int(Decimal(s[1:].replace(",", "")) * 100)
    require(0 < value <= 1_000_000_000, "unexpected quote size")
    return value


def body(table, headers):
    require([content(h) for h in only(table, "./thead/tr")] == headers, "column order")
    rows = list(only(table, "./tbody"))
    require(0 < len(rows) <= 120, "empty or long table")
    for tr in rows:
        require(tr.tag == "tr" and [c.tag for c in tr] == ["th"] + ["td"] * (len(headers) - 1)
                and not any(k in cell.attrib for cell in tr for k in ("rowspan", "colspan")),
                "irregular row")
        yield tr


def listed(raw, observed):
    """Market overview includes some cards without a product link, notably Radeon."""
    page = root(raw, INDEX)
    table = only(page, ".//table")
    require(content(only(table, "caption")) == "全新显卡最近报价", "wrong market table")
    cards = {}
    for label, clock, cost, _change in body(table, ["型号及显存", "报价日期", "挂牌价", "较上笔"]):
        name = content(label)
        slug = name.lower().replace(" ", "-")
        require(name not in cards and re.fullmatch(
            r"(?:RTX [345]\d{3}(?: Ti| SUPER| D| v2){0,2}|RX \d{4}(?: XT| GRE)?) [1-9]\d?GB",
            name), "conflicting or unrecognized model")
        link = label.findall("./a")
        if link:
            path = only(label, "./a").get("href", "")
            require(path.startswith("/market/") and path.endswith("/")
                    and SLUG.fullmatch(path[8:-1]) and matches(path[8:-1], name), "listing link mismatch")
            slug = path[8:-1]
        cards[name] = {"day": row_day(clock, observed), "fen": money(cost), "slug": slug}
    return cards


def series(raw, slug, name, observed):
    """Only table values are eligible. Never parse a buyback quote or a page's percent-change field."""
    require(SLUG.fullmatch(slug) and matches(slug, name), "invalid model")
    url = INDEX + slug + "/"
    page = root(raw, url)
    require(content(only(page, ".//h1")) == name + " 价格走势", "wrong model in detail")
    items = only(page, ".//section[@aria-label='同规格行情']")
    tables = items.findall("./table")
    require(1 <= len(tables) <= 2, "unexpected table count")
    output = {}
    for table in tables:
        label = content(only(table, "caption"))
        kind = {DISPLAY + " · 最近报价": "new", USED + " · 最近报价": "used"}.get(label)
        require(kind and kind not in output, "unrecognized or duplicate table")
        quotes = []
        for title, clock, cost in body(table, ["统计口径", "报价日期", "人民币"]):
            day = row_day(clock, observed)
            require(not quotes or day < quotes[-1]["day"], "dates must descend, no duplicates")
            sample = content(title)
            window = None
            if kind == "used":
                found = re.fullmatch(r"近([1-9][0-9]?)天均价", sample)
                require(found, "unrecognized average")
                window = int(found[1])
            else:
                require(sample == DISPLAY, "unexpected new-price label")
            quotes.append({"day": day, "window": window, "fen": money(cost)})
        output[kind] = quotes
    return output


def compare(rows, day):
    """Do not cross intervening dates, series, or averaging windows."""
    selected = {r["day"]: r for r in rows}
    if day not in selected:
        return {"status": "missing"}
    now = selected[day]
    value = {**now, "status": "one"}
    prior = selected.get((date.fromisoformat(day) - timedelta(days=1)).isoformat())
    if prior:
        if prior["window"] == now["window"]:
            value.update(status="pair", prior_fen=prior["fen"], delta_fen=now["fen"] - prior["fen"])
        else:
            value.update(status="window_changed")
    return value


def read(folder, name):
    path = folder / name
    require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= MAX_BYTES, "bad file")
    return path.read_bytes()


def instant(s):
    t = model.parse_time(s)
    require(ledger.stamp(t) == s, "non-canonical observation time")
    return t


def validate(folder, pin):
    require(not folder.is_symlink() and folder.is_dir(), "invalid session")
    data = read(folder, "receipt.json")
    require(sha256(data).hexdigest() == pin, "unrecognized receipt")
    book = files.decode(data)
    cap = book["limit"]
    require(book["type"] == "cdgpu-public-1" and type(cap) is int and 1 <= cap <= LIMIT, "bad limits")
    records = book["pages"]
    require(type(records) is list and 1 <= len(records) <= 2 + cap, "invalid pages")
    plan, models, parts = [POLICY, INDEX], {}, []
    prev, delay, robot = None, 0, None
    reason = "end"
    for i, record in enumerate(records):
        require(i < len(plan) and reason == "end" and plan[i] == record["url"], "unexpected route")
        url = plan[i]
        require(not robot or robot.can_fetch(BOT, url), "disallowed route")
        a = instant(record["started"])
        b = instant(record["observed"])
        require(a <= b and (prev is None or (a - prev).total_seconds() >= delay), "request time or pacing")
        if "error" in record:
            require(i + 1 == len(records) and "sha256" not in record, "error continued")
            reason = "request"
            break
        raw = read(folder, f"{i:02d}.raw")
        require(record["status"] == 200 and sha256(raw).hexdigest() == record["sha256"], "page drift")
        prev = instant(record["saved"])
        require(b <= prev, "saved before response")
        try:
            if url == POLICY:
                robot, delay = rules(raw)
            elif url == INDEX:
                models = directory(raw)
                plan.extend(INDEX + k + "/" for k in list(models)[:cap])
            else:
                root(raw, url)
        except ValueError:
            reason = "layout"
            require(i + 1 == len(records), "request after layout failure")
            break
        parts.append((record, raw))
    if reason == "end" and len(plan) != len(records):
        require(robot and not robot.can_fetch(BOT, plan[len(records)]), "unexpected truncation")
        reason = "robots"
    require(book["reason"] == reason, "stop reason")
    return book, models, parts


def replay(folder, pin, cutoff, day):
    require(isinstance(cutoff, datetime) and cutoff.utcoffset() is not None, "cutoff must have a zone")
    query = date.fromisoformat(day)
    require(query.isoformat() == day and query <= cutoff.astimezone(CN).date(), "invalid quote date")
    _, models, parts = validate(folder, pin)
    public = {}
    held = []
    market = {}
    for page, raw in parts:
        if instant(page["saved"]) >= cutoff or page["url"] == POLICY:
            continue
        when = instant(page["observed"])
        url = page["url"]
        if url == INDEX:
            try:
                market = listed(raw, when)
            except ValueError:
                held.append({"url": url, "reason": "summary layout"})
            for name, item in market.items():
                public[name] = {"name": name, "new": [{**{k: item[k] for k in ("day", "fen")}, "window": None}],
                                "origin": url, "observed": page["observed"]}
            continue
        slug = url[len(INDEX):-1]
        name = models[slug]
        try:
            history = series(raw, slug, name, when)
        except ValueError:
            held.append({"url": url, "reason": "detail layout"})
            continue
        item = market.get(name)
        if item:
            compare_at = [x for x in history.get("new", ()) if x["day"] == item["day"]]
            if not compare_at:
                held.append({"url": url, "reason": "summary and detail lack shared date"})
                history.pop("new", None)
            elif compare_at[0]["fen"] != item["fen"]:
                held.append({"url": url, "reason": "same-day disagreement"})
                history.pop("new", None)
        public[name] = {"name": name, "origin": url, "observed": page["observed"], **history}
    rows = []
    for _, data in sorted(public.items()):
        for k in ("new", "used"):
            if k in data:
                data[k] = [v for v in data[k] if v["day"] <= day]
        if not (data.get("new") or data.get("used")):
            continue
        data["on_day"] = {k: compare(data.get(k, []), day) for k in ("new", "used")}
        rows.append(data)
    return {"day": day, "cutoff": ledger.stamp(cutoff), "rows": rows, "held": held,
            "source": INDEX, "currency": "CNY", "unit": "fen",
            "limits": "挂牌与二手滚动均价分列，未核成交明细、样本数及原平台。回放按实际存档时间截断。"}


def coverage(view):
    """Count reported and comparable models after the existing date and receipt filters.

    Repetition is a reason to check the source, not proof of a missed update.
    A pair is never made across missing dates, series or windows.
    """
    daily = {}
    latest = {}
    for kind in ("new", "used"):
        seen = set()
        quoted = set()
        last = None
        for item in view["rows"]:
            name = item["name"]
            history = {q["day"]: q for q in item.get(kind, []) if q["day"] <= view["day"]}
            if history:
                seen.add(name)
                last = max(last or "", max(history))
            if view["day"] in history:
                quoted.add(name)
            for day, now in history.items():
                key = (day, kind, now["window"])
                counts = daily.setdefault(key, dict(day=day, series=kind, window=now["window"],
                                                      quoted=0, pairs=0, unchanged=0))
                counts["quoted"] += 1
                prior_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
                prior = history.get(prior_day)
                if prior and now["window"] == prior["window"]:
                    counts["pairs"] += 1
                    counts["unchanged"] += int(now["fen"] == prior["fen"])
        latest[kind] = {"in_history": len(seen), "on_day": len(quoted), "last": last}
    entries = []
    for key in sorted(daily):
        counts = daily[key]
        n = counts["pairs"]
        counts["check_repeat"] = n >= 10 and 10 * counts["unchanged"] >= 9 * n
        entries.append(counts)
    return {"day": view["day"], "cutoff": view["cutoff"], "source": view["source"],
            "latest": latest, "daily": entries, "review": len(view["held"])}


def digest(view):
    """First-pass shortlist only. Use the full replay for observation times and citations."""
    cards = []
    missing = {"new": 0, "used": 0}
    report = coverage(view)
    prior_day = (date.fromisoformat(view["day"]) - timedelta(days=1)).isoformat()
    checks = [d for d in report["daily"] if d["check_repeat"] and d["day"] in (prior_day, view["day"])]
    flagged = {(d["series"], d["window"]) for d in checks}
    for row in view["rows"]:
        for name, obs in row["on_day"].items():
            if obs["status"] == "missing":
                missing[name] += 1
                continue
            mark = obs["status"] == "pair" and (name, obs["window"]) in flagged
            cards.append([row["name"], name, obs["window"], obs["fen"],
                          None if mark else obs.get("delta_fen"), "check_repeat" if mark else obs["status"]])
    return {**{k: v for k, v in view.items() if k not in {"rows", "held"}},
            "latest": report["latest"], "check_repeat": checks,
            "columns": ["model", "series", "average_days", "price_fen", "delta_fen", "status"],
            "cards": cards, "unquoted_series": missing, "review": len(view["held"])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    take = sub.add_parser("capture", help="one serial public reading, no retries")
    take.add_argument("out", type=Path)
    take.add_argument("--limit", type=int, default=12, choices=range(1, LIMIT + 1))
    show = sub.add_parser("replay", help="check the pinned receipt and omit data saved at or after cutoff")
    show.add_argument("folder", type=Path)
    show.add_argument("--sha256", required=True)
    show.add_argument("--cutoff", required=True, type=model.parse_time)
    show.add_argument("--day", required=True, help="quoted day YYYY-MM-DD in China")
    mode = show.add_mutually_exclusive_group()
    mode.add_argument("--digest", action="store_true", help="compact first pass, omit history")
    mode.add_argument("--coverage", action="store_true", help="model counts and repeated values by day and window")
    arg = parser.parse_args(argv)
    if arg.mode == "capture":
        result = capture(arg.out, arg.limit)
        print(ledger.compact(result))
        return int(result["reason"] != "end")
    view = replay(arg.folder, arg.sha256, arg.cutoff, arg.day)
    if arg.coverage:
        view = coverage(view)
    elif arg.digest:
        view = digest(view)
    print(ledger.compact(view))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
