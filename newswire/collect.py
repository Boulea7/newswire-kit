"""Sequential collection from an operator-reviewed registry. No background jobs."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
import json
import time

from .files import decode
from .fetch import FetchError, fetch
from .ledger import append, fingerprint, latest, now, stamp
from .model import normalize, parse_time, validate_source
from .parse import parse_items

# Re-fetch after parser changes. Do not lose access holds or stream checkpoints.
PARSER_REVISION = 5


def registry(files: list[Path]) -> list[dict]:
    sources = {}
    for file in files:
        for i, line in enumerate(Path(file).read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                try:
                    src = validate_source(decode(line))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"invalid source in {file.name}, line {i}") from exc
                if src["id"] in sources:
                    raise ValueError("duplicate source ID: " + src["id"])
                sources[src["id"]] = src
    if not sources:
        raise ValueError("empty registry")
    return list(sources.values())


def _wait_until(t, seconds):
    return stamp(parse_time(t) + timedelta(seconds=seconds))


def _update_replay(replay, rows, future, due, cursor, next_cursor, report):
    for row in rows:
        if row["id"] not in future:
            replay.pop(row["id"], None)
    if due:
        report["replayed"] = due
        if due in replay:
            entry = replay[due]
            entry["attempts"] += 1
            if next_cursor == cursor or entry["attempts"] >= 8:
                report["coverage"] = "replay_gap"
                del replay[due]
            else:
                entry["cursor"] = next_cursor
    for key, at in future.items():
        if len(replay) >= 128 and key not in replay:
            report["coverage"] = "replay_gap"
            break
        replay.setdefault(key, dict(at=at, cursor=cursor, attempts=0))


def _source_key(src):
    return fingerprint([src[k] for k in ("id", "url", "desk", "topic", "family", "kind", "origin")])


def _holds(db, sources, legacy=None):
    """Build a host guard from access receipts, including older checked-in registries."""
    known = {_source_key(s): urlsplit(s["url"]).hostname for s in sources}
    extended = False
    held = {}
    # Explicitly reviewed old source IDs may supplement the automatic mapping.
    legacy = legacy or {}
    # Preserve holds even if the same source ID was subsequently assigned to a different host.
    rows = db.execute("""SELECT source, state FROM receipts WHERE channel='fetch' AND
                         (state LIKE '%"blocked":%' OR state LIKE '%"resume":%')""")
    for sid, raw in rows:
        st = json.loads(raw)
        if not st.get("blocked") and not st.get("resume"):
            continue
        if not st.get("blocked") and stamp(parse_time(st["resume"])) <= now():
            continue
        host = st.get("host")
        if not host:
            # Older records only identify the exact registry row by digest, never by alias.
            if st.get("key") not in known and not extended:
                extended = True
                base = Path(__file__).resolve().parents[1] / "sources"
                for path in sorted(base.glob("*.ndjson")):
                    for item in registry([path]):
                        known[_source_key(item)] = urlsplit(item["url"]).hostname
            host = known.get(st.get("key")) or legacy.get(sid)
        if not host:
            raise ValueError(f"unresolved access hold for {sid}, review the original source registry")
        hold = held.setdefault(host, {})
        if st.get("blocked"):
            hold["http"] = st["blocked"]
        if st.get("resume"):
            resume = stamp(parse_time(st["resume"]))
            hold["resume"] = max(hold.get("resume", ""), resume)
    return held


def collect_one(db, source: dict, *, hosts: frozenset[str], timeout: float = 12.0) -> dict:
    src = validate_source(source)
    return _collect_one(db, src, hosts=hosts, timeout=timeout, held=_holds(db, [src]))


def _collect_one(db, source: dict, *, hosts: frozenset[str], timeout: float, held: dict) -> dict:
    src = validate_source(source)
    sid = src["id"]
    if src["kind"] == "manual":
        return {"source":sid, "status":"manual"}
    _, state, _ = latest(db, sid)
    key = _source_key(src)
    host = urlsplit(src["url"]).hostname
    if state.get("key") != key:
        state = dict(key=key)
    if state.get("blocked"):
        return dict(source=sid, status="attention", http=state["blocked"])
    if state.get("resume") and now() < state["resume"]:
        return dict(source=sid, status="deferred", resume=state["resume"])
    hold = held.get(host, {})
    if hold.get("http") or (hold.get("resume") and now() < hold["resume"]):
        return dict(source=sid, status="host_paused", **hold)
    state["host"] = host
    stream = src["kind"] == "sse"
    # Revisit early announcements independently of the forward SSE cursor.
    # A replay may return a different number of complete frames per read.
    replay = state.get("replay", {}) if stream else {}
    due = min(replay, key=lambda key: replay[key]["at"], default=None)
    if state.pop("forward_next", False) or (due and replay[due]["at"] > now()):
        due = None
    if due:
        state["forward_next"] = True  # A broken replay must not starve new events.
    cursor = replay[due]["cursor"] if due else state.get("cursor")
    refresh = not stream and (state.get("parser") != PARSER_REVISION
                              or bool(state.get("pending") and state["pending"] <= now()))
    etag = None if refresh else state.get("etag")
    modified = None if refresh else state.get("modified")
    try:
        body, meta = fetch(src["url"], etag=etag, modified=modified,
                           cursor=cursor, stream=stream, timeout=timeout,
                           trusted_hosts=hosts)
    except FetchError as exc:
        t = now()
        report = dict(status="unavailable", http=exc.status, reason=str(exc)[:100])
        if exc.status in (401, 403):
            state["blocked"] = exc.status
        if exc.status == 429 or exc.retry_after is not None:
            delay = max(60, exc.retry_after if exc.retry_after is not None else 3600)
            state["resume"] = _wait_until(t, delay)
            report["retry_after"] = delay
        return append(db, [], source=sid, report=report, state=state, observed=t, channel="fetch")
    t = now()
    report = dict(http=meta["status"], bytes=len(body))
    rows = []
    if meta["status"] == 304:
        valid = state.get("last_success") and (etag or modified)
        report["status"] = "unchanged" if valid else "bad_response"
        if valid:
            state["last_success"] = t
    else:
        report["response_sha256"] = fingerprint_bytes(body)
        try:
            rows = [normalize(row) for row in parse_items(src, body, observed=t, strict_stream=stream)]
        except (ValueError, TypeError, RecursionError, OverflowError):
            report["status"] = "invalid"
        else:
            report["status"] = "ok" if rows else "empty"
            state["parser"] = PARSER_REVISION
            future = {r["id"]: stamp(parse_time(r["published"])) for r in rows
                      if r["basis"] == "explicit" and parse_time(r["published"]) > parse_time(t)}
            report["future"] = len(future)
            leads = dict.fromkeys(r["id"] for r in rows if r["basis"] != "explicit")
            if leads:
                report["clock_leads"] = list(leads)[:6]
            if not stream:
                state["pending"] = min(future.values(), default=None)
            else:
                _update_replay(replay, rows, future, due, cursor, meta.get("cursor"), report)
                state["replay"] = replay
            previous = set(state.get("urls", []))
            urls = sorted({fingerprint(row["url"]) for row in rows})
            if rows:
                if not stream:
                    report["coverage"] = ("first" if not previous else
                                          "overlap" if previous.intersection(urls) else "no_overlap")
                    state["urls"] = urls[:2000]
                state["last_data"] = t
            elif previous:
                report["coverage"] = "empty_after_data"
            state["last_success"] = t
    if due and report["status"] in ("invalid", "bad_response"):
        report["coverage"] = "replay_gap"
        del replay[due]
    if report["status"] in ("ok", "empty", "unchanged"):
        for k in ("etag", "modified", "cursor"):
            if k != "cursor" or not due:
                state[k] = meta.get(k)
        state.pop("resume", None)
    return append(db, rows, channel="fetch", source=sid, state=state, report=report, observed=t)


def fingerprint_bytes(body):
    import hashlib
    return hashlib.sha256(body).hexdigest()


def collect(db, sources: list[dict], *, timeout: float = 12.0, interval: float = 2.0, legacy=None):
    """Caller has explicitly approved the registries. Never learn targets from stories."""
    if not 1.0 <= interval <= 3600:
        raise ValueError("interval must be at least one second")
    hosts = frozenset(urlsplit(s["url"]).hostname for s in sources if s["kind"] != "manual")
    held = _holds(db, sources, legacy)
    paused = set()
    last = {}
    for src in sources:
        host = urlsplit(src["url"]).hostname
        if host in paused:
            yield dict(source=src["id"], status="host_paused")
            continue
        if host in last:
            time.sleep(max(0, interval - (time.monotonic()-last[host])))
        result = _collect_one(db, src, hosts=hosts, timeout=timeout, held=held)
        if result["status"] != "manual":
            last[host] = time.monotonic()
        if result["status"] != "host_paused" and (result.get("http") in (401, 403, 429)
                or result.get("retry_after") or result["status"] == "deferred"):
            paused.add(host)
        yield result
