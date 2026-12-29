"""Capture public hardware source pages once or select details from a local snapshot."""
import argparse
import http.client
import json
import re
import ssl
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import article, fetch, maker_stores, quote_http, supply_dates
from .supply_dates import fold
from .brand_store import Rejected, check, content, digest, instant, one, read

HOST = supply_dates.HOST
BOARDS = tuple(HOST + f"/market/{k}.html" for k in ("gpu", "ssd", "cpu", "ram"))
STORES = tuple(maker_stores.SOURCES)
DETAIL = re.compile(re.escape(HOST) + r"/p/[a-z0-9-]{1,128}\.html")
POLICY = {f"https://{urlsplit(url).hostname}/robots.txt" for url in BOARDS + STORES}
LIMIT = 12


def now():
    return datetime.now(timezone.utc)


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write(folder, name, data):
    raw = data if isinstance(data, bytes) else (pack(data) + "\n").encode()
    path = folder / name
    with path.open("xb") as out:
        out.write(raw)
    return digest(raw)


def request(url):
    check(url in POLICY or url in STORES or url in BOARDS or DETAIL.fullmatch(url), "unlisted URL")
    host, port, path = fetch._target(url)
    budget = fetch._Budget(18)
    connection = fetch._Connection(host, port, timeout=budget.remaining(), context=ssl.create_default_context())
    connection.budget = budget
    connection.proxy = fetch._proxy(host, frozenset({host}))
    if connection.proxy:
        connection.set_tunnel(host, port, headers={"Host": host + ":443"})
    try:
        connection.request("GET", path, headers={
            "User-Agent": quote_http.BOT, "Accept-Encoding": "gzip", "Connection": "close",
        })
        with connection.getresponse() as response:
            if response.status != 200:
                raise fetch.FetchError("stopped", response.status, fetch._retry(response.getheader("Retry-After")))
            mime = response.getheader("Content-Type", "").partition(";")[0].lower().strip()
            server = response.getheader("Date", "")
            raw, _ = fetch._body(response, 1_000_000, False, None, budget)
            return raw, mime, server
    finally:
        connection.close()


def receive(url):
    # Never store request headers, redirect destinations or response content on failure.
    row = dict(url=url, start=now().isoformat(), status="failed")
    try:
        raw, mime, server = request(url)
        row.update(http=200, mime=mime, server_date=server)
        check(raw and mime == ("text/plain" if url in POLICY else "text/html"), "content type or size")
        if url not in POLICY:
            text = raw.decode("gb18030" if url == maker_stores.MAXSUN else "utf-8")
            title = one(re.findall(r"(?is)<title\b[^>]*>(.*?)</title\s*>", text), "title")
            check(not article._GATE.search(title) and "<meta http-equiv=\"refresh\"" not in text.lower(),
                  "challenge or redirect")
        row.update(status="ok", sha256=digest(raw))
        return row, raw
    except fetch.FetchError as exc:
        row.update(status="stopped", http=exc.status, retry_after=exc.retry_after)
    except Rejected as exc:
        row["reason"] = str(exc)
    except (ValueError, OSError, http.client.HTTPException, TimeoutError):
        row["reason"] = "network or encoding"
    finally:
        row["end"] = now().isoformat()
    return row, None


def capture(folder, targets, source=None):
    # One writer per fresh directory. No redirect following, retries or ecommerce requests.
    check(0 < len(targets) <= LIMIT and len(set(targets)) == len(targets), "invalid target count")
    check(tuple(targets) in (BOARDS, STORES) or
          (source and all(DETAIL.fullmatch(url) for url in targets)), "unlisted targets")
    folder.mkdir(mode=0o700, parents=True)
    intent = dict(targets=targets, started_at=now().isoformat(), parent=source)
    files = {"intent.json": write(folder, "intent.json", intent)}
    requests, policies, last, stops = [], {}, {}, {}
    for i, url in enumerate(targets):
        host = urlsplit(url).hostname
        if host not in policies and host not in stops:
            row, raw = receive(f"https://{host}/robots.txt")
            requests.append(row)
            last[host] = time.monotonic()
            if raw:
                files[host + ".robots.txt"] = write(folder, host + ".robots.txt", raw)
                try:
                    policies[host] = quote_http.rules(raw)
                except (ValueError, OverflowError):
                    stops[host] = "invalid robots"
            else:
                stops[host] = "robots unavailable"
        if host not in stops:
            policy, delay = policies[host]
            if not policy.can_fetch(quote_http.BOT, url):
                stops[host] = "robots disallow"
        if host in stops:
            stamp = now().isoformat()
            requests.append(dict(url=url, status=stops[host], start=stamp, end=stamp, http=None))
            continue
        time.sleep(max(0, last[host] + max(delay, 3.5) - time.monotonic()))
        row, raw = receive(url)
        requests.append(row)
        last[host] = time.monotonic()
        if raw:
            files[f"{i}.html"] = write(folder, f"{i}.html", raw)
        else:
            stops[host] = "paused"
    files["requests.json"] = write(folder, "requests.json", requests)
    meta = dict(files=files, available=now().isoformat())
    pin = write(folder, "integrity.json", meta)
    failures = [dict(url=r["url"], http=r.get("http"), status=r["status"], reason=r.get("reason"))
                for r in requests if r["status"] != "ok"]
    return dict(publishable=False, sha256=pin, available=meta["available"], targets=len(targets),
                pages=sum(k.endswith(".html") for k in files), failures=failures)


