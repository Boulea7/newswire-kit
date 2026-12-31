"""Read changed files and lines at a verified Hub revision. Never execute text from a diff."""
from __future__ import annotations

import argparse
from collections import Counter
from email.utils import format_datetime
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import re

from . import author_capture as hub, files, hub_history as history
from .hub_history import require
from .ledger import compact
from .model import CONTROL, parse_time


def target(row):
    history.target(row["repo"])
    require(isinstance(row["sha"], str) and re.fullmatch("[a-f0-9]{40}", row["sha"]), "bad revision")
    return f'{hub.ROOT}/{row["repo"]["id"]}/commit/{row["sha"]}'


def choose(roots, pin, since, cutoff, limit, commits, commit_pin, refs):
    require(1 <= len(refs) <= 12 and len(refs) == len(set(refs)), "expected 1-12 distinct references")
    info, selected = history.plan(roots, pin=pin, since=since, cutoff=cutoff, limit=limit)
    proof = history.verify(commits, commit_pin)
    eligible = {}
    for row, versions, _ in history.read_commits(commits, proof, info, selected):
        for item in versions:
            ref = row["id"]+"@"+item["id"]
            if ref in refs and parse_time(item["date"]) >= parse_time(since):
                eligible[ref] = dict(repo=row, sha=item["id"], date=item["date"], id=ref)
    require(set(eligible) == set(refs), "reference not found in the pinned window")
    return proof["available"], [eligible[ref] for ref in refs]


def category(path, edits):
    name = path.lower()
    if name.endswith((".md", ".rst", ".mdx")):
        return "documentation"
    if name.endswith((".jinja", ".jinja2")):
        return "template"
    if name.endswith((".py", ".cpp", ".cu", ".rs", ".sh")):
        return "code"
    if name.endswith((".gguf", ".safetensors", ".bin", ".pt")):
        if (edits and all(re.fullmatch(r"(?:oid sha256:[a-f0-9]{64}|size [0-9]+|"
                                       r"version https://git-lfs.github.com/spec/v1)", text)
                          for _, _, text in edits) and any(text.startswith("oid ") for _, _, text in edits)):
            return "lfs_pointer"
        return "artifact_path"
    if name.endswith((".json", ".jsonl", ".yaml", ".yml", ".toml")):
        return "structured_text"
    return "other"


