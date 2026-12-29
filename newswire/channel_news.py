"""Read two public 3DM hardware sections. Replay performs no requests. Neither mode runs page scripts."""

from __future__ import annotations

import argparse
import http.client
import re
import ssl
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from urllib.robotparser import RobotFileParser

from . import article, fetch, files, ledger, model, worker

HOST = "www.3dmgame.com"
ORIGIN = "https://" + HOST
SECTIONS = {"parts": (78, "电脑配件"), "technology": (35, "高新科技")}
STORY = re.compile(
    r"https://www\.3dmgame\.com/news/(20\d{2}(?:0[1-9]|1[0-2]))/[1-9]\d{5,9}\.html", re.ASCII
)
CN = timezone(timedelta(hours=8))
STAMP = "%Y-%m-%d %H:%M:%S"
# A speaker or original brand is distinct from an outlet that repeats a claim.
SIGNALS = {
    "distribution": r"分货|配额|分配.{0,6}(?:货源|颗|片)|供货|订单砍|砍单|断供|出货|停供|补货|到货|投片|渠道|减产|扩产",
    "revision": r"更正|修正|撤下|撤回|更改|回应|辟谣|删除|移除|改口|修改|延期|取消|推迟",
    "spec": r"换芯|缩水|复产|下架|重新上架|重返|停产|翻新|改版|混用|批次",
    "prices": r"涨价|降价|提价|售价|指导价|价格|成本|库存|调价|现货|报价",
    "buyer": r"退货|召回|保修|维修|故障|售后|质保|性能下降|闪退|蓝屏|卡顿|黑屏",
}
COMPONENTS = re.compile(
    r"显卡|内存|固态|显存|处理器|主板|电源|散热|装机|晶圆|芯片|硬盘|闪存|半导体|电脑|整机|显示器|机箱|台积电|英伟达|英特尔|"
    r"RTX|Radeon|GeForce|Ryzen|DDR[34567]|GPU|CPU|SSD|DRAM|NAND|HBM|NVMe|RDNA|锐龙|酷睿",
    re.I,
)
UNRELATED = re.compile(r"早报|日报|周报|一周汇总|新闻汇总|今日盘点|每日盘点|晚报|日刊|午报")
ATTRIBUTION = re.compile(
    r"(?:^|[，。！？,;：\s])(?:据|援引|引用|转自|来自)(?:国内|海外|国外|中国|台湾|渠道机构|媒体|外媒|台媒|日媒|网站|消息源|行业媒体| )*"
    r"([一-龥A-Za-z0-9_.-]{2,30}?)(?:的消息|的报道|的说法|报道|披露|发布|指出|称|消息|透露)"
)
UPSTREAM = (
    "博板堂",
    "快科技",
    "超能网",
    "IT之家",
    "VideoCardz",
    "BenchLife",
    "Wccftech",
    "Tom's Hardware",
    "UNIKO",
)
HIDDEN = re.compile(
    r"display\s*:\s*none|opacity\s*:\s*0(?:\.0*)?(?![0-9.])|visibility\s*:\s*hidden", re.I
)


def require(condition, label):
    if not condition:
        raise ValueError(label)


def section_url(name, page=1):
    require(name in SECTIONS and type(page) is int and 1 <= page <= 3, "unknown channel or page")
    return f"{ORIGIN}/news_{SECTIONS[name][0]}_{page}/"


def local_time(value):
    t = datetime.strptime(value, STAMP).replace(tzinfo=CN)
    require(t.strftime(STAMP) == value, "noncanonical publisher time")
    return t


def string(text):
    return " ".join(text.split())


def allowed(value):
    return (
        not model.CONTROL.search(value)
        and not worker._unsafe(value)
        and not article._GATE.search(value)
        and not UNRELATED.search(value)
    )


def active(attrs):
    data = dict(attrs)
    return (
        "hidden" in data
        or (data.get("aria-hidden") or "").lower() == "true"
        or HIDDEN.search(data.get("style") or "")
    )


