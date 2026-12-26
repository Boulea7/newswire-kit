"""Append-only evidence, intake receipts and explicit replay modes."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Iterable

from .model import DESKS, normalize, parse_time

VIEWS = ("live", "asof", "archive", "history")


def compact(data) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds")


def now() -> str:
    return stamp(datetime.now(timezone.utc))


@contextmanager
def connect(path: Path, *, create: bool = False):
    path = Path(path)
    if not create and not path.is_file():
        raise ValueError("ledger not found, collect or import an archive first")
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if create:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS evidence(
                    id TEXT PRIMARY KEY, desk TEXT NOT NULL, source TEXT NOT NULL,
                    pub TEXT, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS by_time ON evidence(desk,pub);
                CREATE TABLE IF NOT EXISTS receipts(
                    seq INTEGER PRIMARY KEY, source TEXT NOT NULL, observed TEXT NOT NULL,
                    channel TEXT NOT NULL, report TEXT NOT NULL, state TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS recent ON receipts(source,seq);
                CREATE TABLE IF NOT EXISTS observations(
                    receipt INTEGER NOT NULL REFERENCES receipts(seq),
                    id TEXT NOT NULL REFERENCES evidence(id), seen TEXT NOT NULL,
                    PRIMARY KEY(receipt,id,seen)
                );
                CREATE INDEX IF NOT EXISTS by_observation ON observations(id,seen);
                CREATE TABLE IF NOT EXISTS landed(
                    receipt INTEGER PRIMARY KEY REFERENCES receipts(seq),
                    recorded TEXT NOT NULL
                );
            """)
            # A pre-release ledger had only the observation timestamp. Keep its
            # tables and use upgrade time as a conservative visibility bound.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='sightings' AND type='table'").fetchone():
                with db:
                    db.execute("INSERT OR IGNORE INTO observations SELECT receipt,id,seen FROM sightings")
            # The evidence transaction has already committed. If a prior writer
            # stopped before stamping a receipt, never infer an earlier time.
            pending=[r[0] for r in db.execute(
                "SELECT seq FROM receipts LEFT JOIN landed ON receipt=seq WHERE recorded IS NULL")]
            if pending:
                with db:
                    t=now()
                    db.executemany("INSERT OR IGNORE INTO landed VALUES (?,?)", ((n,t) for n in pending))
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='landed' AND type='table'").fetchone():
            raise ValueError("legacy ledger: back it up and run collect or import to mark visibility from now")
        yield db
    finally:
        db.close()


def append(db, rows: Iterable[dict], *, channel: str, source: str = "import",
           report=None, state=None, observed: str | None = None) -> dict:
    """Store every observation. Stamp visibility independently, only after commit."""
    if channel not in ("archive", "fetch"):
        raise ValueError("unknown channel")
    receipt_time = parse_time(observed) if observed else datetime.now(timezone.utc)
    data = dict(report or {})
    by_id = {}
    times = set()
    counts = Counter()
    for input_row in rows:
        row = normalize(input_row)
        seen = parse_time(row.pop("observed"))
        if channel == "fetch" and (row["mode"] != "captured" or seen != receipt_time
                                   or row["source"] != source):
            raise ValueError("inconsistent fetch receipt")
        key = row["id"]
        times.add((key, stamp(seen)))
        if by_id.setdefault(key, row) != row:
            raise ValueError("inconsistent evidence ID")
        counts[row["basis"]] += 1
    data.update(rows=sum(counts.values()),unique=len(by_id),observations=len(times),clocks=dict(counts))
    with db:
        before = db.total_changes
        for key, row in by_id.items():
            published = stamp(parse_time(row["published"])) if row["basis"] == "explicit" else None
            body = compact(row)
            added = db.execute(
                "INSERT OR IGNORE INTO evidence(id,desk,source,pub,payload) VALUES(?,?,?,?,?)",
                (key, row["desk"], row["source"], published, body))
            if not added.rowcount:
                old = db.execute("SELECT payload FROM evidence WHERE id=?", (key,)).fetchone()[0]
                if old != body:
                    raise ValueError("inconsistent evidence ID")
        data["added"] = db.total_changes - before
        cur = db.execute(
            "INSERT INTO receipts(source,observed,channel,report,state) VALUES(?,?,?,?,?)",
            (source, stamp(receipt_time), channel, compact(data), compact(state or {})))
        seq=cur.lastrowid
        db.executemany("INSERT INTO observations(receipt,id,seen) VALUES(?,?,?)",
                       ((seq, key, t) for key, t in sorted(times)))
    with db:
        db.execute("INSERT OR IGNORE INTO landed(receipt,recorded) VALUES(?,?)",(seq,now()))
    saved=db.execute("SELECT recorded FROM landed WHERE receipt=?",(seq,)).fetchone()[0]
    return dict(data, source=source, receipt=seq, observed=stamp(receipt_time),recorded=saved, channel=channel)


