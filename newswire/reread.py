"""Search the as-of evidence behind a short desk index. Local files only."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3

from . import context, desk_index, files, ledger, model, recovery, worker


def clean(text):
    return bool(text.strip()) and not worker._unsafe(text) and not desk_index._SENSITIVE.search(text)


def literal(text):
    return desk_index._literal(text).casefold()


def bind(db, folders, readings=None):
    """Check all indices once in one read transaction and reparse available originals."""
    window, runs, selected, rows = context._collect(db, folders)
    _, cutoff, view, _ = window
    main = files.read(folders[0]/"local.json")
    if main.get("batch") != runs[0] or main["config"].get("shortlist") is not None:
        raise ValueError("put the full index first")
    articles = []
    if readings is not None:
        if view not in ("live", "asof"):
            raise ValueError("originals need a witnessed window")
        raw = recovery._load(readings/"receipts.ndjson")
        watches = [files.decode(line) for line in raw.decode("utf-8-sig").split("\n") if line.strip()]
        _, _, articles = recovery.build(list(rows.values()), cutoff, readings=watches, root=readings)
    return Shelf(window, runs, selected, rows, main["audit"], articles)


class Shelf:
    """Every view uses the same version IDs. A title hit alone is never full text."""

    def __init__(self, window, runs, selected, rows, audit, articles):
        self.desk, self.cutoff, self.view, pool = window
        self.rows, self.audit = rows, audit
        if set(rows) != set(audit) or ledger.fingerprint(list(rows.values())) != pool:
            raise ValueError("different pool")
        self.alias = {k: f"{chr(64+i)}{n}" for k, (i, n, _) in selected.items()}
        self.supplement = {}
        for record in articles:
            key = record["id"]
            row = rows[key]
            start = model.parse_time(row["published"])
            observed = model.parse_time(record["observed_at"])
            available = model.parse_time(record["available_at"])
            if (key in self.supplement or recovery._eligible(row) != "missing"
                    or any(row[k] != record[k] for k in ("url","published","title","source","family"))
                    or not start <= observed <= available < model.parse_time(self.cutoff)):
                raise ValueError("unbound supplemental reading")
            parts = record["paragraphs"]
            nums = [p["n"] for p in parts]
            if (not parts or any(type(n) is not int or n <= 0 for n in nums)
                    or nums != sorted(set(nums)) or any(not p["text"] for p in parts)):
                raise ValueError("paragraph sequence")
            self.supplement[key] = record
        self.visible = {}
        self.extra = {}
        rejects = Counter()
        for key, row in rows.items():
            note = audit[key]
            status = note["status"]
            if status in ("withheld", "aired") or desk_index._hold(dict(row, text="")):
                rejects[status] += 1
                continue
            if status == "copy":
                if audit[note["leader"]]["status"] == "aired":
                    rejects["aired"] += 1
                    continue
                self.extra[key] = row
                continue
            self.visible[key] = row
        if not set(self.alias) <= set(self.visible):
            raise ValueError("index contains an unavailable title")
        self.base = set(self.alias)
        for i, key in enumerate(sorted(set(self.visible)-self.base),1):
            self.alias[key] = f"R{i}"
        for i, key in enumerate(sorted(self.extra),1):
            self.alias[key] = f"V{i}"
        self.lookup = {v:k for k,v in self.alias.items()}
        if len(self.lookup) != len(self.alias):
            raise ValueError("ambiguous alias")
        self.batch = ledger.fingerprint([1,window,runs,self.alias,self.supplement])[:16]
        self.counts = dict(pool=len(rows), indexed=len(self.base), unlisted=len(self.visible)-len(self.base),
                           versions=len(self.extra), excluded=dict(rejects), recovered=len(articles))

    def header(self):
        return dict(batch=self.batch, desk=self.desk, cutoff=self.cutoff, view=self.view, counts=self.counts)

    def check(self, batch):
        if batch != self.batch:
            raise ValueError("wrong reading batch")

    def _passages(self,key):
        """Number 0 always means the original feed field. Never renumber recovered passages."""
        row = self.rows[key]
        if self.audit[key].get("contact_hidden"):
            return []
        data = self.supplement.get(key)
        if data:
            return [(p["n"], p["text"]) for p in data["paragraphs"] if clean(p["text"])]
        body = row["text"]
        if body.strip() == row["title"].strip() or not clean(body):
            return []
        return [(0, body)]

    def _title(self,key):
        note = self.audit[key]
        row = self.rows[key]
        parent = self.audit[note.get("leader", key)]
        return [self.alias[key], parent["lane"], row["origin"], row["title"]]

    def index(self):
        result = self.header()
        result["rows"] = [self._title(key) for key in self.alias if key in self.base]
        return result

    def find(self, terms, *, any_term=False, unlisted=False, body_only=False, offset=0, limit=12):
        """Match the exact folded substring, including numbers and original punctuation."""
        if (not terms or len(terms)>12 or not 1<=limit<=40 or offset<0
                or any(not 1<=len(t.strip())<=80 for t in terms)):
            raise ValueError("check search terms, offset and limit")
        wanted = list(map(literal, terms))
        matches = []
        op = any if any_term else all
        for key in self.alias:
            row = self.rows[key]
            leader = self.audit[key].get("leader", key)
            if unlisted and leader in self.base:
                continue
            title = literal(row["title"])
            head = [token in title for token in wanted]
            if key != leader and op(head):
                continue
            if body_only and op(head):
                continue
            parts = self._passages(key)
            folded = {n:literal(s) for n,s in parts}
            found = {n:[t in s for t in wanted] for n,s in folded.items()}
            if not op(h or any(v[i] for v in found.values()) for i,h in enumerate(head)):
                continue
            markers = [n for n, v in found.items() if any(v)]
            rec = self.audit[leader]
            # The day follows the earliest member in the group, including copies.
            rank = (desk_index.BANDS.index(rec["lane"]), not op(head), -int(rec.get("score",0)),key)
            matches.append((rank,self._title(key)+[markers]))
        matches.sort()
        return dict(batch=self.batch, total=len(matches), offset=offset, rows=[x for _,x in matches[offset:offset+limit]])

    def open(self, batch, names, *, paragraphs=(), neighbours=0):
        self.check(batch)
        if (not 1 <= len(names) <= 12 or len(names) != len(set(names))
                or not 0 <= neighbours <= 3 or len(paragraphs)>24 or len(set(paragraphs))!=len(paragraphs)
                or any(type(n) is not int or n<0 for n in paragraphs)
                or (paragraphs and len(names) != 1)):
            raise ValueError("check item count and paragraph selection")
        records = []
        for ref in names:
            if ref not in self.lookup:
                raise ValueError("unknown reference")
            key = self.lookup[ref]
            row = self.rows[key]
            meta = self.audit[key]
            leader = meta.get("leader",key)
            main = self.audit[leader]
            visible = self._passages(key)
            parts = self.supplement.get(key)
            wanted = set(n for n,s in visible)
            if paragraphs:
                if not set(paragraphs) <= wanted:
                    raise ValueError("requested paragraph unavailable")
                wanted = {n for n in wanted if any(abs(n-i)<=neighbours for i in paragraphs)}
            record = {k:row[k] for k in ("id","url","title","published","observed","recorded","source",
                                          "family","origin","basis","channel")}
            record.update(ref=ref, lane=main["lane"], first_report=main["first_report"],
                          flags=main["flags"], leader=self.alias[leader],
                          related=[self.alias[k] for k in main["related"] if k in self.alias],
                          body_kind=parts["kind"] if parts else "feed" if visible else "title_only",
                          available=[n for n,s in visible], paragraphs=[[n,s] for n,s in visible if n in wanted])
            if parts:
                record["body_receipt"] = {k:parts[k] for k in ("observed_at","available_at",
                                         "extraction_sha256","omitted","commerce_omitted","embeds_omitted","review_only","normalized") if k in parts}
                record["body_receipt"]["filtered"] = len(parts["paragraphs"])-len(visible)
            elif row["text"].strip() and not visible and row["text"].strip()!=row["title"].strip():
                record["body_kind"] = "feed_hidden"
            records.append(record)
        return dict(batch=self.batch, view=self.view, cutoff=self.cutoff, records=records)


def group_lines(rows):
    """Preserve every heading, grouping repeated lane and origin labels only."""
    groups = {}
    seen = set()
    for ref, lane, origin, title in rows:
        if ref in seen:
            raise ValueError("ambiguous heading")
        seen.add(ref)
        groups.setdefault(lane, {}).setdefault(origin, []).append(
            ref+" "+" ".join(title.split()))
    return groups


def brief(shelf):
    """The reference numbers preserve the rank even though the groups change."""
    def rows():
        for key in shelf.alias:
            if key not in shelf.base:
                continue
            ref, lane, origin, title = shelf._title(key)
            if key in shelf.supplement:
                marker = "review" if shelf.supplement[key].get("review_only") else "article"
            elif shelf._passages(key):
                marker = "feed"
            else:
                marker = "title"
            yield ref, lane, origin+"/"+marker, title
    return dict(batch=shelf.batch, view=shelf.view, cutoff=shelf.cutoff,
                indexed=len(shelf.base), groups=group_lines(rows()))


def command(shelf, args):
    if args.action=="brief":
        return brief(shelf)
    if args.action=="index":
        return shelf.index()
    if args.action=="gaps":
        from .gaps import build
        return build(shelf,budget=args.budget,previous=args.previous)
    if args.action=="find":
        if args.batch is not None or args.offset:
            shelf.check(args.batch)
        return shelf.find(args.terms, any_term=args.any, unlisted=args.unlisted,
                          body_only=args.body_only, offset=args.offset, limit=args.limit)
    return shelf.open(args.batch, args.refs, paragraphs=args.paragraphs, neighbours=args.neighbours)


def options(parser):
    cmd = parser.add_subparsers(dest="action", required=True)
    cmd.add_parser("index", help="compact headings in the selected desk indices")
    cmd.add_parser("brief", help="same headings grouped by publication band, origin and body availability")
    gaps = cmd.add_parser("gaps", help="second check on recent, unlisted titles with product or service changes")
    gaps.add_argument("--previous", action="store_true", help="include the preceding 24 hours")
    gaps.add_argument("--budget", type=int, default=2400, help="byte limit for the JSON row array")
    search = cmd.add_parser("find", help="search titles and evidence across the seven-day window")
    search.add_argument("terms", nargs="+")
    search.add_argument("--any", action="store_true", help="match any term, default all in one record")
    search.add_argument("--body-only", action="store_true", help="the title alone cannot satisfy the query")
    search.add_argument("--unlisted", action="store_true", help="search beyond both desk indices")
    search.add_argument("--offset", type=int, default=0)
    search.add_argument("--limit", type=int, default=12)
    search.add_argument("--batch", help="required for later pages")
    read = cmd.add_parser("open", help="open one to twelve references from the same batch")
    read.add_argument("batch")
    read.add_argument("refs", nargs="+")
    read.add_argument("--paragraphs", nargs="+", type=int, default=[])
    read.add_argument("--neighbours", type=int, default=0)
    return parser


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--index", action="append", type=Path, required=True, help="main first, repeat for nominations")
    parser.add_argument("--readings", type=Path, help="recovery directory with receipts.ndjson and original HTML")
    args = options(parser).parse_args(argv)
    try:
        with closing(sqlite3.connect(args.db.resolve(strict=True).as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            result = command(bind(db, args.index, args.readings),args)
    except (ValueError, TypeError, AttributeError, KeyError, OSError, sqlite3.Error) as err:
        parser.error(str(err))
    print(ledger.compact(result))


if __name__ == "__main__":
    main()
