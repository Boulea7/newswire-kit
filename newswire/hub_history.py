"""Trace a bounded public author list to exact Hub revisions, including changes before first poll."""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from . import author_capture as hub, release_watch as watch
from .ledger import compact
from .model import parse_time, CONTROL


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def verify(directory, pin):
    directory = Path(directory)
    path = directory / "integrity.json"
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 4_000_000,
            "missing or oversized receipt")
    require(sha256(path.read_bytes()).hexdigest() == pin, "receipt pin mismatch")
    proof = watch._read(directory, "integrity.json")
    require(isinstance(proof, dict) and isinstance(proof.get("files"), dict)
            and not proof.get("failure"), "incomplete batch")
    return proof


def target(row):
    key, sha = row["id"], row["sha"]
    require(re.fullmatch(watch._NAME + "/" + watch._NAME, key)
            and ".." not in key and not key.endswith(".") and "./" not in key
            and isinstance(sha, str) and re.fullmatch("[a-f0-9]{40}", sha),
            "invalid model or revision")
    require(all(row.get(x) is False for x in ("private", "disabled", "gated")),
            "only explicitly unrestricted metadata")
    return f"{hub.ENDPOINT}/{key}/commits/{sha}"


def validate(rows, selected, observed):
    require(isinstance(rows, list) and 1 <= len(rows) <= 100, "expected a first page of commits")
    previous, found = observed, set()
    for i, row in enumerate(rows):
        require(isinstance(row, dict) and isinstance(row.get("id"), str) and
                re.fullmatch("[a-f0-9]{40}", row["id"]) and row["id"] not in found, "bad revision")
        require(isinstance(row.get("title"), str) and row["title"].strip() and len(row["title"]) <= 4096
                and not CONTROL.search(row["title"]), "invalid subject")
        found.add(row["id"])
        date = parse_time(row.get("date"))
        require(date <= previous, "unordered or future commit")
        previous = date
        if not i:
            require(row["id"] == selected["sha"], "wrong revision head")
            require(date == parse_time(selected["lastModified"]), "head and list clocks differ")


def plan(directory, *, pin, since, cutoff, limit=20):
    start, stop = parse_time(since), parse_time(cutoff)
    require(start < stop and type(limit) is int and 1 <= limit <= 40, "invalid window or limit")
    proof = verify(directory, pin)
    batch = watch._batch([directory], stop)
    require(not batch.issues and batch.pages and batch.ends == [parse_time(proof["available"])],
            "author snapshot failed validation or arrived too late")
    # Empty author pages have no row timestamps, but their observation still matters.
    requests = watch._read(Path(directory), "requests.json", proof["files"])
    urls = set(watch._read(Path(directory), "intent.json", proof["files"])["targets"])
    clocks = {watch._target(req["url"])[0]: parse_time(req["end"]) for req in requests
              if req["url"] in urls}
    require(clocks.keys() == batch.pages.keys(), "missing author clock")
    stale = sorted(name for name, end in clocks.items() if end < start)
    require(not stale, "author page predates the window: " + ", ".join(stale))
    eligible, ignored = [], Counter()
    for item in batch.rows.values():
        if parse_time(item["lastModified"]) < start:
            ignored["unchanged_before_window"] += 1
        elif any(item[k] is not False for k in ("private", "disabled", "gated")):
            ignored["restricted_or_unknown"] += 1
        elif not item["sha"]:
            ignored["missing_revision"] += 1
        else:
            target(item)
            eligible.append(item)
    eligible.sort(key=lambda item: item["id"])
    eligible.sort(key=lambda item: item["lastModified"], reverse=True)
    if len(eligible) > limit:
        ignored["over_budget"] += len(eligible)-limit
    chosen = eligible[:limit]
    full, gaps = [], []
    for owner,(count,cap) in batch.pages.items():
        if count == cap:
            full.append(owner)
            oldest = min(parse_time(r["lastModified"]) for r in batch.rows.values()
                         if r["id"].startswith(owner+"/"))
            if oldest >= start:
                gaps.append(owner)
    info = dict(policy=hub.RULES, author_pin=pin, author_available=proof["available"],
                observed_first=min(clocks.values()).isoformat(), observed_last=max(clocks.values()).isoformat(),
                since=since, cutoff=cutoff, examined=len(batch.rows), ignored=dict(ignored),
                authors=len(batch.pages), full_pages=sorted(full), possibly_clipped=sorted(gaps),
                matched=len(eligible), planned=len(chosen))
    return info, chosen


