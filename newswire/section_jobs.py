"""Offline reading jobs for contiguous sections. Rebuild context only from the original source."""

import argparse
import hashlib
from pathlib import Path

from . import paragraph_jobs as pj
from .ledger import compact
from .paragraph_jobs import DEFAULT_BYTES, _digest, _read, _require


def _metadata(doc, row):
    times = row.get("times", {})
    _require(isinstance(times, dict), "invalid times")
    meta = doc["metadata"]
    for field in ("published", "modified", "observed_at", "available_at", "received",
                  "rss_clock", "precision", "cutoff"):
        for origin in (row, times):
            if field in origin:
                value = origin[field]
                _require(isinstance(value, str) and value.strip(), f"invalid {field}")
                _require(field not in meta or meta[field] == value, f"conflicting {field}")
                meta[field] = value
    body = _digest([p["text"] for p in doc["paragraphs"]])
    _require(row.get("body_sha256", body) == body, "body hash mismatch")
    meta["body_sha256"] = body


def _boundaries(passages, starts):
    count = len(passages)
    headings = []
    if "section" in passages[0]:
        headings = [p["n"] for i, p in enumerate(passages)
                    if i == 0 or p["section"] != passages[i - 1]["section"]]
    if starts is None:
        _require(headings and all(p["section"].strip() for p in passages),
                 "provide starts for documents without section headings")
        starts = headings
    _require(isinstance(starts, list) and starts and starts[0] == 1
             and all(type(n) is int and 1 <= n <= count for n in starts)
             and all(a < b for a, b in zip(starts, starts[1:]))
             and set(headings).issubset(starts),
             "starts must increase from 1, stay in bounds and cover each section boundary")
    return starts + [count + 1]


def _parts(source, starts):
    # Validate complete articles, including card IDs and field_origin hashes, before slicing.
    docs = list(pj._documents(source).values())
    if isinstance(source, dict) and "reports" in source:
        rows = source["reports"]
        if "cutoff" in source:
            _require(isinstance(source["cutoff"], str) and source["cutoff"].strip(), "invalid cutoff")
    else:
        rows = source if isinstance(source, list) else [source]
    if starts is None:
        starts = [None] * len(docs)
    _require(isinstance(starts, list) and len(starts) == len(docs), "expected starts per document")
    binding = _digest(["section_jobs.v1", source, starts])
    for index, (doc, row, points) in enumerate(zip(docs, rows, starts, strict=True), 1):
        _metadata(doc, row)
        passages = doc["paragraphs"]
        bounds = _boundaries(passages, points)
        for number, (first, stop) in enumerate(zip(bounds, bounds[1:]), 1):
            context = passages[first - 1:stop - 1]
            title = f"【文 {index} · 节 {number}】" + doc["title"]
            if context[0].get("section"):
                title += " · " + context[0]["section"]
            # Local heading changes belong to the title; leave paragraph text untouched.
            i = 0
            while i < len(context):
                heading = context[i].get("subheading")
                end = i + 1
                while end < len(context) and context[end].get("subheading") == heading:
                    end += 1
                if heading:
                    title += f" 【节内 {i + 1}–{end}】" + heading
                i = end
            child = {"title": title, "paragraphs": [p["text"] for p in context],
                     "binding": [binding, doc["id"], first, stop]}
            yield doc, context, child


def prepare(source, *, starts=None, max_bytes=DEFAULT_BYTES):
    """One independent paragraph_jobs batch per section, with local one-based numbers."""
    jobs = []
    for _, _, child in _parts(source, starts):
        job, = pj.prepare(child, max_bytes=max_bytes)
        jobs.append(job)
    return jobs


def verify(source, jobs, answers, *, starts=None, max_bytes=DEFAULT_BYTES):
    """Check each original job, then map only verified selections to document positions."""
    _require(isinstance(jobs, list) and isinstance(answers, list) and len(jobs) == len(answers),
             "expected matching jobs and answers")
    documents = []
    parts = _parts(source, starts)
    for (doc, context, child), job, answer in zip(parts, jobs, answers, strict=True):
        checked = pj.verify(child, [job], [answer], max_bytes=max_bytes)
        local, = checked["documents"]
        if not documents or documents[-1]["id"] != doc["id"]:
            documents.append({**doc, "count": len(doc["paragraphs"]), "paragraphs": [],
                              "missing_context": [], "sections": []})
        parent = documents[-1]
        selection = {role: [context[n - 1]["n"] for n in local["selection"][role]]
                     for role in ("core", "mechanism", "limit")}
        missing = [context[n - 1]["n"] for n in local["missing_context"]]
        selected = {n for group in selection.values() for n in group}
        full = [{**p, "sha256": hashlib.sha256(p["text"].encode()).hexdigest()} for p in context]
        parent["sections"].append({"id": local["id"], "batch": job["batch"],
                                   "first": context[0]["n"], "last": context[-1]["n"],
                                   "selection": selection, "unselected": missing, "context": full})
        parent["paragraphs"].extend(p for p in full if p["n"] in selected)
        parent["missing_context"].extend(missing)
    return {"review_only": True, "source_sha256": _digest(source), "documents": documents}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "verify"):
        help_text = "Build section jobs" if name == "prepare" else "Check replies"
        command = commands.add_parser(name, help=help_text)
        command.add_argument("source", type=Path)
        command.add_argument("--starts", type=Path, help="JSON array per source, e.g. [null,[1,5,9]]")
        command.add_argument("--max-bytes", type=int, default=DEFAULT_BYTES, help="UTF-8 bytes per job")
        if name == "verify":
            command.add_argument("jobs", type=Path)
            command.add_argument("answers", type=Path)
    args = parser.parse_args(argv)
    try:
        options = {"max_bytes": args.max_bytes}
        if args.starts:
            points = _read(args.starts)
            _require(isinstance(points, list), "expected starts array")
            options["starts"] = points
        source = _read(args.source)
        if args.command == "prepare":
            result = prepare(source, **options)
        else:
            result = verify(source, _read(args.jobs), _read(args.answers), **options)
        body = compact(result)
        _require(len(body.encode()) < 16_000_000, "output too large, group fewer documents")
        print(body)
    except UnicodeError:
        parser.error("invalid text encoding")
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
