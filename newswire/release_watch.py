"""Offline comparison of bounded Hugging Face author queries. Discovery only."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs

from .files import decode
from .model import parse_time

_FIELDS = {"createdAt", "lastModified", "sha", "gated", "private", "disabled", "safetensors"}
_TOTALS = ("total", "totalFileSize", "totalShards")
_NAME = r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}"
_PREFIX = "https://huggingface.co/api/models?"


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _read(root, name, files=None):
    path = root / name
    _require(not path.is_symlink() and path.is_file(), "missing or unsafe file")
    with path.open("rb") as stream:
        data = stream.read(4_000_001)
    _require(len(data) <= 4_000_000, "oversized file")
    if files is not None:
        _require(files.get(name) == hashlib.sha256(data).hexdigest(), "SHA-256 mismatch")
    try:
        return decode(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("invalid UTF-8 JSON") from None


def _target(url):
    _require(isinstance(url, str) and url.startswith(_PREFIX) and len(url) <= 2048
             and not re.search(r"[\s#]", url),
             "unexpected endpoint")
    query = parse_qs(url[len(_PREFIX):], keep_blank_values=True, strict_parsing=True)
    author = query.pop("author", [])
    limit = query.pop("limit", [])
    expand = query.pop("expand", [])
    _require(len(author) == 1 and re.fullmatch(_NAME, author[0]), "invalid author")
    _require(len(limit) == 1 and re.fullmatch("[1-9][0-9]{0,2}", limit[0]), "invalid limit")
    _require(query == {"sort": ["lastModified"], "direction": ["-1"]}
             and _FIELDS <= set(expand) <= _FIELDS | {"pipeline_tag"}
             and len(expand) == len(set(expand)), "unexpected query")
    return author[0], int(limit[0])


def _row(item, author, end):
    _require(isinstance(item, dict), "invalid row")
    key = item.get("id")
    _require(isinstance(key, str) and re.fullmatch(re.escape(author) + "/" + _NAME, key)
             and item.get("author", author) == author, "author or id mismatch")
    created = parse_time(item.get("createdAt"))
    modified = parse_time(item.get("lastModified"))
    _require(created <= modified <= end, "inconsistent repository times")
    sha = item.get("sha")
    _require(sha is None or isinstance(sha, str) and re.fullmatch("[0-9a-f]{40}", sha),
             "invalid revision")
    gate = item.get("gated")
    _require(gate is None or isinstance(gate, bool) or gate in ("manual", "auto"),
             "invalid gate")
    for name in ("private", "disabled"):
        _require(item.get(name) is None or isinstance(item[name], bool), "invalid access flag")
    meta = item.get("safetensors")
    if meta is not None:
        _require(isinstance(meta, dict), "invalid safetensors")
        meta = {k: meta[k] for k in _TOTALS if k in meta}
        _require(all(type(v) is int and 0 <= v < 2**63 for v in meta.values()), "invalid totals")
    return dict(id=key, createdAt=created.isoformat(), lastModified=modified.isoformat(),
                sha=sha, gated=gate, private=item.get("private"), disabled=item.get("disabled"),
                safetensors=meta)


def _page(root, files, requests, url, number, started, available):
    author, limit = _target(url)
    _require(len(requests) == 1, "missing or duplicate request")
    request = requests[0]
    http = request.get("http")
    _require(type(http) is int and http == 200 and request.get("status") == "ok",
             f"failed HTTP {http}" if type(http) is int else "failed request")
    _require(str(request.get("mime")).split(";")[0] == "application/json", "unexpected MIME")
    start, end = parse_time(request.get("start")), parse_time(request.get("end"))
    _require(started <= start <= end <= available, "inconsistent request times")
    name = f"{number}.html"
    _require(files.get(name) == request.get("sha256"), "request SHA-256 mismatch")
    page = _read(root, name, files)
    _require(isinstance(page, list) and len(page) <= limit, "invalid page size")
    rows = [_row(item, author, end) for item in page]
    _require(len({r["id"].lower() for r in rows}) == len(rows), "duplicate id")
    times = [parse_time(r["lastModified"]) for r in rows]
    _require(times == sorted(times, reverse=True), "unexpected page order")
    for pos, row in enumerate(rows):
        row.update(file=name, row=pos, page_sha256=files[name], observed=end.isoformat(),
                   available=available.isoformat(), limit=limit)
    return rows, limit


@dataclass
class Batch:
    rows: dict = field(default_factory=dict)
    pages: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)
    starts: list = field(default_factory=list)
    ends: list = field(default_factory=list)


def _batch(roots, cutoff):
    result = Batch()
    targets = defaultdict(list)
    for n, path in enumerate(roots):
        root = Path(path)
        try:
            manifest = _read(root, "integrity.json")
            _require(isinstance(manifest, dict) and isinstance(manifest.get("files"), dict),
                     "missing integrity map")
            files = manifest["files"]
            available = parse_time(manifest.get("available"))
            _require(available < cutoff, "at or after cutoff")
            intent = _read(root, "intent.json", files)
            receipts = _read(root, "requests.json", files)
            _require(isinstance(intent, dict) and isinstance(intent.get("targets"), list)
                     and 0 < len(intent["targets"]) <= 500, "invalid intent")
            started = parse_time(intent.get("started_at"))
            _require(started <= available, "inconsistent batch times")
            _require(isinstance(receipts, list), "invalid receipts")
            requests = defaultdict(list)
            for req in receipts:
                _require(isinstance(req, dict) and isinstance(req.get("url"), str), "invalid receipt")
                requests[req["url"]].append(req)
            result.starts.append(started)
            result.ends.append(available)
            for i, url in enumerate(intent["targets"]):
                try:
                    author, _ = _target(url)
                except ValueError:
                    result.issues.append(dict(batch=n, page=i, reason="invalid target"))
                    continue
                targets[author.lower()].append((author, n, root, files, requests[url],
                                                url, i, started, available))
        except (OSError, ValueError) as exc:
            reason = "unreadable batch" if isinstance(exc, OSError) else str(exc)
            result.issues.append(dict(batch=n, reason=reason))
    for entries in targets.values():
        author, n, *args = entries[0]
        try:
            _require(len(entries) == 1, "duplicate author")
            rows, limit = _page(*args)
            result.pages[author] = [len(rows), limit]
            for row in rows:
                result.rows[row["id"]] = dict(row, batch=n)
        except (OSError, ValueError) as exc:
            reason = "unreadable page" if isinstance(exc, OSError) else str(exc)
            result.issues.append(dict(batch=n, author=author, reason=reason))
    return result


def _changes(old, new):
    flags = []
    for key in ("createdAt", "lastModified", "sha", "gated", "private", "disabled"):
        if old[key] != new[key]:
            flags.append(key + ("_unknown" if None in (old[key], new[key]) else "_changed"))
    before, after = old["safetensors"], new["safetensors"]
    if before is None and after is not None:
        flags.append("first_safetensors_observed")
    elif before is not None and after is None:
        flags.append("safetensors_missing_now")
    elif before is not None and after is not None:
        for k in _TOTALS:
            if before.get(k) != after.get(k):
                flags.append(k + ("_changed" if k in before and k in after else "_coverage"))
    return flags


def inspect(current, cutoff, *, previous=(), since=None, show=None, limit=20):
    stop = parse_time(cutoff)
    start = parse_time(since) if since is not None else None
    _require(start is None or start < stop, "since must precede cutoff")
    _require(type(limit) is int and 1 <= limit <= 500, "limit must be 1..500")
    now, prior = _batch(current, stop), _batch(previous, stop)
    if prior.ends and now.starts:
        _require(max(prior.ends) < min(now.starts), "overlapping or reversed batches")
    index, counts, detail = [], Counter(), None
    for key, row in now.rows.items():
        author = key.split("/")[0]
        old = prior.rows.get(key)
        if old:
            flags = _changes(old, row)
        elif author in prior.pages:
            flags = ["new_to_window"]
        else:
            flags = ["no_baseline"]
        changed = bool(old and flags)
        modified = parse_time(row["lastModified"])
        boundary = start or (parse_time(old["observed"]) if old else None)
        if boundary and parse_time(row["createdAt"]) < boundary:
            flags.append("older_repo")
        if row["safetensors"] is None:
            flags.append("no_safetensors_metadata")
        elif not row["safetensors"]:
            flags.append("unknown_totals")
        for name in ("gated", "private", "disabled"):
            if row[name]:
                flags.append(name)
            elif row[name] is None:
                flags.append(name + "_missing")
        if row["sha"] is None:
            flags.append("sha_missing")
        counts.update(flags)
        if show == key:
            detail = dict(flags=flags, previous=old, current=row)
        if old and not changed:
            counts["unchanged"] += 1
        elif changed or start is None or modified >= start:
            index.append((changed, modified, key, flags))
    unseen = prior.rows.keys() - now.rows.keys()
    if show in unseen:
        detail = dict(flags=["not_observed"], previous=prior.rows[show], current=None)
    result = dict(discovery_only=True, cutoff=cutoff, since=since, pages=now.pages,
                  previous_pages=prior.pages, issues=now.issues, previous_issues=prior.issues,
                  observed=len(now.rows), not_observed=len(unseen), counts=counts)
    if show is not None:
        _require(detail is not None, "id not in validated pages")
        return dict(result, detail=detail)
    index.sort(reverse=True)
    return dict(result, candidates=len(index),
                index=[[k, t.isoformat(), flags] for _, t, k, flags in index[:limit]])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", nargs="+", type=Path)
    parser.add_argument("--previous", nargs="+", type=Path, default=[])
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--since", help="lower bound for lastModified on unmatched rows")
    parser.add_argument("--show", metavar="AUTHOR/REPO")
    parser.add_argument("--limit", type=int, default=20)
    try:
        result = inspect(**vars(parser.parse_args(argv)))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