class _Board(HTMLParser):
    def __init__(self):
        super().__init__()
        self.doc_title = []
        self.records = []
        self.record = None
        self.target = None
        self.bad = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class")
        if self.record is None:
            if tag == "title":
                self.target = (tag, "document", [])
            elif tag == "li" and cls == "selectpost":
                require(not self.target, "invalid list header")
                self.record = {}
                self.bad = bool(active(attrs))
            return
        require(tag != "li", "nested result")
        if active(attrs) or tag not in ("a", "span", "img", "div", "br", "strong", "em"):
            self.bad = True
        field = {("a", "bt"): "title", ("span", "time"): "clock", ("div", "miaoshu"): "lead"}.get(
            (tag, cls)
        )
        if field:
            require(
                not self.target and field not in self.record and len(a) == len(attrs),
                "mixed list fields",
            )
            self.target = (tag, field, [])
            if field == "title":
                self.record["url"] = a.get("href")
        elif self.target and self.target[0] == tag:
            self.bad = True

    def handle_endtag(self, tag):
        if self.target and tag == self.target[0]:
            _, key, parts = self.target
            self.target = None
            if key == "document":
                self.doc_title.append(string("".join(parts)))
            else:
                self.record[key] = string("".join(parts))
        if tag == "li" and self.record is not None:
            require(not self.target, "unclosed result")
            self.records.append((self.record, self.bad))
            self.record = None

    def handle_data(self, data):
        if self.target:
            self.target[2].append(data)


def inspect_list(body, name, page, seen):
    src = section_url(name, page)
    require(type(body) is bytes and 0 < len(body) <= 2_000_000, "page size")
    board = _Board()
    board.feed(body.decode("utf-8-sig"))
    board.close()
    require(
        not board.target
        and board.record is None
        and 1 <= len(board.records) <= 40
        and len(board.doc_title) == 1
        and board.doc_title[0].startswith(SECTIONS[name][1] + "_")
        and board.doc_title[0].endswith("3DM新闻"),
        "not a recognized section",
    )
    yielded, rejected, timestamps = [], Counter(), []
    for pos, (r, hidden) in enumerate(board.records, 1):
        url = r.get("url") or ""
        if hidden or not STORY.fullmatch(url):
            rejected["markup_or_link"] += 1
            continue
        try:
            stamp = local_time(r.get("clock", ""))
        except ValueError:
            rejected["clock"] += 1
            continue
        if stamp > seen or stamp.strftime("%Y%m") != STORY.fullmatch(url)[1]:
            rejected["date_conflict"] += 1
            continue
        timestamps.append(stamp)
        if not 3 <= len(r.get("title", "")) <= 300 or len(r.get("lead", "")) > 1200:
            rejected["fields"] += 1
            continue
        text = r["title"] + " " + r.get("lead", "")
        if not allowed(text):
            rejected["manual_review"] += 1
            continue
        signals = [k for k, pattern in SIGNALS.items() if re.search(pattern, text, re.I)]
        if name != "parts" and not COMPONENTS.search(text):
            rejected["other_beats"] += 1
            continue
        yielded.append(
            dict(
                url=url,
                title=r["title"],
                printed=stamp.isoformat(),
                observed=seen.isoformat(),
                basis="assumed",
                zone="Asia/Shanghai",
                locator=[src, pos],
                lead=r.get("lead", ""),
                signals=signals,
                raw=sha256(body).hexdigest(),
                section=name,
            )
        )
    return dict(
        url=src,
        section=name,
        total=len(board.records),
        rejected=dict(rejected),
        rows=yielded,
        oldest=min(timestamps).isoformat() if timestamps else None,
        newest=max(timestamps).isoformat() if timestamps else None,
        observed=ledger.stamp(seen),
    )


def short_list(pages, since, stop):
    """Collapse same-URL repetitions, withhold contradictory sightings. Stop is exclusive."""
    grouped, hidden = {}, []
    for board in pages:
        for r in board["rows"]:
            seen, t = map(model.parse_time, (r["observed"], r["printed"]))
            if since <= t <= seen < stop:
                grouped.setdefault(r["url"], []).append(r)
    rows = []
    for url, hits in grouped.items():
        if len({(r["printed"], r["title"], r["lead"]) for r in hits}) != 1:
            hidden.append(url)
            continue
        r = hits[0]
        signals = r["signals"]
        score = sum(
            4 if key in ("distribution", "revision", "spec", "buyer") else 1 for key in signals
        )
        headline = sum(1 for key in signals if re.search(SIGNALS[key], r["title"], re.I))
        rows.append(dict(r, mirrors=[s["locator"] for s in hits[1:]], priority=score + headline))
    rows.sort(key=lambda r: r["url"])
    rows.sort(key=lambda r: (r["priority"], r["printed"]), reverse=True)
    return rows, hidden


