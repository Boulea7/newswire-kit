"""Review excerpts from saved public HTML without fetching or updating the ledger."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
from urllib.parse import urlsplit

from . import measure_review, wire_page
from .article import _safe, parse
from .corrections import correction_line
from .files import decode
from .ledger import compact
from .model import normalize, parse_time, public_url

_FIELDS = {"id", "html", "url", "title", "observed_at"}


def _read(root, name, suffixes):
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", name)
            or not name.lower().endswith(suffixes)):
        raise ValueError
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=root), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4_000_000:
            raise ValueError
        data = stream.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError
        return data


def _rows(root, name, limit):
    data = _read(root, name, ".ndjson")
    rows = []
    for number, line in enumerate(data.removeprefix(b"\xef\xbb\xbf").split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            row = decode(line.decode())
        except (ValueError, RecursionError):
            row = None
        rows.append((number, row))
        if len(rows) > limit:
            raise ValueError
    if not rows:
        raise ValueError
    return rows


def _index(root, name):
    index = {}
    for _, row in _rows(root, name, 1000):
        item = normalize(row)
        if item["id"] != row.get("id") or item["id"] in index:
            raise ValueError
        index[item["id"]] = item
    return index


def _chronology(out, stop, seen):
    reasons = out["reasons"]
    if seen >= stop:
        reasons.append("observed_at_or_after_cutoff")
    clocks = {}
    for kind in ("published", "modified"):
        value = out[kind]
        if not value:
            out["missing"].append(kind)
            if kind == "published":
                reasons.append("missing_published")
        elif len(value) == 10:
            reasons.append(kind + "_date_only")
        else:
            instant = clocks[kind] = parse_time(value)
            if instant >= stop:
                reasons.append(kind + "_at_or_after_cutoff")
            if instant > seen:
                reasons.append(kind + "_after_observation")
    if len(clocks) == 2 and clocks["modified"] < clocks["published"]:
        reasons.append("modified_before_published")
    reasons.extend(w for w in out["warnings"] if w.startswith(("modified_", "published_")))


def _review(root, row, index, cutoff, *, wire=False, follow=None):
    out = dict(source="local_html", cutoff=cutoff, usable_before_cutoff=False,
               reasons=[], excerpt=[])
    reasons = out["reasons"]
    if not isinstance(row, dict) or row.keys() - _FIELDS:
        reasons.append("invalid_job")
        return out
    if "id" in row or index is not None:
        key = row.get("id")
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{20}", key):
            reasons.append("invalid_id")
            return out
        out["id"] = key
    if index is not None:
        item = index.get(key)
        if not item:
            reasons.append("unknown_id")
            return out
        for field in ("url", "title"):
            if field in row and row[field] != item[field]:
                reasons.append(field + "_mismatch")
        row = dict(row, url=item["url"], title=item["title"])
    if wire:
        if index is None:
            reasons.append("missing_feed_receipt")
            return out
        if item["basis"] != "explicit" or item["mode"] != "captured":
            reasons.append("missing_captured_publication_time")
            return out
        observed = parse_time(item["observed"])
        if observed >= parse_time(cutoff) or observed < parse_time(item["published"]):
            reasons.append("feed_receipt_outside_window")
            return out
        out["feed_observed_at"] = item["observed"]
    try:
        url = public_url(row.get("url"))
        url.encode()
        out["url"] = url
    except ValueError:
        reasons.append("invalid_url")
    if not isinstance(row.get("title"), str) or not 1 <= len(row["title"].strip()) <= 300:
        reasons.append("invalid_title")
    try:
        seen = parse_time(row.get("observed_at"))
        out["observed_at"] = row["observed_at"]
    except ValueError:
        reasons.append("invalid_observed_at")
    if reasons:
        return out
    try:
        body = _read(root, row.get("html"), (".htm", ".html"))
    except (OSError, ValueError):
        reasons.append("invalid_html_file")
        return out
    out["sha256"] = hashlib.sha256(body).hexdigest()
    if follow and out["sha256"] != follow:
        reasons.append("different_html_snapshot")
        return out
    if wire:
        result = wire_page.parse(body, url=out["url"], title=row["title"],
                                 feed_published=item["published"], feed_text=item["text"],
                                 follow=bool(follow))
    else:
        result = parse(body, url=out["url"], title=row["title"])
    passages = result.pop("paragraphs")
    out.update(result)
    if result["status"] != "ok":
        reasons.append(result["status"])
        return out
    out["missing"] = []
    _chronology(out, parse_time(cutoff), seen)
    if not reasons:
        out["usable_before_cutoff"] = True
        out["excerpt"] = [{k: p[k] for k in ("start", "end", "text")} for p in passages]
    return out


def _figures(root, row, index, cutoff):
    """Re-read the exact article. Only the review pointers travel to the editor."""
    out = dict(cutoff=cutoff, checked=False, reasons=[])
    if not isinstance(row, dict) or row.keys() != {"id", "html", "observed_at", "note", "sha256"}:
        return dict(out, reasons=["invalid_job"])
    note, digest = row["note"], row["sha256"]
    if not isinstance(note, str) or not 1 <= len(note) <= 1500 or not note.strip() or not _safe(note):
        return dict(out, reasons=["invalid_note"])
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        return dict(out, reasons=["invalid_digest"])
    job = {k: row[k] for k in ("id", "html", "observed_at")}
    first = _review(root, job, index, cutoff, wire=True)
    if "id" in first:
        out["id"] = first["id"]
    if not first["usable_before_cutoff"]:
        return dict(out, reasons=first["reasons"])
    if first["sha256"] != digest:
        return dict(out, reasons=["different_html_snapshot"])
    excerpts = list(first["excerpt"])
    latest = first
    if first["additional_candidates"]:
        more = _review(root, job, index, cutoff, wire=True, follow=digest)
        if not more["usable_before_cutoff"]:
            return dict(out, reasons=more["reasons"])
        excerpts.extend(more["excerpt"])
        latest = more
    details = measure_review.compare(
        note, excerpts, comma_decimal=urlsplit(first["url"]).netloc in wire_page._EU
    )
    notices = [
        dict(start=p["start"], end=p["end"]) for p in excerpts if correction_line(p["text"])
    ]
    return dict(
        out,
        checked=True,
        sha256=digest,
        scope="wire_excerpts",
        meaning_verified=False,
        paragraphs_checked=len(excerpts),
        unread_candidates=latest["additional_candidates"],
        correction_candidates=first["correction_candidates"],
        unread_corrections=first["correction_candidates"] - len(notices),
        correction_locations=notices,
        **details,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", default=".", help="trusted directory containing all inputs")
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--evidence", help="focus evidence.ndjson filename")
    parser.add_argument("--wire", action="store_true",
                        help="require a supported publisher layout and captured --evidence receipt")
    parser.add_argument("--wire-follow", metavar="SHA256",
                        help="one more extract for a single --wire job, locked to the prior HTML digest")
    parser.add_argument("--check-figures", action="store_true",
                        help="compare one note per saved article with numerical peers in two reads")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--batch", help="NDJSON jobs filename")
    source.add_argument("--html", help="saved HTML filename")
    for field in sorted(_FIELDS - {"html"}):
        parser.add_argument("--" + field.replace("_", "-"))
    args = parser.parse_args(argv)
    job = {k: v for k, v in vars(args).items() if k in _FIELDS and v is not None}
    if args.wire and args.evidence is None:
        parser.error("--wire requires --evidence")
    if args.check_figures and (not args.wire or args.batch is None):
        parser.error("--check-figures requires --wire and --batch")
    if args.wire_follow is not None and (
            not args.wire or args.batch is not None or not re.fullmatch(r"[0-9a-f]{64}", args.wire_follow)):
        parser.error("--wire-follow requires --wire, a single page and its SHA-256")
    if args.batch is not None and job:
        parser.error("single-page fields cannot be combined with --batch")
    try:
        parse_time(args.cutoff)
    except ValueError:
        parser.error("cutoff requires a timestamp with known UTC offset")
    try:
        root = os.open(args.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        parser.error("invalid input directory")
    try:
        try:
            index = _index(root, args.evidence) if args.evidence is not None else None
        except (OSError, ValueError, TypeError, RecursionError):
            parser.error("invalid evidence file or duplicate id")
        try:
            jobs = _rows(root, args.batch, 100) if args.batch is not None else [(1, job)]
        except (OSError, ValueError):
            parser.error("invalid batch file or expected 1 to 100 jobs")
        failed = False
        for number, row in jobs:
            if args.check_figures:
                result = _figures(root, row, index, args.cutoff)
                print(compact(dict(line=number, **result)))
                failed |= not result["checked"]
                continue
            result = _review(root, row, index, args.cutoff, wire=args.wire, follow=args.wire_follow)
            print(compact(dict(line=number, **result)))
            failed |= not result["usable_before_cutoff"]
        return int(failed)
    finally:
        os.close(root)


if __name__ == "__main__":
    raise SystemExit(main())