def receipts(root, proof, prior, stop, expected, *, kind, mime):
    root = Path(root)
    pins = proof["files"]
    recorded = parse_time(proof.get("available"))
    intent = watch._read(root, "intent.json", pins)
    requests = watch._read(root, "requests.json", pins)
    require(isinstance(intent, dict) and intent.get("kind") == kind
            and isinstance(requests,list), "unexpected batch")
    targets = intent.get("targets")
    require(isinstance(targets, list) and all(isinstance(t,str) for t in targets)
            and sorted(targets) == sorted(expected), "received a different target set")
    started = parse_time(intent.get("started_at"))
    require(parse_time(prior) <= started <= recorded < parse_time(stop),
            "unordered or late commit snapshot")
    records = {}
    for req in requests:
        require(isinstance(req,dict) and isinstance(req.get("url"),str) and req["url"] not in records
                and (req["url"] in expected or req["url"] == hub.RULES), "unexpected request")
        require(req.get("status")=="ok" and req.get("http")==200, "non-successful request")
        require(started <= parse_time(req.get("start")) <= parse_time(req.get("end")) <= recorded,
                "invalid receipt times")
        records[req["url"]] = req
    require(set(records) == set(targets) | {hub.RULES}, "incomplete request set")
    policy = root/"huggingface.co.robots.txt"
    require(policy.is_file() and not policy.is_symlink() and policy.stat().st_size <= 4_000_000
            and sha256(policy.read_bytes()).hexdigest() == pins.get(policy.name) == records[hub.RULES].get("sha256"),
            "policy receipt mismatch")
    for i, url in enumerate(targets):
        request, name = records[url], f"{i}.html"
        require(request.get("mime") == mime and name in pins and pins[name] == request.get("sha256"),
                "invalid response or digest")
        yield expected[url], name, request


def read_commits(root, proof, info, selected):
    expected = {target(r): r for r in selected}
    for row, name, request in receipts(root, proof, info["author_available"], info["cutoff"], expected,
                                       kind="public_hub_commits_metadata_only", mime="application/json"):
        commits = watch._read(Path(root), name, proof["files"])
        validate(commits, row, parse_time(request["end"]))
        yield row, commits, request


def hint(title):
    """Loose navigation cue. Only changed files can establish what was actually edited."""
    if re.search(r"(?i)template|serialization|inference|parallel|renderer|compatib|fix.*load",title):
        return "runtime"
    if re.search(r"(?i)weight|checkpoint|tensor|\.gguf|\.bin|shard|quantiz", title):
        return "artifact"
    if re.search(r"(?i)README|model card|docs?:|link |badge|pipeline tag|quickstart| tag\b|benchmark", title):
        return "documentation"
    return "other"


def review(root, commit_pin, info, selected, *, show=None, cards=8):
    require(type(cards) is int and 0 <= cards <= 40, "expected 0-40 cards")
    proof = verify(root, commit_pin)
    start = parse_time(info["since"])
    index, boundaries, counts, seen, detail = [], [], Counter(), set(), None
    for model, versions, request in read_commits(root, proof, info, selected):
        key = model["id"]
        if parse_time(versions[-1]["date"]) >= start:
            boundaries.append(key)
        for pos, item in enumerate(versions):
            when = parse_time(item["date"])
            if when < start:
                break
            ref = key+"@"+item["id"]
            label = hint(item["title"])
            counts[label] += 1
            row = dict(id=ref, date=when.isoformat(), hint=label, title=item["title"][:108],
                       clipped=len(item["title"])>108)
            if show == ref:
                detail = dict(row, title=item["title"], clipped=False, position=pos,
                              repo_created=model["createdAt"], head=model["sha"],
                              link=f"{hub.ROOT}/{key}/commit/{item['id']}",
                              observed=request["end"], receipt_sha256=request["sha256"])
            index.append((row, (key.split("/")[0], item["title"].casefold().strip())))
    require(show is None or detail is not None, "unknown or out-of-window commit")
    # Keep the newest representative first regardless of receipt or repository order.
    index.sort(key=lambda pair: pair[0]["id"])
    index.sort(key=lambda pair: parse_time(pair[0]["date"]), reverse=True)
    ranked = []
    for row, group in index:
        ranked.append((group in seen, row))
        seen.add(group)
    ranked.sort(key=lambda pair: (pair[0], ("runtime","artifact","other","documentation").index(pair[1]["hint"])))
    shortlist = [r for _, r in ranked[:cards]]
    return dict(**info, commit_pin=commit_pin, commit_available=proof["available"],
                title_count=len(index), subjects=dict(counts), first_page_only=True,
                did_not_cross_start=sorted(boundaries), repeated_subjects=len(index)-len(seen),
                commit_metadata_only=True, confirmed_releases=None, weights_downloaded=False,
                index=shortlist, index_bytes=len(compact(shortlist).encode()), detail=detail)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("authors", type=Path)
    for key in ("pin", "since", "cutoff"):
        parser.add_argument("--"+key, required=True)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--cards", type=int, default=8)
    parser.add_argument("--show")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", type=Path, help="enable one public metadata capture, new directory only")
    modes.add_argument("--saved", type=Path, help="check a saved public commit snapshot")
    parser.add_argument("--commit-pin")
    args = parser.parse_args(argv)
    try:
        info, selected = plan(args.authors, pin=args.pin, since=args.since, cutoff=args.cutoff, limit=args.limit)
        require(0 <= args.cards <= 40 and bool(args.saved)==bool(args.commit_pin), "check --cards or --commit-pin")
        require(not args.show or args.saved, "--show requires --saved")
        result = dict(info, mode="plan", targets=[target(r) for r in selected])
        if args.live and selected:
            require(hub.now() >= parse_time(info["author_available"]), "author snapshot is in the future")
            receipt = hub._capture(args.live,selected,args.cutoff,revisions=True)
            if receipt["failure"]:
                print(compact(dict(info,mode="incomplete",receipt=receipt)))
                raise SystemExit(2)
            args.saved, args.commit_pin = args.live, receipt["manifest_sha256"]
        if args.saved:
            result = dict(review(args.saved, args.commit_pin, info, selected, show=args.show,
                                 cards=args.cards), mode="observed")
        print(compact(result))
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
