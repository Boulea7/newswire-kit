"""Audit a user-supplied Chinese main-board release table. No network, no PDF execution."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
import unicodedata

from . import desk_index, files, ledger, model


LIST = "https://www1.hkexnews.hk/listedco/listconews/index/lci.html?lang=zh"
HK = timezone(timedelta(hours=8))
STAMP = re.compile(r"[0-9]{2}/[0-9]{2}/20[0-9]{2} [0-2][0-9]:[0-5][0-9]")
CODE = re.compile(r"[0-9]{5}")
FILE = re.compile(
    r"https://www1\.hkexnews\.hk/listedco/listconews/sehk/"
    r"(?P<year>20[0-9]{2})/(?P<md>[0-9]{4})/(?P<doc>[0-9]{13})_c\.(?:pdf|htm)"
)
LIMIT = 8 * 1024 * 1024


def _check(valid):
    if not valid:
        raise ValueError("invalid public table")


def _plain(s, size):
    _check(isinstance(s, str) and 1 <= len(s) <= size and s.strip() and not model.CONTROL.search(s))
    return " ".join(s.split())


def _line(row):
    _check(isinstance(row, dict) and set(row) == {"cells", "title", "url"})
    cells = row["cells"]
    _check(isinstance(cells, list) and len(cells) == 4 and all(isinstance(c, str) for c in cells))
    stamp, codes, names, file = cells
    _check(STAMP.fullmatch(stamp))
    published = datetime.strptime(stamp, "%d/%m/%Y %H:%M").replace(tzinfo=HK)
    code = codes.split("\n")
    name = [_plain(n, 64) for n in names.split("\n")]
    _check(1 <= len(code) == len(name) <= 12 and len(set(code)) == len(code))
    _check(all(CODE.fullmatch(c) and c != "00000" for c in code))
    title = _plain(row["title"], 280)
    display = _plain(file.replace("\n", " "), 2048)
    _check(title in display)
    link = FILE.fullmatch(model.public_url(row["url"]))
    _check(link and link["doc"][:8] == link["year"] + link["md"])
    # The URL is an identity check, never a source of the release time.
    _check(link["doc"][:8] == published.strftime("%Y%m%d"))
    _check(not desk_index._hold({"title": title, "text": " ".join(name)}))
    return dict(url=row["url"], title=title, issuers=dict(zip(code, name)), published=published.isoformat())


def _match(s):
    return unicodedata.normalize("NFKC", s).casefold()


def inspect(snapshot, *, desk, cutoff, codes=(), terms=(), hours=24, adjacent=60):
    """Account for every row, including repeats, malformed rows and nonmatches."""
    _check(isinstance(snapshot, dict) and set(snapshot) == {"time", "url", "columns", "items"})
    _check(snapshot["url"] == LIST and isinstance(snapshot["columns"], list))
    _check(len(snapshot["columns"]) == 1 and isinstance(snapshot["columns"][0], str))
    _check(snapshot["columns"][0].split() in (["發放時間", "股份代號", "股份簡稱", "文件", "隱藏標題"],
                                               ["發放時間", "股份代號", "股份簡稱", "文件", "顯示標題"]))
    items = snapshot["items"]
    _check(isinstance(items, list) and 0 < len(items) <= 10000)
    _check(desk in model.DESKS and type(hours) is int and 1 <= hours <= 168)
    _check(type(adjacent) is int and 0 <= adjacent <= 1440)
    _check(isinstance(codes, (list, tuple)) and isinstance(terms, (list, tuple)))
    _check(len(codes) <= 500 and all(isinstance(c, str) and CODE.fullmatch(c) and c != "00000" for c in codes))
    _check(len(terms) <= 80)
    selectors = {_match(_plain(t, 40)) for t in terms}
    _check(codes or selectors)
    stop = model.parse_time(cutoff)
    _check(stop.second == stop.microsecond == 0)
    observed = model.parse_time(snapshot["time"])
    _check(observed <= datetime.now(timezone.utc))
    start = stop - timedelta(hours=hours)
    grouped, audit, leads = defaultdict(list), [], []
    for position, item in enumerate(items, 1):
        log = {"position": position}
        audit.append(log)
        try:
            row = _line(item)
        except (ValueError, TypeError, UnicodeError):
            log["status"] = "invalid_row"
            if isinstance(item, dict) and isinstance(item.get("url"), str) and FILE.fullmatch(item["url"]):
                grouped[item["url"]].append((log, None))
            continue
        grouped[row["url"]].append((log, row))
    times, window = [], []
    matched = defaultdict(list)
    for group in grouped.values():
        log, row = group[0]
        if any(data != row or data is None for _, data in group):
            for rec, data in group:
                if data is not None:
                    rec["status"] = "conflicting_document"
            continue
        for rec, _ in group[1:]:
            rec.update(status="duplicate", first=log["position"])
        stamp = model.parse_time(row["published"])
        issuer = row["issuers"]
        log.update(codes=list(issuer), published=row["published"])
        if stamp > observed:
            log["status"] = "future_at_observation"
            continue
        times.append(row["published"])
        if not start <= stamp < stop:
            log["status"] = "outside_window"
            continue
        full = _match(" ".join([*issuer.values(), row["title"]]))
        title = "、".join(issuer.values()) + " · " + row["title"]
        if len(title) > 300:
            log["status"] = "title_too_long"
            continue
        record = model.normalize(dict(
            desk=desk, topic="filing", source="hkex-zh", origin="primary", family="hk-" + min(issuer),
            title=title, text="", url=row["url"], basis="explicit", published=stamp.isoformat(),
            observed=observed.isoformat(), mode="backfill",
        ))
        direct = bool(set(codes).intersection(issuer) or any(t in full for t in selectors))
        if direct:
            for stock in issuer:
                matched[stock].append((stamp, log["position"]))
        window.append((log, stamp, direct, record))
    # Only an original selection may seed the neighbouring rows. Follow one
    # hop and never let an issuer's later filings leak into an earlier window.
    for index in matched.values():
        index.sort()
    for log, stamp, direct, record in window:
        nearest = []
        if not direct and adjacent:
            for stock in log["codes"]:
                index = matched.get(stock, [])
                at = bisect_left(index, (stamp,))
                for when, n in index[max(0, at-1):at+1]:
                    gap = int(abs(when - stamp).total_seconds() // 60)
                    if gap <= adjacent:
                        nearest.append((gap, n))
        if direct:
            log["reason"] = "watch"
        elif nearest:
            minutes, position = min(nearest)
            log.update(reason="adjacent", seed=position, minutes=minutes)
        else:
            log["status"] = "off_watch"
            continue
        log.update(status="lead", id=record["id"])
        leads.append(record)
    leads.sort(key=lambda r: (r["published"], r["id"]), reverse=True)
    meta = dict(version=1, source=LIST, desk=desk, observed=observed.isoformat(),
                cutoff=stop.isoformat(), start=start.isoformat(), observed_before_cutoff=observed < stop,
                precision="minute", adjacent_minutes=adjacent,
                selectors=dict(codes=sorted(set(codes)), terms=sorted(selectors)),
                rows=len(items), earliest=min(times, default=None), latest=max(times, default=None),
                selected_by=dict(Counter(x["reason"] for x in audit if x["status"] == "lead")),
                counts=dict(Counter(x["status"] for x in audit)), audit=audit,
                full_day_verified=False, document_read=False, auto_publish=False)
    return leads, meta


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("--desk", choices=model.DESKS, required=True)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--adjacent", type=int, default=60, help="same issuer within N minutes, 0 disables")
    parser.add_argument("--code", action="append", default=[])
    parser.add_argument("--term", action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args(argv)
    try:
        if a.out.exists() or not a.table.is_file():
            raise ValueError
        with a.table.open("rb") as fp:
            raw = fp.read(LIMIT + 1)
        _check(len(raw) <= LIMIT)
        data = files.decode(raw.decode("utf-8-sig"))
        leads, meta = inspect(data, desk=a.desk, cutoff=a.cutoff, codes=a.code, terms=a.term,
                              hours=a.hours, adjacent=a.adjacent)
        meta["table_sha256"] = hashlib.sha256(raw).hexdigest()
        a.out.mkdir(mode=0o700, parents=True)
        files.write_text(a.out/"leads.ndjson", "".join(ledger.compact(r)+"\n" for r in leads))
        files.save(a.out/"audit.json", meta)
        print(ledger.compact(dict(counts=meta["counts"], selected_by=meta["selected_by"])))
    except (OSError, TypeError, ValueError, OverflowError, UnicodeError, RecursionError):
        parser.exit(2, "Check the local filing table, watch filter, whole-minute cutoff and unused output.\n")


if __name__ == "__main__":
    main()
