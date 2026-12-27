"""Bind a desk_index focus packet to independently saved, complete paragraph arrays."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from . import desk_index, files, ledger, model, paragraph_jobs

_REQUIRED = {"evidence_id", "source", "title", "url", "published", "observed_at",
             "available_at", "paragraphs", "body_sha256", "complete"}


def _read(path, *, lines=False):
    with path.open("rb") as fp:
        data = fp.read(16_000_001)
    if len(data) > 16_000_000:
        raise ValueError("file exceeds 16 MB")
    text = data.decode("utf-8-sig")
    if lines:
        return [files.decode(line) for line in text.split("\n") if line.strip()]
    return files.decode(text)


def _packet(db, index, folder):
    manifest = _read(folder / "manifest.json")
    cards = _read(folder / "cards.json")
    rows = _read(folder / "evidence.ndjson", lines=True)
    if (not isinstance(manifest, dict) or manifest.get("profile") != "desk_index"
            or manifest.get("version") != 2 or manifest.get("hours") != 168
            or not isinstance(manifest.get("batch"), str) or not manifest["batch"]
            or not isinstance(cards, list) or not 1 <= len(rows) <= 12
            or manifest.get("kept") != len(rows) or len(cards) != len(rows)
            or manifest.get("cards_digest") != ledger.fingerprint(cards)
            or manifest.get("evidence_digest") != ledger.fingerprint(rows)):
        raise ValueError("expected an intact, nonempty desk_index focus packet")
    local = _read(index / "local.json")
    if not isinstance(local, dict) or not isinstance(local.get("config"), dict):
        raise ValueError("missing desk index config")
    cfg = local["config"]
    required = {"desk", "cutoff", "view", "today", "previous", "tracking", "budget", "watch", "aired"}
    if set(cfg) - {"profile","shortlist"} != required:
        raise ValueError("unexpected index config")
    info, wire = desk_index.build(db, **cfg)
    if (info != local or wire != _read(index / "index.json")
            or info["batch"] != manifest["batch"] or info["pool_digest"] != manifest.get("pool_digest")
            or any(cfg[k] != manifest.get(k) for k in ("desk", "view", "cutoff"))):
        raise ValueError("ledger window changed, rebuild index and focus")
    selected = [row.get("id") for row in rows if isinstance(row, dict)]
    if any(key not in info["ids"] for key in selected):
        raise ValueError("evidence not displayed in this index")
    witnesses = ledger.records(db, selected, view=cfg["view"], cutoff=cfg["cutoff"])
    by_id = {row["id"]: row for row in witnesses}
    for card, row in zip(cards, rows):
        if (not isinstance(card, dict) or not isinstance(row, dict)
                or not isinstance(row.get("id"), str) or row != by_id.pop(row["id"], None)
                or any(card.get(k) != row[k] for k in
                       ("id", "source", "title", "published", "topic", "origin"))):
            raise ValueError("card or witness mismatch")
        model.normalize(row)  # Recompute version ID, which excludes the observation clock.
    return manifest, rows, info["audit"]


def _index(items):
    if not isinstance(items, list):
        raise ValueError("expected an array keyed by evidence_id")
    indexed = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("evidence_id"), str):
            raise ValueError("missing evidence_id")
        key = item["evidence_id"]
        if key in indexed:
            raise ValueError("duplicate evidence_id")
        indexed[key] = item
    return indexed


def original_id(original):
    """Version of the separately witnessed article, including its capture clocks."""
    return ledger.fingerprint([original.get(k) for k in (
        "source", "url", "title", "published", "modified", "observed_at", "available_at", "body_sha256"
    )])


def _article(row, original, manifest, match):
    key = row["id"]
    if original is None:
        raise ValueError(f"{key}: missing original")
    if (not _REQUIRED <= original.keys() or original.keys() - _REQUIRED - {"modified"}
            or original["complete"] is not True):
        raise ValueError(f"{key}: expected complete original and exact schema")
    if (any(original[k] != row[k] for k in ("source", "title", "url"))
            or model.parse_time(original["published"]) != model.parse_time(row["published"])):
        raise ValueError(f"{key}: wrong original metadata")
    paragraphs = original["paragraphs"]
    if (not isinstance(paragraphs, list) or not paragraphs
            or any(not isinstance(p, str) or not p.strip() or len(p.splitlines()) != 1
                   or model.CONTROL.search(p) for p in paragraphs)
            or ledger.fingerprint(paragraphs) != original["body_sha256"]):
        raise ValueError(f"{key}: missing paragraphs or body hash mismatch")
    published = model.parse_time(original["published"])
    modified = model.parse_time(original.get("modified", original["published"]))
    observed = model.parse_time(original["observed_at"])
    available = model.parse_time(original["available_at"])
    cutoff = model.parse_time(manifest["cutoff"])
    if not published <= modified <= observed <= available < cutoff:
        raise ValueError(f"{key}: original unavailable by cutoff or inconsistent clocks")
    seen = model.parse_time(row["observed"])
    if not modified <= seen < cutoff or row["mode"] != "captured":
        raise ValueError(f"{key}: late, reversed or backfilled evidence requires manual review")

    # Never manufacture boundaries from a flattened record, quote, prefix or title.
    if not row["text"] or row["text"] == row["title"]:
        raise ValueError(f"{key}: title alone cannot identify a complete body")
    version = original_id(original)
    body = " ".join(" ".join(paragraphs).split())
    if match is None:
        if body != row["text"]:
            raise ValueError(f"{key}: full original does not match this evidence version")
    else:
        checked = model.parse_time(match.get("checked_at"))
        earliest = max(available, seen)
        if manifest["view"] in ("live", "asof"):
            earliest = max(earliest, model.parse_time(row["recorded"]))
        expected = dict(evidence_id=key, original_id=version, url=row["url"], title=row["title"],
                        checked=True, checked_at=match.get("checked_at"))
        if (match != expected or match.get("checked") is not True
                or not earliest <= checked < cutoff or row["text"] not in body or body == row["text"]):
            raise ValueError(f"{key}: longer original requires a checked match and exact excerpt")
    return dict(original, src=row["source"], cutoff=manifest["cutoff"],
                witness=row, focus_batch=manifest["batch"], view=manifest["view"],
                pool_digest=manifest["pool_digest"], original_id=version, match=match)


def bind(db, index, folder, originals, *, matches=None):
    """Build paragraph_jobs input in focus order, binding local metadata into batch hashes."""
    manifest, rows, audit = _packet(db, index, folder)
    indexed = _index(originals)
    checks = _index([] if matches is None else matches)
    source = [_article(row, indexed.pop(row["id"], None), manifest, checks.pop(row["id"], None))
              for row in rows]
    if indexed or checks:
        raise ValueError("unexpected extra originals or matches")
    for item in source:
        note = audit[item["evidence_id"]]
        item.update(lane=note["lane"], flags=note["flags"], related=note["related"])
    return source


def verify(source, jobs, answers, *, lead=False, max_bytes=paragraph_jobs.DEFAULT_BYTES):
    """Return local evidence and exact numbered passages only after reply validation."""
    packet = paragraph_jobs.verify(source, jobs, answers, lead=lead, max_bytes=max_bytes)
    for document, article in zip(packet["documents"], source, strict=True):
        document.update(evidence_id=article["evidence_id"], witness=article["witness"],
                        original_id=article["original_id"], match=article["match"],
                        flags=article["flags"], related=article["related"],
                        binding="separate" if article["match"] else "exact")
    first = source[0]
    packet.update(focus_batch=first["focus_batch"], view=first["view"],
                  cutoff=first["cutoff"], pool_digest=first["pool_digest"])
    return packet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("prepare", "Build paragraph jobs"), ("verify", "Check and attach evidence")):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--db", type=Path, required=True, help="original SQLite ledger (read-only)")
        cmd.add_argument("--index", type=Path, required=True, help="original desk_index build directory")
        cmd.add_argument("focus", type=Path, help="desk_index focus directory")
        cmd.add_argument("originals", type=Path, help="JSON array of complete, versioned articles")
        cmd.add_argument("--matches", type=Path, help="checked associations for longer originals only")
        cmd.add_argument("--max-bytes", type=int, default=paragraph_jobs.DEFAULT_BYTES)
        if name == "verify":
            cmd.add_argument("jobs", type=Path)
            cmd.add_argument("answers", type=Path)
            cmd.add_argument("--lead", action="store_true", help="Include first two paragraphs")
    args = parser.parse_args(argv)
    try:
        uri = args.db.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            source = bind(db, args.index, args.focus, _read(args.originals),
                          matches=_read(args.matches) if args.matches else None)
        if args.command == "prepare":
            result = paragraph_jobs.prepare(source, max_bytes=args.max_bytes)
        else:
            result = verify(source, _read(args.jobs), _read(args.answers),
                            lead=args.lead, max_bytes=args.max_bytes)
        body = ledger.compact(result)
        if len(body.encode()) >= 16_000_000:
            raise ValueError("output too large, focus fewer articles")
        print(body)
    except (ValueError, OSError, sqlite3.Error, OverflowError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