def latest(db, source: str):
    row = db.execute("""SELECT observed,state,report FROM receipts WHERE
        channel='fetch' AND source=? ORDER BY seq DESC LIMIT 1""", (source,)).fetchone()
    if row is None:
        return None, {}, {}
    return row["observed"], json.loads(row["state"]), json.loads(row["report"])


def _visible(db, where, params, view, end):
    """Use the same witness for observed and recorded. Do not take two independent minima."""
    if view not in VIEWS:
        raise ValueError("invalid replay view")
    predicates=[where]
    args=list(params)
    if view=="live":
        predicates.append("r.channel='fetch'")
    if view!="history":
        predicates.extend(["e.pub IS NOT NULL","s.seen>=e.pub"])
        if end is not None:
            predicates.append("s.seen<?")
            args.append(stamp(end))
    if view in ("live", "asof"):
        predicates.append("s.seen<=l.recorded")
    if view in ("live","asof") and end is not None:
        predicates.append("l.recorded<?")
        args.append(stamp(end))
    if end is not None:
        predicates.append("e.pub<?")
        args.append(stamp(end))
    query="""
        WITH versions AS (
            SELECT e.payload,e.pub,e.id,s.seen,l.recorded,r.channel,
                   row_number() OVER (PARTITION BY e.id ORDER BY s.seen,l.recorded,r.seq) AS position
            FROM evidence e JOIN observations s ON s.id=e.id
            JOIN receipts r ON r.seq=s.receipt JOIN landed l ON l.receipt=r.seq
            WHERE """ + " AND ".join(predicates) + """
        )
        SELECT * FROM versions WHERE position=1 ORDER BY pub DESC,id
    """
    for row in db.execute(query,args):
        item=json.loads(row["payload"])
        if view!="history" and item["mode"]!="captured":
            continue
        yield dict(item,observed=row["seen"],recorded=row["recorded"],channel=row["channel"])


def records(db, ids: list[str], *, view="live", cutoff=None) -> list[dict]:
    out = []
    end = parse_time(cutoff) if cutoff is not None else None
    for key in dict.fromkeys(ids):
        item=next(_visible(db,"e.id=?",[key],view,end),None)
        if not item:
            raise ValueError("missing evidence in this view")
        out.append(item)
    return out


def window(db, desk: str, cutoff: str, *, hours: int = 48, view: str = "live"):
    if desk not in DESKS or view not in VIEWS or type(hours) is not int or not 1 <= hours <= 24*31:
        raise ValueError("invalid desk, view or window length")
    stop = parse_time(cutoff)
    start = stop - timedelta(hours=hours)
    return list(_visible(db,"e.desk=? AND e.pub>=?",[desk,stamp(start)],view,stop))


def health(db, sources: list[dict]) -> dict:
    result = []
    for src in sources:
        observed, state, report = latest(db, src["id"])
        item = dict(source=src["id"], desk=src["desk"], topic=src["topic"], observed=observed,
                    last_success=state.get("last_success"), last_data=state.get("last_data"),
                    status=report.get("status", "manual" if src["kind"] == "manual" else "not_run"),
                    **{k:report[k] for k in ("rows","clocks","added","coverage","http","retry_after")
                       if k in report})
        result.append(item)
    return dict(counts=dict(Counter(item["status"] for item in result)), sources=result)


def archive(path: Path, db) -> dict:
    from .files import decode

    def rows():
        with path.open(encoding="utf-8") as fp:
            for number, line in enumerate(fp, 1):
                if not line.strip():
                    continue
                try:
                    yield normalize(decode(line))
                except (ValueError, TypeError, RecursionError) as exc:
                    raise ValueError(f"invalid observation at line {number}") from exc
    return append(db, rows(), channel="archive", report={"status": "imported"})


def fingerprint(data) -> str:
    return hashlib.sha256(compact(data).encode()).hexdigest()