class Viewer(HTMLParser):
    """A strict view of changed text. Ignore syntax-highlighting spans and line-number gutters."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls, self.times, self.stats = [], [], []
        self.edits = {}
        self.pending = self.body = self.header = None
        self.body_edits = {}
        self.assigned = set()
        self.detail = False
        self.shadow = False
        self.seen = set()
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if self.pending is not None:
            require(tag == "span", "unexpected changed line markup")
        if tag == "template" and not self.hidden and fields.get("shadowrootmode") == "open":
            require(not self.shadow, "nested shadow template")
            self.shadow = True
        elif tag in {"script", "style", "noscript", "svg", "template"}:
            self.hidden.append(tag)
        if self.hidden:
            return
        # File names arrive after all panels. Bind by slot even if a binary panel
        # has no text, or the file headers appear in a different order.
        if tag == "details" and self.shadow:
            require(not self.detail, "nested change panels")
            self.detail = True
        if tag == "slot" and (fields.get("name") or "").startswith("header-"):
            slot = fields["name"]
            require(self.detail and self.body is None and slot not in self.body_edits
                    and len(self.body_edits) < 512 and re.fullmatch(r"header-(?:0|[1-9][0-9]{0,2})", slot),
                    "missing or repeated panel")
            self.body = slot
            self.body_edits[slot] = []
        if tag == "div" and "diff-file-header" in (fields.get("class") or "").split():
            slot = fields.get("slot")
            require(not self.shadow and self.header is None and slot in self.body_edits
                    and slot not in self.assigned and len(attrs) == len(fields), "unmatched file header")
            self.header = slot
        if tag == "link" and fields.get("rel") == "canonical":
            self.urls.append(fields.get("href"))
        if tag == "meta" and fields.get("property") == "og:url":
            self.urls.append(fields.get("content"))
        if tag == "time":
            self.times.append(fields.get("title"))
        if fields.get("data-target") == "DiffToolbar":
            raw = fields.get("data-props")
            require(isinstance(raw, str) and len(raw) < 65536, "missing diff summary")
            data = files.decode(raw)
            require(isinstance(data, dict) and isinstance(data.get("stats"), dict), "missing stats")
            self.stats.append(data["stats"])
        if tag == "button" and "diff-file-copy" in (fields.get("class") or "").split():
            path = fields.get("data-path")
            require(isinstance(path, str) and 1 <= len(path) <= 512 and not CONTROL.search(path)
                    and path not in self.edits and len(self.edits) < 512, "bad or repeated path")
            require(self.header is not None, "file path outside bound header")
            self.edits[path] = self.body_edits[self.header]
            self.assigned.add(self.header)
            self.header = None
        if "data-line" in fields:
            require(self.detail and self.body is not None and tag == "div"
                    and len(attrs) == len(fields), "unbound change")
            kind = fields.get("data-line-type")
            require(kind in ("change-addition", "change-deletion", "context"), "unknown edit type")
            if kind != "context":
                line = fields["data-line"]
                require(isinstance(line, str) and re.fullmatch("[1-9][0-9]{0,8}", line), "bad line number")
                key = self.body, kind, line
                require(key not in self.seen, "repeated edit")
                self.seen.add(key)
                self.pending = ("+" if kind == "change-addition" else "-", int(line), [])

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
            return
        if tag == "details" and self.shadow:
            require(self.detail and self.body is not None and not self.pending, "unmatched file body")
            self.body, self.detail = None, False
        if tag == "template":
            require(self.shadow and not self.detail, "unfinished change panel")
            self.shadow = False
        if tag == "div":
            require(self.header is None, "missing file path")
        if self.pending is not None and tag == "div":
            side, number, parts = self.pending
            value = "".join(parts)
            # A changed blank line may contain only the renderer's newline. Keep
            # meaningful code text exact and reject other control characters.
            value = value.rstrip("\r\n")
            require(not CONTROL.search(value.replace("\t", "")), "unsupported change text")
            self.body_edits[self.body].append((side, number, value))
            self.pending = None

    def handle_data(self, text):
        if not self.hidden and self.pending is not None:
            self.pending[2].append(text)


def validate(raw, row):
    require(0 < len(raw) <= 4_000_000, "change page too large or empty")
    page = Viewer()
    page.feed(raw.decode("utf-8"))
    page.close()
    require(page.pending is None and not page.hidden and not page.shadow and page.header is None
            and page.assigned == page.body_edits.keys(), "incomplete page")
    require(page.urls and set(page.urls) == {target(row)}, "unexpected revision link")
    require(page.times == [format_datetime(parse_time(row["date"]), usegmt=True)], "revision time mismatch")
    require(len(page.stats) == 1 and page.edits, "missing file list or summary")
    stats = page.stats[0]
    visible = dict(files=len(page.edits),
                   additions=sum(kind == "+" for edits in page.edits.values() for kind, _, _ in edits),
                   deletions=sum(kind == "-" for edits in page.edits.values() for kind, _, _ in edits))
    require(all(type(stats.get(k)) is int and 0 <= v <= stats[k] for k, v in visible.items()),
            "inconsistent file or line counts")
    return dict(stats={k: stats[k] for k in visible}, visible=visible, edits=page.edits)


def inspect(root, pin, prior, cutoff, selection, *, show=None, file_index=0, start=0, count=8):
    proof = history.verify(root, pin)
    expected = {target(r): r for r in selection}
    require(len(selection) == len(expected) and 1 <= len(expected) <= 12, "bad change set")
    require(0 <= file_index < 512 and 0 <= start and 1 <= count <= 24, "invalid excerpt range")
    index, detail = [], None
    for row, name, receipt in history.receipts(root, proof, prior, cutoff, expected,
                                               kind="public_hub_revision_notes_only", mime="text/html"):
        path = Path(root)/name
        require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 4_000_000,
                "bad change page")
        raw = path.read_bytes()
        require(sha256(raw).hexdigest() == receipt["sha256"], "change page digest mismatch")
        view = validate(raw, row)
        edits = view["edits"]
        labels = Counter(category(p, e) for p, e in edits.items())
        item = dict(id=row["id"], paths=dict(labels), declared=view["stats"], visible=view["visible"],
                    counts_match=view["stats"] == view["visible"])
        index.append(item)
        if row["id"] == show:
            require(file_index < len(edits), "file index not found")
            path_label = list(edits)[file_index]
            changes = edits[path_label]
            require(start == 0 or start < len(changes), "excerpt offset out of bounds")
            excerpt = [dict(side=kind, line=line, text=text[:512], clipped=len(text)>512)
                       for kind, line, text in changes[start:start+count]]
            detail = dict(**item, url=target(row), receipt_sha256=receipt["sha256"], observed=receipt["end"],
                          date=row["date"], file_index=file_index, file=path_label,
                          kind=category(path_label, changes), start=start, total=len(changes), excerpt=excerpt)
    require(show is None or detail is not None, "unknown reference")
    return dict(diff_pin=pin, diff_available=proof["available"], index=index, index_bytes=len(compact(index).encode()),
                detail=detail, partial=sum(not r["counts_match"] for r in index),
                untrusted_text=True, inference_tested=False, file_download_tested=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("authors", type=Path)
    for name in ("pin", "since", "cutoff", "commits", "commit-pin"):
        parser.add_argument("--"+name, required=True)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--ref", required=True, action="append", help="repository@commit from hub_history")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", type=Path, help="one public viewer capture to a fresh directory")
    modes.add_argument("--saved", type=Path, help="local viewer receipt directory")
    parser.add_argument("--diff-pin")
    parser.add_argument("--show")
    parser.add_argument("--file", type=int, default=0)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=8)
    args = parser.parse_args(argv)
    try:
        require(bool(args.saved) == bool(args.diff_pin), "--saved requires --diff-pin and vice versa")
        require(not args.show or args.saved, "--show requires --saved")
        require(args.show or (not args.file and not args.start and args.count == 8), "select a revision first")
        prior, selection = choose(args.authors, args.pin, args.since, args.cutoff, args.limit, args.commits,
                                  args.commit_pin, args.ref)
        result = dict(mode="plan", targets=[target(r) for r in selection])
        if args.live:
            require(hub.now() >= parse_time(prior), "history in the future")
            receipt = hub._capture(args.live, selection, args.cutoff, notes=True)
            if receipt["failure"]:
                print(compact(dict(mode="incomplete", receipt=receipt)))
                raise SystemExit(2)
            args.saved, args.diff_pin = args.live, receipt["manifest_sha256"]
        if args.saved:
            result = dict(mode="observed", **inspect(args.saved, args.diff_pin, prior, args.cutoff, selection,
                                                      show=args.show, file_index=args.file, start=args.start,
                                                      count=args.count))
        print(compact(dict(author_pin=args.pin, commit_pin=args.commit_pin, cutoff=args.cutoff, **result)))
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
