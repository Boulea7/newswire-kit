"""One bounded second read of an edited news packet. No network and no model calls."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import timedelta
from hashlib import sha256
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from . import files, reread, revisit
from .ledger import compact
from .model import parse_time as clock, public_url

LIMIT = 12
MAX_NEW = 6
KINDS = {"article", "primary", "abstract"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_#.:/@+-]{0,120}")
DESCRIPTIVE = re.compile(
    r"\b(?:invalid_prompt|secretly|helped prompt|a prompt away|ignored)\b|"
    r"(?:但|无法|未能)点击(?:后)?(?:暂?无响应|失败)|(?:支持|并|可以)调用工具(?=[，。])",
    re.I | re.ASCII)


def digest(data):
    return sha256(data).hexdigest()


def encode(obj):
    return (compact(obj) + "\n").encode("utf-8")


def unique_write(path, data):
    """Publish a complete file once, with identical retries allowed."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        temp = Path(fp.name)
        try:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes() != data:
                    raise ValueError("a different result is already locked") from None
        finally:
            temp.unlink(missing_ok=True)


def nonblank(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("expected nonempty string")
    return text


def refs(packet):
    """IDs of all aired sources, all alternates, and inline extras. Picks alone are not airtime."""
    picks, script = packet["picks"], packet["script"]
    if (nonblank(picks["id"]) != script["id"]
            or clock(picks["cutoff"]) != clock(packet["cutoff"])):
        raise ValueError("different edition")
    ref_ids = {}
    for prefix, group in (("p", "picks"), ("a", "alternates")):
        for i, pick in enumerate(picks[group], 1):
            ids = {nonblank(ev["lead_id"]) for ev in pick["evidence"]}
            if not ids:
                raise ValueError("empty evidence")
            ref_ids[f"{prefix}{i}"] = ids
    used = set()
    for key, ids in ref_ids.items():
        if key.startswith("a"):
            used.update(ids)
    seen = set()
    if not script["parts"]:
        raise ValueError("empty script")
    for part in script["parts"]:
        r = part["ref"]
        if not re.fullmatch(r"[pasmt][1-9][0-9]*", r) or r in seen:
            raise ValueError("invalid part")
        nonblank(part["spoken"])
        seen.add(r)
        if r[0] in "pa":
            used.update(ref_ids[r])
        extra = {nonblank(ev["lead_id"]) for ev in part["extra"]}
        if r[0] in "smt" and not extra:
            raise ValueError("uncited additional part")
        used.update(extra)
    silent = set().union(*(ids for r, ids in ref_ids.items() if r.startswith("p") and r not in seen))
    return used, silent - used


def short(s):
    return " ".join(nonblank(s).split())


def public_source(row):
    try:
        public_url(row["url"])
    except ValueError:
        return False
    return reread.clean(DESCRIPTIVE.sub(" ", short(row["text"])))


def index(raw):
    group = files.decode(raw.decode("utf-8"))
    desk = group["desk"]
    if desk not in {"ai", "hardware"}:
        raise ValueError("bad desk")
    stop = clock(group["cutoff"])
    used, unspoken = refs(group)
    shortlist, reasons, rows, known = [], {}, {}, set()
    for row in group["stories"]:
        key = row["id"]
        if not IDENTIFIER.fullmatch(key) or key in known:
            raise ValueError("duplicate or invalid story ID")
        known.add(key)
        if key in used:
            reasons[key] = "cited"
        elif row["kind"] not in KINDS:
            reasons[key] = "indirect"
        elif not (stop - timedelta(days=1) <= clock(row["published"]) < stop):
            reasons[key] = "outside"
        elif clock(row["available"]) >= stop:
            reasons[key] = "late"
        elif not row["text"].strip() or short(row["text"]) == short(row["title"]):
            reasons[key] = "title_only"
        elif not public_source(row):
            reasons[key] = "review_source"
        elif not all(reread.clean(DESCRIPTIVE.sub(" ", value)) for value in
                     (row["title"], row["source"], row["lane"])):
            reasons[key] = "invalid_label"
        else:
            lane, origin, title = map(short, (row["lane"], row["source"], row["title"]))
            hint = revisit.classify(desk, title) or "-"
            note = "*" if key in unspoken else ""
            rows[key] = row
            shortlist.append((lane, key, origin, title, row["kind"], hint, note))
    lines = ["lane\tid\tsource\ttitle\tevidence\thint\tsilent"]
    lines.extend("\t".join(fields) for fields in sorted(shortlist))
    table = ("\n".join(lines) + "\n").encode("utf-8")
    absent = sorted((unspoken | used) - known)
    if absent != sorted(set(group.get("outside", []))):
        raise ValueError("unexpected citation outside this packet")
    manifest = dict(schema=1, pool=len(known), indexed=len(rows), exclusion_counts=dict(Counter(reasons.values())),
                    excluded=reasons, outside=absent, unspoken=sorted(unspoken),
                    source_sha256=digest(raw), index_bytes=len(table), index_sha256=digest(table),
                    max_reads=LIMIT, max_proposals=MAX_NEW)
    return table, encode(manifest), rows


def prepare(source, folder):
    table, manifest, _ = index(source.read_bytes())
    folder.mkdir(parents=True, mode=0o700)
    unique_write(folder / "short.tsv", table)
    unique_write(folder / "scope.json", manifest)
    info = files.decode(manifest)
    return dict(pin=digest(manifest), pool=info["pool"], indexed=info["indexed"], index_bytes=len(table))


def batch(obj, allowed):
    if not isinstance(obj, list) or len(obj) > LIMIT:
        raise ValueError("one batch of at most twelve")
    ids = []
    for item in obj:
        if set(item) != {"id", "why"} or len(nonblank(item["why"])) > 350:
            raise ValueError("expected ID and short rationale")
        key = item["id"]
        if key not in allowed or key in ids:
            raise ValueError("duplicate or ineligible choice")
        ids.append(key)
    return ids


def proposals(rows, ids):
    if not isinstance(rows, list) or len(rows) != len(ids):
        raise ValueError("account for every read")
    new = set()
    remaining = set(ids)
    for row in rows:
        k = row["id"]
        if k not in remaining:
            raise ValueError("unknown or repeated decision")
        remaining.remove(k)
        nonblank(row["reason"])
        if row["keep"] is True:
            issue = short(row["event"]).casefold()
            if issue in new:
                raise ValueError("same event proposed twice")
            new.add(issue)
            for field in ("claim", "limit", "benefit"):
                nonblank(row[field])
        elif row["keep"] is not False:
            raise ValueError("expected a boolean")
    if len(new) > MAX_NEW:
        raise ValueError("at most six proposals")
    return len(new)


def review(source, folder, pin, *, choices=None, decisions=None):
    """The original manifest pin, plus one durable selection per work folder."""
    raw = source.read_bytes()
    table, manifest, rows = index(raw)
    if (digest(manifest) != pin or (folder / "scope.json").read_bytes() != manifest
            or (folder / "short.tsv").read_bytes() != table):
        raise ValueError("index or original changed")
    locked = folder / "selection.json"
    # Opening an already locked round cannot add a thirteenth item on a second invocation.
    queue = files.read(choices if choices is not None else locked)
    ids = batch(queue, rows)
    chosen = encode(queue)
    if choices is not None:
        unique_write(locked, chosen)
    elif locked.read_bytes() != chosen:
        raise ValueError("selection changed")
    payload = b"".join(encode(rows[k]) for k in ids)
    cost = dict(pin=pin, selection_sha256=digest(chosen), selection_bytes=len(chosen),
                index_bytes=len(table), body_bytes=len(payload), body_sha256=digest(payload),
                index_plus_body_bytes=len(table)+len(payload), reads=len(ids),
                bytes_per_read={k: len(encode(rows[k])) for k in ids})
    bundle = folder / "read.ndjson"
    proof = folder / "opened.json"
    if choices is not None:
        unique_write(proof, encode(cost))
        unique_write(bundle, payload)
    if (bundle.read_bytes() != payload or proof.read_bytes() != encode(cost)
            or locked.read_bytes() != chosen):
        raise ValueError("locked evidence changed")
    if decisions is not None:
        report = files.read(decisions)
        count = proposals(report, ids)
        final = encode(report)
        unique_write(folder / "outcome.json", final)
        cost.update(proposals=count, decisions_bytes=len(final), decisions_sha256=digest(final))
        unique_write(folder / "receipt.json", encode(cost))
    return {k: v for k, v in cost.items() if k != "bytes_per_read"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    steps = p.add_subparsers(dest="action", required=True)
    for name in ("index", "open", "finish"):
        q = steps.add_parser(name)
        q.add_argument("source", type=Path)
        q.add_argument("folder", type=Path)
        if name != "index":
            q.add_argument("--pin", required=True)
            q.add_argument("--choices" if name == "open" else "--decisions", type=Path, required=True)
    a = p.parse_args()
    try:
        if a.action == "index":
            result = prepare(a.source, a.folder)
        else:
            result = review(a.source, a.folder, a.pin, choices=getattr(a, "choices", None),
                            decisions=getattr(a, "decisions", None))
        print(compact(result))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError) as error:
        p.exit(2, "invalid packet, work folder or decision (" + type(error).__name__ + ")\n")


if __name__ == "__main__":
    main()
