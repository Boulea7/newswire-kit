"""Queue missing originals and verify local readings without rewriting the title ledger."""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
import sqlite3

from . import desk_index, files, ithome, ledger, model

LIMIT = 4_000_000
_STATUSES = ("403", "401", "429", "robots", "challenge", "not_found", "timeout", "unavailable")
_NO = frozenset(("403", "401", "429", "challenge", "robots"))
_COMMON = {"id", "url", "observed_at", "available_at", "status"}


def _load(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected regular local article")
    with path.open("rb") as src:
        raw = src.read(LIMIT + 1)
    if not 1 <= len(raw) <= LIMIT:
        raise ValueError("article size")
    return raw


def _eligible(row):
    if row["mode"] != "captured" or row["basis"] != "explicit" or desk_index._hold(row):
        return "held"
    if row["text"].strip() not in ("", row["title"]):
        return "has_text"
    if row["origin"] != "report" or not ithome.URL.fullmatch(row["url"]):
        return "unsupported"
    return "missing"


def _check(row, obs, cutoff, root):
    if (set(obs) != (_COMMON | {"sha256"} if obs["status"] == "ok" else _COMMON)
            or obs["url"] != row["url"] or obs["id"] != row["id"]):
        raise ValueError("observation identity or fields")
    start = model.parse_time(row["published"])
    seen = model.parse_time(obs["observed_at"])
    available = model.parse_time(obs["available_at"])
    stop = model.parse_time(cutoff)
    if not start <= seen <= available:
        raise ValueError("observation clocks")
    if obs["status"] not in ("ok", *_STATUSES):
        raise ValueError("unsupported observation status")
    if available >= stop:
        return "late", None
    if obs["status"] != "ok":
        return obs["status"], None
    if not re.fullmatch(r"[a-f0-9]{64}", obs["sha256"]):
        raise ValueError("invalid digest")
    raw = _load(root / (row["id"] + ".html"))
    if sha256(raw).hexdigest() != obs["sha256"]:
        raise ValueError("changed response")
    try:
        extract = ithome.parse(raw, row)
    except (ValueError, UnicodeError, RecursionError):
        return "review", None
    return "article", dict(id=row["id"], source=row["source"], family=row["family"],
                           title=row["title"], url=row["url"], published=row["published"],
                           observed_at=obs["observed_at"], available_at=obs["available_at"], **extract)


def build(rows, cutoff, *, readings=(), root=None, selected=(), blocked=(), limit=12):
    """Partition each candidate once. Missing rows are local research tasks, never auto-fetched."""
    when = model.parse_time(cutoff)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("expected 1–1000 tasks")
    pool = {}
    for row in rows:
        model.normalize(row)
        if (row["id"] in pool or row["basis"] != "explicit" or
                not model.parse_time(row["published"]) <= model.parse_time(row["observed"])
                <= model.parse_time(row["recorded"]) < when):
            raise ValueError("unexpected pool or clocks")
        pool[row["id"]] = row
    rank = {key: i for i, key in enumerate(selected)}
    if len(rank) != len(selected) or rank.keys() - pool.keys():
        raise ValueError("unknown or repeated selection")
    taken, held = {}, set(blocked)
    if any(type(link) is not str or not ithome.URL.fullmatch(link) for link in held):
        raise ValueError("invalid blocked URL")
    for r in readings:
        if (not isinstance(r, dict) or not _COMMON <= r.keys() or type(r["id"]) is not str
                or r["id"] not in pool or r["id"] in taken):
            raise ValueError("unknown or repeated observation")
        item = pool[r["id"]]
        if _eligible(item) != "missing":
            raise ValueError("unexpected original")
        if r["status"] == "ok" and (root is None or root.is_symlink() or not root.is_dir()):
            raise ValueError("need local readings folder")
        result = _check(item, r, cutoff, root)
        taken[item["id"]] = result
        if result[0] in _NO:
            held.add(item["url"])
    counts = Counter()
    articles, pending, audit = [], [], {}
    visited = set(held) | {pool[k]["url"] for k in taken}
    for key in sorted(pool, key=lambda k: rank.get(k, len(rank))):
        row = pool[key]
        status = _eligible(row)
        if key in taken:
            status, article = taken[key]
            if article:
                articles.append(article)
        elif status == "missing":
            link = row["url"]
            if link in held:
                status = "paused"
            elif link in visited:
                status = "same_url"
            elif len(pending) >= limit:
                status = "deferred"
            else:
                status = "pending"
                pending.append({k: row[k] for k in ("id", "url", "source", "title", "published")})
                visited.add(link)
        audit[key] = status
        counts[status] += 1
    proof = dict(cutoff=cutoff, pool=ledger.fingerprint(list(pool.values())), counts=dict(counts),
                 audit=audit, paused=sorted(held), extracts=ledger.fingerprint(articles),
                 tasks=ledger.fingerprint(pending), version=1)
    return proof, pending, articles


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--desk", choices=model.DESKS, required=True)
    p.add_argument("--cutoff", required=True)
    p.add_argument("--view", choices=("live", "asof"), default="live")
    p.add_argument("--readings", type=Path, help="private directory with receipts.ndjson and ID.html files")
    p.add_argument("--paused", type=Path, help="local JSON array of article URLs previously refused")
    p.add_argument("--select", nargs="+", default=[])
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    receipts = []
    if args.readings:
        raw = _load(args.readings / "receipts.ndjson")
        receipts = [files.decode(line) for line in raw.decode("utf-8-sig").split("\n") if line.strip()]
    blocked = files.read(args.paused) if args.paused else []
    if not isinstance(blocked, list):
        raise ValueError("need paused list")
    uri = args.db.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        rows = ledger.window(db, args.desk, args.cutoff, view=args.view, hours=168)
    meta, tasks, articles = build(rows, args.cutoff, selected=args.select, limit=args.limit,
                                  blocked=blocked, readings=receipts, root=args.readings)
    args.out.mkdir(parents=True, exist_ok=False, mode=0o700)
    files.save_lines(args.out / "pending.ndjson", tasks)
    files.save_lines(args.out / "extracts.ndjson", articles)
    files.save(args.out / "audit.json", meta)
    print(ledger.compact(meta["counts"]))


if __name__ == "__main__":
    main()
