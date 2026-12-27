"""Page through every reserve title and bind low-cost nominations to a desk index."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import re
import sqlite3

from . import desk_index, files, ledger, model

ORIGINS = {"primary": "P", "report": "R", "retail": "$", "aggregator": "A", "community": "C"}
AGES = {"today": "D", "previous": "Y", "tracking": "W"}
DEFERRED = ("byte_limit", "lane_limit")


def size(value):
    return len(ledger.compact(value).encode()) + 1


def _screened(receipt, desk, view, stop):
    """Check a local resumption receipt. It is never a credential or a model input."""
    if receipt is None:
        return set()
    if not isinstance(receipt, dict) or set(receipt) != {"body", "digest"}:
        raise ValueError("invalid screening receipt")
    body = receipt["body"]
    if (not isinstance(body, dict) or set(body) != {"desk", "view", "cutoff", "batch", "declined"}
            or ledger.fingerprint(body) != receipt["digest"]
            or body["desk"] != desk or body["view"] != view
            or not isinstance(body["batch"], str) or not re.fullmatch("[0-9a-f]{16}", body["batch"])
            or model.parse_time(body["cutoff"]) >= stop):
        raise ValueError("changed screening receipt or incompatible window")
    ids = body["declined"]
    if (not isinstance(ids, list)
            or not all(isinstance(k, str) and re.fullmatch("[0-9a-f]{20}", k) for k in ids)
            or ids != sorted(set(ids))):
        raise ValueError("invalid list of screened evidence")
    return set(ids)


def compile_pages(db, *, desk, cutoff, view="live", budget=6400, page_bytes=7200, since=None, resume=None,
                  watch=(), aired=(), today=20, previous=8, tracking=16):
    if type(page_bytes) is not int or not 1600 <= page_bytes <= 24000:
        raise ValueError("page_bytes outside 1600–24000")
    stop = model.parse_time(cutoff)
    after = model.parse_time(since) if since is not None else None
    if after is not None and (view not in ("live", "asof") or after >= stop or resume is not None):
        raise ValueError("incremental pass needs a previous, witnessed cutoff")
    screened = _screened(resume, desk, view, stop)
    info, wire = desk_index.build(db, desk=desk, cutoff=cutoff, view=view, profile="beats",
                                  today=today, previous=previous, tracking=tracking,
                                  budget=budget, watch=watch, aired=aired)
    cfg = {**info["config"], "since": since, "page_bytes": page_bytes}
    if resume is not None:
        cfg["resume"] = resume
    cfg.pop("profile")
    audit = info["audit"]
    rows = ledger.window(db, desk, cutoff, hours=168, view=view)
    if ledger.fingerprint(rows) != info["pool_digest"]:
        raise ValueError("source pool changed")
    # Check actual membership in the old snapshot, not today's selected receipt.
    # A later-arriving receipt can be the one with the oldest observation.
    before = set() if after is None else {
        r["id"] for r in ledger.window(db, desk, since, hours=168, view=view)
    }
    grouped = {}
    previous_ids = []
    for row in rows:
        key = row["id"]
        rec = audit[key]
        if rec["status"] not in DEFERRED:
            continue
        # Only exact declined versions are eligible for resumption. A copy may
        # have acquired a new source or different text after the last pass.
        if key in screened or key in before or not before.isdisjoint(rec["related"]):
            previous_ids.append(key)
            continue
        grouped.setdefault(rec["beat"], []).append((key, row))
    jobs, roster = {}, {}
    base = ledger.fingerprint([1, info["batch"], cfg])

    def emit(topic, keys, entries):
        if not keys:
            return
        batch = ledger.fingerprint([base, topic, keys, entries])[:20]
        if batch in roster:
            raise ValueError("duplicate page")
        job = dict(batch=batch, beat=topic, view=view, rows=entries)
        if size(job) > page_bytes:
            raise ValueError("one title cannot fit")
        jobs[batch] = job
        roster[batch] = dict(name=f"page-{len(roster)+1:04}.json", beat=topic, ids=keys, size=size(job))

    for topic in sorted(grouped):
        keys, entries = [], []
        overhead = size(dict(batch="0"*20, beat=topic, view=view, rows=[]))
        used = overhead
        for key, row in grouped[topic]:
            rec = audit[key]
            code = AGES[rec["lane"]] + ORIGINS[rec["origin"]]
            changed = "version" in rec["flags"]
            line = [len(entries)+1, code + ("V" if changed else ""), row["title"]]
            if changed and not rec.get("contact_hidden") and not desk_index.worker._unsafe(row["text"]):
                hint = desk_index._candidate([row], False, daily=True)[1]["excerpt"]
                if hint and not desk_index.worker._unsafe(hint):
                    # Do not silently truncate the title if a hint would crowd it out.
                    if overhead + size([1, *line[1:], hint]) - 1 <= page_bytes:
                        line.append(hint)
            cost = size(line) - 1 + bool(entries)
            if used + cost > page_bytes:
                emit(topic, keys, entries)
                entries, keys = [], []
                line[0] = 1
                cost, used = size(line) - 1, overhead
            entries.append(line)
            keys.append(key)
            used += cost
        emit(topic, keys, entries)
    reserved = [k for page in roster.values() for k in page["ids"]]
    expected = {k for k,r in audit.items() if r["status"] in DEFERRED}
    if len(reserved) + len(previous_ids) != len(expected) or set(reserved + previous_ids) != expected:
        raise ValueError("missing or duplicate title")
    report = dict(version=1, config=cfg, desk_batch=info["batch"], pages=roster, previous=previous_ids,
                  counts=dict(ledger=len(audit), desk=len(info["ids"]), reserve=len(reserved),
                              previous=len(previous_ids), pages=len(roster), desk_bytes=info["index_bytes"],
                              page_bytes=sum(r["size"] for r in roster.values()),
                              by_beat=dict(Counter(audit[k]["beat"] for k in reserved)),
                              status=info["status"]))
    return report, jobs, info, wire


def _empty(out):
    if out.exists() and any(out.iterdir()):
        raise ValueError("choose a new directory")


def prepare(db, out, **kwargs):
    _empty(out)
    report, jobs, info, wire = compile_pages(db, **kwargs)
    files.save(out/"desk"/"local.json", info)
    files.save(out/"desk"/"index.json", wire)
    for batch, rec in report["pages"].items():
        files.save(out/"pages"/rec["name"], jobs[batch])
    files.save(out/"sweep.json", report)
    return report["counts"]


def nominate(db, folder, answers, out, *, budget=6400):
    """Return a new, separately focusable index. Arbitrary free text is never accepted."""
    _empty(out)
    original = files.read(folder/"sweep.json")
    report, jobs, info, wire = compile_pages(db, **original["config"])
    if (ledger.compact(report) != ledger.compact(original)
            or ledger.compact(info) != ledger.compact(files.read(folder/"desk"/"local.json"))
            or ledger.compact(wire) != ledger.compact(files.read(folder/"desk"/"index.json"))):
        raise ValueError("changed snapshot")
    pages = report["pages"]
    for batch, rec in pages.items():
        if ledger.compact(files.read(folder/"pages"/rec["name"])) != ledger.compact(jobs[batch]):
            raise ValueError("changed page")
    picks, seen, examined = [], set(), 0
    for reply in answers:
        if not isinstance(reply, dict) or set(reply) != {"batch", "pick"}:
            raise ValueError("expected only batch and pick")
        batch, ids = reply["batch"], reply["pick"]
        if not isinstance(batch, str) or batch not in pages or batch in seen:
            raise ValueError("unknown or repeated batch")
        group = pages[batch]["ids"]
        if (not isinstance(ids, list) or len(ids) > 12
                or not all(type(i) is int and 1 <= i <= len(group) for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("bad row numbers")
        picks.extend(group[i-1] for i in ids)
        seen.add(batch)
        examined += len(group)
    if len(picks) > 120 or type(budget) is not int or not 128 <= budget <= 100000:
        raise ValueError("narrow the nominations or adjust the index budget")
    # Never make the next ranking dependent on worker completion order.
    cfg = dict(info["config"], today=120, previous=120, tracking=120, budget=budget)
    summary = dict(source=info["batch"], returned=len(seen), rows_with_reply=examined,
                   deferred=[k for k in pages if k not in seen], nominated=len(picks),
                   previous=report["counts"]["previous"], displayed=0, missed=[], auto_publish=False)
    if picks:
        extra, index = desk_index.build(db, shortlist=sorted(picks), **cfg)
        summary.update(displayed=len(extra["ids"]), missed=sorted(set(picks) - set(extra["ids"])))
        files.save(out/"desk"/"local.json", extra)
        files.save(out/"desk"/"index.json", index)
    files.save(out/"review.json", summary)
    # Preserve unanswered pages, nominations and any material that moved out
    # of the main index. A clock-only pass cannot certify earlier reviews.
    carry = _screened(report["config"].get("resume"), cfg["desk"], cfg["view"],
                      model.parse_time(cfg["cutoff"]))
    declined = (carry & set(info["audit"])) | {k for b in seen for k in pages[b]["ids"]}
    body = dict(desk=cfg["desk"], view=cfg["view"], cutoff=cfg["cutoff"], batch=info["batch"],
                declined=sorted(declined - set(picks) - set(info["ids"])))
    files.save(out/"resume.json", dict(body=body, digest=ledger.fingerprint(body)))
    return summary


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, prog="python -m newswire.sweep")
    commands = p.add_subparsers(dest="cmd", required=True)
    for name in ("build", "nominate"):
        sub = commands.add_parser(name)
        sub.add_argument("--db", type=Path, required=True)
        sub.add_argument("--out", type=Path, required=True)
        sub.add_argument("--budget", type=int, default=6400)
        if name == "build":
            sub.add_argument("--desk", choices=model.DESKS, required=True)
            sub.add_argument("--cutoff", required=True)
            sub.add_argument("--view", choices=ledger.VIEWS, default="live")
            sub.add_argument("--page-bytes", type=int, default=7200)
            prior = sub.add_mutually_exclusive_group()
            prior.add_argument("--since", help="live/asof ingestion delta only, not a record of prior review")
            prior.add_argument("--resume", type=Path, help="prior nominate/resume.json, skips only screened negatives")
            for key, n in (("today",20), ("previous",8), ("tracking",16)):
                sub.add_argument("--"+key, type=int, default=n)
            sub.add_argument("--watch", action="append", default=[])
            sub.add_argument("--aired", action="append", default=[])
        else:
            sub.add_argument("--sweep", type=Path, required=True)
            sub.add_argument("--answers", type=Path, required=True, help="one JSON object per line")
    a = p.parse_args(argv)
    try:
        with ledger.connect(a.db) as db:
            db.execute("BEGIN")
            if a.cmd == "build":
                opts = {k:v for k,v in vars(a).items() if k not in {"cmd","db","out"}}
                if a.since is not None and a.view not in ("live", "asof"):
                    p.exit(2, "Archive/history backfill needs a full scan or --resume from a prior nomination.\n")
                if a.resume is not None:
                    opts["resume"] = files.read(a.resume)
                result = prepare(db, a.out, **opts)
            else:
                result = nominate(db, a.sweep, files.lines(a.answers), a.out, budget=a.budget)
        print(ledger.compact(result))
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        p.exit(2, "Invalid input or changed window. Check page bounds, cutoff, replies and directories.\n")


if __name__ == "__main__":
    main()