def menu(folder, cutoff=None):
    audit, items, bad = {}, {}, {}
    limit = now() if not cutoff else min(now(), instant(cutoff))
    for key, *args in supply_dates.batch(folder, "b", limit, audit):
        try:
            body, path, observed = supply_dates.page(*args)
            entries = list(supply_dates.board(body, path, observed))
            check(entries, "empty board")
        except supply_dates.ERRORS as exc:
            bad[key] = str(exc) if isinstance(exc, Rejected) else "invalid board"
            continue
        for href, (market, stamp, i, tr, same) in entries:
            ref = f"{key}:{i}"
            try:
                check([c.tag for c in tr] == ["td"] * 3, "invalid board row")
                link = one(tr.iter("a"), "model")
                name = content(link)
                check(name == content(tr[0]) and fold(name) and len(name) <= 120, "bad model")
                check(href and DETAIL.fullmatch(HOST + href), "bad model link")
                check(not article._UNSAFE.search(name), "unusable model name")
            except Rejected as exc:
                bad[ref] = str(exc)
            else:
                items[ref] = (name, market, str(stamp), HOST + href)
    counts = Counter(v[3] for v in items.values())
    for ref, row in list(items.items()):
        if counts[row[3]] != 1:
            bad[ref] = "ambiguous model link"
            del items[ref]
    return audit["b"]["manifest"], items, bad


def search(folder, terms, cutoff=None):
    pin, items, bad = menu(folder, cutoff)
    words = [fold(t) for t in terms]
    check(1 <= len(words) <= 32 and all(1 <= len(k) <= 72 for k in words), "invalid keywords")
    hits = [[ref, name, category, stamp] for ref, (name, category, stamp, _) in items.items()
            if any(k in fold(name) for k in words)]
    return dict(publishable=False, board_pin=pin, rows=len(items), hits=len(hits),
                columns=["ref", "name", "category", "board_day"], first=hits[:36],
                failures=len(bad), examples=list(bad.items())[:4])


def selection(folder, pin, refs):
    actual, items, _ = menu(folder)
    check(pin == actual, "board replaced since selection")
    check(0 < len(refs) <= LIMIT and len(set(refs)) == len(refs)
          and all(ref in items for ref in refs), "unknown, duplicate or too many rows")
    return [items[ref][3] for ref in refs], dict(manifest=actual, refs=refs)


def run(args):
    if args.action == "menu":
        return search(args.boards, args.find, args.cutoff)
    if args.action == "details":
        targets, parent = selection(args.boards, args.pin, args.refs)
    else:
        targets, parent = (BOARDS if args.action == "boards" else STORES), None
    if not args.live:
        return dict(publishable=False, preview=list(targets), parent=parent)
    check(args.out, "--out must be a fresh directory")
    return capture(args.out, targets, parent)


def main(argv=None):
    root = argparse.ArgumentParser(description=__doc__)
    subs = root.add_subparsers(dest="action", required=True)
    for name in ("stores", "boards", "menu", "details"):
        parser = subs.add_parser(name)
        if name != "menu":
            parser.add_argument("--out", type=Path, help="new private folder")
            parser.add_argument("--live", action="store_true", help="fetch once, otherwise preview only")
        if name in {"details", "menu"}:
            parser.add_argument("boards", type=Path)
        if name == "menu":
            parser.add_argument("--find", nargs="+", required=True, help="literal keywords, OR")
            parser.add_argument("--cutoff", help="ISO time with UTC offset for replay")
        if name == "details":
            parser.add_argument("--pin", required=True, help="board_pin printed by menu")
            parser.add_argument("--refs", nargs="+", required=True, help="1 to 12 row IDs")
    args = root.parse_args(argv)
    try:
        result = run(args)
    except supply_dates.ERRORS as exc:
        reason = str(exc) if isinstance(exc, Rejected) else "invalid or existing archive"
        result = dict(publishable=False, failures=[reason])
    print(pack(result))
    return int(bool(result.get("failures")))


if __name__ == "__main__":
    raise SystemExit(main())