class _Article(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical, self.pieces = [], []
        self.tags, self.target, self.depth, self.roots = {}, None, 0, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class")
        if tag == "link" and a.get("rel") == "canonical":
            require(len(attrs) == len(a), "duplicate identity")
            self.canonical.append(a.get("href"))
        if tag == "div" and cls == "news_warp_center":
            require(not self.depth and not self.target, "ambiguous article")
            self.depth = 1
            self.roots += 1
        elif self.depth and tag == "div":
            self.depth += 1
        key = {("h1", "bt"): "headline", ("span", "weibo"): "outlet", ("div", "time"): "time"}.get(
            (tag, cls)
        )
        if self.depth or self.target or key:
            require(
                not active(attrs)
                and len(attrs) == len(a)
                and tag
                not in (
                    "script",
                    "template",
                    "iframe",
                    "form",
                    "input",
                    "style",
                    "noscript",
                    "object",
                ),
                "active or hidden copy",
            )
        if self.depth and tag == "p":
            key = "paragraph"
        if key:
            require(not self.target and key not in self.tags, "ambiguous field")
            self.target = (tag, key, [])
        elif self.target:
            require(self.target[0] != tag, "ambiguous scope")
            if tag == "br":
                self.target[2].append(" ")

    def handle_data(self, data):
        if self.target:
            self.target[2].append(data)
        elif self.depth:
            require(not data.strip(), "unparsed text")

    def handle_endtag(self, tag):
        if self.target and tag == self.target[0]:
            _, key, parts = self.target
            self.target = None
            value = string("".join(parts))
            if key == "paragraph":
                if value:
                    self.pieces.append(value)
            else:
                self.tags[key] = value
        if tag == "div" and self.depth:
            self.depth -= 1
            require(self.depth or not self.target, "unclosed paragraph")


def detail(body, row, observed):
    require(type(body) is bytes and 0 < len(body) <= 2_000_000, "unsupported detail length")
    document = body.decode("utf-8-sig")
    page = _Article()
    page.feed(document)
    page.close()
    require(
        page.canonical == [row["url"]]
        and page.roots == 1
        and not page.depth
        and not page.target
        and page.tags.get("headline") == row["title"],
        "article identity or layout",
    )
    pub = model.parse_time(row["printed"])
    visible = page.tags.get("time", "")
    require(visible.startswith("时间：") and local_time(visible[3:].strip()) == pub, "time mismatch")
    require(pub <= model.parse_time(row["observed"]) <= observed, "arrival order")
    # The publisher sometimes leaves a trailing comma. Read only static JSON fields.
    blocks = re.findall(
        r'<script type="application/ld\+json">\s*(\{[^<]{1,20000}\})\s*</script>', document
    )
    require(len(blocks) == 1, "missing or mixed date evidence")
    ld = files.decode(re.sub(r",\s*}\s*$", "}", blocks[0]))
    require(
        isinstance(ld, dict)
        and all(isinstance(ld.get(k), str) for k in ("@id", "title", "pubDate"))
        and isinstance(ld.get("upDate", ""), str),
        "bad metadata types",
    )
    require(
        ld["@id"] == row["url"]
        and string(ld["title"]).removesuffix("_3DM单机") == row["title"]
        and local_time(ld["pubDate"].replace("T", " ")) == pub,
        "metadata differs",
    )
    amended = local_time(ld["upDate"].replace("T", " ")) if ld.get("upDate") else None
    require(amended is None or pub <= amended <= observed, "revision timing")
    outlet = page.tags.get("outlet")
    require(outlet and len(outlet) <= 72 and allowed(outlet), "unknown outlet")
    require(
        1 <= len(page.pieces) <= 120 and sum(map(len, page.pieces)) >= 50, "insufficient article copy"
    )
    citations, names = [], []
    for i, text in enumerate(page.pieces, 1):
        require(allowed(text) and len(text) <= 3000, "manual text review")
        sources = [k for k in UPSTREAM if k.lower() in text.lower()]
        attributed = [
            dict(speaker=m[1], cue=m[0].strip(), start=m.start(), end=m.end())
            for m in ATTRIBUTION.finditer(text)
        ]
        for source in sources:
            if source not in names:
                names.append(source)
        citations.append(
            dict(
                n=i,
                sha256=sha256(text.encode()).hexdigest(),
                text=text,
                mentions=sources,
                apparent_attributions=attributed,
            )
        )
    hits = {
        k: [p["n"] for p in citations if re.search(pattern, p["text"], re.I)]
        for k, pattern in SIGNALS.items()
        if re.search(pattern, row["title"], re.I)
    }
    return dict(
        url=row["url"],
        title=row["title"],
        published=row["printed"],
        basis="assumed",
        observed=observed.isoformat(),
        updated=amended.isoformat() if amended else None,
        raw=sha256(body).hexdigest(),
        paragraphs=citations,
        printed_outlet=outlet,
        headline_keyword_hits=hits,
        unchecked_signals=[k for k, v in hits.items() if not v],
        mentions=names,
        family="3dmgame",
        body=ledger.fingerprint(page.pieces),
        review_only=True,
    )


BOT = "newswire-kit/1.0"
ROBOTS = ORIGIN + "/robots.txt"
LIMIT = 2_000_000
LISTS = {section_url(name, i) for name in SECTIONS for i in range(1, 4)}


def _request(url):
    require(url in LISTS or url == ROBOTS or STORY.fullmatch(url), "unexpected route")
    budget = fetch._Budget(18)
    conn = fetch._Connection(
        HOST, 443, timeout=budget.remaining(), context=ssl.create_default_context()
    )
    conn.budget = budget
    conn.proxy = fetch._proxy(HOST, frozenset({HOST}))
    if conn.proxy:
        conn.set_tunnel(HOST, 443, headers={"Host": HOST + ":443"})
    try:
        conn.request(
            "GET",
            url[len(ORIGIN) :],
            headers={"User-Agent": BOT, "Connection": "close", "Accept-Encoding": "gzip"},
        )
        with conn.getresponse() as res:
            if res.status != 200:
                raise fetch.FetchError(
                    "no retry", res.status, fetch._retry(res.getheader("Retry-After"))
                )
            return fetch._body(res, LIMIT, False, None, budget)[0]
    finally:
        conn.close()


def _rules(raw):
    data = raw.decode("utf-8-sig")
    require(
        re.search(r"(?im)^user-agent\s*:", data)
        and not article._GATE.search(data)
        and "<" not in data
        and len(raw) <= 500_000,
        "invalid policy",
    )
    policy = RobotFileParser()
    policy.parse(data.splitlines())
    rate = policy.request_rate(BOT)
    delay = max(3, policy.crawl_delay(BOT) or 0)
    if rate:
        require(rate.requests > 0, "invalid rate")
        delay = max(delay, rate.seconds / rate.requests)
    require(delay <= 60, "slow policy")
    return policy, delay


def _params(since, until, pages, budget):
    require(timedelta() < until - since <= timedelta(days=31), "expected a 1s to 31-day window")
    require(
        type(pages) is int and 1 <= pages <= 3 and type(budget) is int and 0 <= budget <= 12,
        "expected 1–3 list pages per section and 0–12 details",
    )
    return {
        "format": 2,
        "since": ledger.stamp(since),
        "until": ledger.stamp(until),
        "pages": pages,
        "budget": budget,
    }


def _bytes(path):
    require(
        not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= LIMIT,
        "bad receipt file",
    )
    return path.read_bytes()


def _write(path, raw):
    with path.open("xb") as fp:
        fp.write(raw)
    path.chmod(0o600)


def _selection(queue, rules, budget, holds):
    if not budget:
        return []
    allowed = []
    for row in queue:
        if rules.can_fetch(BOT, row["url"]):
            allowed.append(row)
        else:
            holds.append([row["url"], "disallowed"])
    pick = allowed[:budget]
    if budget > 1 and len(allowed) > budget:
        newest = max(allowed, key=lambda x: x["printed"])
        if newest not in pick:
            pick[-1] = newest
    return pick


def _collect(plan, visit):
    """Same list order, ranks, HTTP stops and scope during collection and verification."""
    since, until = map(model.parse_time, (plan["since"], plan["until"]))
    require(_params(since, until, plan["pages"], plan["budget"]) == plan, "unrecognized scope")
    state = {"pages": [], "queue": [], "conflicts": [], "verified": [], "holds": []}
    response = visit(ROBOTS, 0)
    if response is None:
        return state
    try:
        rules, delay = _rules(response[0])
    except (ValueError, RecursionError):
        state["holds"].append([ROBOTS, "policy"])
        return state
    for i in range(1, plan["pages"] + 1):
        for name in SECTIONS:
            url = section_url(name, i)
            if not rules.can_fetch(BOT, url):
                state["holds"].append([url, "disallowed"])
                continue
            response = visit(url, delay)
            if response is None:
                break
            try:
                state["pages"].append(inspect_list(response[0], name, i, response[1]))
            except (ValueError, RecursionError):
                state["holds"].append([url, "list_layout"])
                response = None
                break
        if response is None:
            break
    state["queue"], state["conflicts"] = short_list(state["pages"], since, until)
    if response is not None:
        for row in _selection(state["queue"], rules, plan["budget"], state["holds"]):
            url = row["url"]
            response = visit(url, delay)
            if response is None:
                break
            try:
                state["verified"].append(detail(response[0], row, response[1]))
            except (ValueError, RecursionError) as exc:
                reason = (
                    str(exc)
                    if str(exc)
                    in ("revision timing", "time mismatch", "metadata differs", "manual text review")
                    else "detail_layout_or_text"
                )
                state["holds"].append([url, reason])
                if article._GATE.search(response[0].decode("utf-8-sig", "ignore")[:8192]):
                    break
    return state


def capture(folder, *, since, until, pages=1, budget=5):
    plan = _params(since, until, pages, budget)
    require(datetime.now(timezone.utc) < until, "cutoff already passed")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    files.save(folder / "plan.json", plan)
    log = []

    def visit(url, delay):
        if delay:
            time.sleep(delay)
        record = {"url": url, "requested": ledger.now()}
        if model.parse_time(record["requested"]) >= until:
            record.update(error="cutoff", observed=record["requested"])
            log.append(record)
            return None
        raw = None
        try:
            raw = _request(url)
            require(0 < len(raw) <= LIMIT, "empty response")
        except fetch.FetchError as exc:
            record.update(
                error="http" if exc.status else "fetch",
                status=exc.status,
                retry_after=exc.retry_after,
            )
            raw = None
        except (ValueError, OSError, http.client.HTTPException):
            record.update(error="transport")
            raw = None
        record["observed"] = ledger.now()
        seen = model.parse_time(record["observed"])
        if raw is not None:
            _write(folder / f"{len(log):02d}.raw", raw)
            record.update(sha256=sha256(raw).hexdigest(), size=len(raw))
        log.append(record)
        files.save(folder / "receipts.json", log)
        return (raw, seen) if raw is not None and seen < until else None

    state = _collect(plan, visit)
    files.save(folder / "receipts.json", log)
    files.save(folder / "review.json", state)
    ready = ledger.now()
    seal = ledger.fingerprint([plan, log, state, ready])
    files.save(folder / "seal.json", {"sha256": seal, "available": ready})
    return replay(folder, expected=seal)


def replay(folder, *, expected=None, asof=None, blind=False):
    plan, log, saved, seal = [
        files.decode(_bytes(folder / (p + ".json"))) for p in ("plan", "receipts", "review", "seal")
    ]
    require(type(plan) is dict and isinstance(log, list) and len(log) <= 19, "invalid receipt set")
    ready = model.parse_time(seal["available"])
    pin = ledger.fingerprint([plan, log, saved, seal["available"]])
    require(
        seal == {"sha256": pin, "available": ledger.stamp(ready)}
        and (expected is None or expected == pin),
        "receipt pin mismatch",
    )
    index = 0
    until = model.parse_time(plan["until"])
    previous = None

    def visit(url, delay):
        nonlocal index, previous
        require(index < len(log), "missing response")
        r = log[index]
        requested, seen = map(model.parse_time, (r["requested"], r["observed"]))
        cutoff = r.get("error") == "cutoff"
        require(
            r["url"] == url
            and requested <= seen
            and ((requested >= until) == cutoff)
            and (
                previous is None
                or previous + timedelta(seconds=delay) <= requested + timedelta(milliseconds=1)
            ),
            "request receipt mismatch",
        )
        previous = seen
        index += 1
        if "error" in r:
            require(
                not ({"sha256", "size"} & r.keys())
                and r["error"] in ("http", "transport", "fetch", "cutoff"),
                "ambiguous response",
            )
            return None
        data = _bytes(folder / f"{index - 1:02d}.raw")
        require(r["sha256"] == sha256(data).hexdigest() and r["size"] == len(data), "raw mismatch")
        return (data, seen) if seen < until else None

    rebuilt = _collect(plan, visit)
    require(index == len(log) and ledger.compact(rebuilt) == ledger.compact(saved), "replay drift")
    require(
        previous is not None and previous <= ready <= datetime.now(timezone.utc),
        "unavailable evidence",
    )
    since = model.parse_time(plan["since"])
    if blind:
        require(
            expected == pin and asof is not None and since < asof <= until,
            "blind export needs a pin and a valid cutoff",
        )
        return {"review_only": True, "items": rebuilt["verified"] if ready < asof else []}
    stats = [
        {**{k: v for k, v in p.items() if k != "rows"}, "kept": len(p["rows"])}
        for p in rebuilt["pages"]
    ]
    bounds = {}
    for name in SECTIONS:
        sampled = [p for p in stats if p["section"] == name and p["oldest"]]
        first = min((p["oldest"] for p in sampled), default=None)
        bounds[name] = dict(
            oldest=first,
            newest=max((p["newest"] for p in sampled), default=None),
            reaches_since=bool(first and model.parse_time(first) <= since),
        )
    report = dict(
        sha256=pin,
        available=ledger.stamp(ready),
        coverage="partial_snapshot",
        bounds=bounds,
        plan=plan,
        lists=stats,
        holds=rebuilt["holds"],
        conflicts=len(rebuilt["conflicts"]),
        requests=len(log),
        failed=[r for r in log if "error" in r],
        late=sum(model.parse_time(r["observed"]) >= until for r in log),
        queued=len(rebuilt["queue"]),
        reviewed=len(rebuilt["verified"]),
        review_only=True,
    )
    if asof:
        require(model.parse_time(plan["since"]) < asof <= until, "replay outside window")
        groups = {"observed": [], "late_batch": [], "later_read": [], "revision_unknown_or_late": []}
        for story in rebuilt["verified"]:
            if model.parse_time(story["published"]) >= asof:
                continue
            if model.parse_time(story["observed"]) < asof:
                key = "observed" if ready < asof else "late_batch"
            elif story["updated"] and model.parse_time(story["updated"]) < asof:
                key = "later_read"
            else:
                key = "revision_unknown_or_late"
            groups[key].append(story["url"])
        report["diagnostic"] = {"exclusive_cutoff": ledger.stamp(asof), **groups}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="action")
    new = commands.add_parser("capture", help="collect public sections into a NEW private directory")
    new.add_argument("folder", type=Path)
    new.add_argument("--since", required=True, type=model.parse_time)
    new.add_argument("--until", required=True, type=model.parse_time)
    new.add_argument("--pages", type=int, default=1)
    new.add_argument("--budget", type=int, default=5)
    check = commands.add_parser(
        "replay", help="verify offline, optionally showing late research separately"
    )
    check.add_argument("folder", type=Path)
    check.add_argument("--expected")
    check.add_argument("--asof", type=model.parse_time)
    blind = commands.add_parser("blind", help="export only a verified batch ready before the cutoff")
    blind.add_argument("folder", type=Path)
    blind.add_argument("--expected", required=True)
    blind.add_argument("--asof", required=True, type=model.parse_time)
    args = vars(parser.parse_args(argv))
    action = args.pop("action")
    try:
        report = capture(**args) if action == "capture" else replay(**args, blind=(action == "blind"))
    except (TypeError, ValueError, KeyError, RecursionError, OSError, OverflowError) as exc:
        parser.error("unverified capture or invalid arguments (" + type(exc).__name__ + ")")
    print(ledger.compact(report))
    if action == "blind":
        return 0
    if (
        report["failed"]
        or report["late"]
        or report["holds"]
        or report["conflicts"]
        or not report["lists"]
    ):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
