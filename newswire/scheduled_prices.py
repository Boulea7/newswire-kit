"""Check dated paid-tier lines in a pinned, local AI Studio pricing Markdown export."""
import argparse
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re


CAP = 2_000_000
MAX_LINES = 75_000
MONTHS = "January February March April May June July August September October November December".split()
WHEN = r"([A-Z][a-z]+) (\d{1,2}), (\d{4})"
MARK = re.compile(r"\b(?:through|starting)\s+(?:" + "|".join(MONTHS) + r")\b", re.I)
# Broad detection is intentionally separate from strict parsing.
SUSPECT = re.compile(r"\b(?:effective|until|from|starting|through|as of|after|before)\s+(?:[A-Za-z]{3,10}\.?\s+)?[0-9]"
                     r"|\b(?:19|20|21)[0-9]{2}[-/][01]?[0-9][-/][0-3]?[0-9]\b"
                     r"|\b[A-Za-z]{3,10}\.?\s+[0-9]{1,2},?\s+[0-9]{4}\b", re.I)
NUMBER = r"(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,10})?"
VALUE = re.compile(r"(Equivalent to )?\$(" + NUMBER + r")(.{0,88}?) (through|starting) " + WHEN + r"\.")
MODEL = re.compile(r"\*\[`(gemini-[a-z0-9][a-z0-9.-]{0,70})`\]\(/docs/models/\1\)\*")
ANCHOR = re.compile(r"## Gemini [^<>{}]{1,140} \{#(gemini-[a-z0-9.-]{1,71})\}")
TIERS = ("Standard", "Batch", "Flex", "Priority")
HEADER = ("Feature", "Free Tier", "Paid Tier, per 1M tokens in USD")
METRICS = {
    "Input price": {"": "input", " (text)": "text_input", " (text / image / video / audio)": "multimodal_input"},
    "Output price": {"": "output", " (audio)": "audio_output", " per 10s audio": "audio_equivalent_10s"},
    "Output price (including thinking tokens)": {"": "output_with_thinking"},
    "Context caching price": {"": "cache", " / 1,000,000 tokens per hour (storage price)": "cache_1m_hour"},
}


def need(value, why):
    if not value:
        raise ValueError(why)


def value(line):
    match = VALUE.fullmatch(line.removesuffix("\\\\").strip())
    need(match, "unrecognized amount, qualifier or date")
    equivalent, amount, suffix, way, month, day, year = match.groups()
    need(bool(equivalent) == (suffix == " per 10s audio"), "wrong equivalent")
    need(month in MONTHS, "bad month")
    return amount, suffix, way, date(int(year), MONTHS.index(month)+1, int(day))


def parse_table(rows):
    """Accept a small explicit grammar. Never zip prices across cells or neighboring tables."""
    cursor = 0

    def take(literal):
        nonlocal cursor
        need(cursor < len(rows) and rows[cursor][1] == literal, "table layout changed")
        cursor += 1

    def section(tag):
        nonlocal cursor
        take("<" + tag + ">")
        found = []
        while cursor < len(rows) and rows[cursor][1] == "<tr>":
            take("<tr>")
            row = []
            while cursor < len(rows) and rows[cursor][1] in ("<th>", "<td>"):
                end = "</" + rows[cursor][1][1:]
                cursor += 1
                start = cursor
                while cursor < len(rows) and "<" not in rows[cursor][1]:
                    cursor += 1
                row.append(rows[start:cursor])
                take(end)
            take("</tr>")
            need(len(row) == 3, "column count changed")
            found.append(row)
        take("</" + tag + ">")
        return found

    take("<table>")
    headers = section("thead")
    need(len(headers) == 1 and tuple(" ".join(s for _, s in c) for c in headers[0]) == HEADER,
         "unexpected units or column order")
    cells = section("tbody")
    take("</table>")
    need(cursor == len(rows), "extra table markup")
    return cells


def collect(lines):
    state = None
    pending = []
    results, seen, assigned = [], set(), set()
    prior = {n: lines[j-1][1] if j else None for j, (n, tag) in enumerate(lines) if tag == "<table>"}
    notices = []
    marks = {i for i, s in lines if MARK.search(s) or ("$" in s and SUSPECT.search(s))}
    need(0 < len(marks) <= 4000, "expected a bounded, explicit dated schedule")
    for i, s in lines:
        if not pending and i in marks and s.startswith("> ") and "$" not in s:
            # e.g. a warning about future cache multipliers, outside model rate tables.
            notices.append(i)
            continue
        if s.startswith("#"):
            need(not pending, f"heading inside table on line {i}")
            match = ANCHOR.fullmatch(s)
            state = {"anchor": match[1], "heading_line": i} if match else None
        elif s.startswith("*[`") and state:
            m = MODEL.fullmatch(s)
            state["model"] = m[1] if m and "model" not in state else None
        if s == "<table>":
            need(not pending, "nested table")
            pending.append((i, s))
            continue
        if not pending:
            continue
        pending.append((i, s))
        if s != "</table>":
            continue
        block, pending = pending, []
        if not any(n in marks for n, _ in block):
            continue
        start = block[0][0]
        tier = prior[start]
        need(state and state.get("model") and tier in TIERS, "unknown price table owner")
        need(state["model"] in (state["anchor"], state["anchor"]+"-preview"), "model link mismatch")
        for label, free, paid in parse_table(block):
            if not any(n in marks for n, _ in paid):
                continue
            need(len(label) == 1 and len(free) == 1 and free[0][1] in ("Free of charge", "Not available"),
                 "unknown row label or free tier")
            units = METRICS.get(label[0][1], {})
            need(paid and len(paid) % 2 == 0, "unpaired or qualified schedule")
            for (lo, a), (hi, b) in zip(paid[::2], paid[1::2], strict=True):
                try:
                    left, unit, old, last = value(a)
                    right, other, new, first = value(b)
                except ValueError as e:
                    raise ValueError(f"review dated cell at lines {lo}, {hi}") from e
                need(old == "through" and new == "starting" and last + timedelta(days=1) == first,
                     "date gap, overlap or reversed pair")
                need(unit == other and unit in units, "mixed or unsupported unit")
                key = state["model"], tier, units[unit]
                need(key not in seen, "duplicate price row")
                seen.add(key)
                assigned.update([lo, hi])
                results.append(dict(**state, tier=tier, metric=units[unit],
                                    prior_through=last.isoformat(), starting=first.isoformat(),
                                    usd_before=left, usd_after=right, lines=[lo, hi]))
    need(not pending, "unterminated table")
    missing = sorted(marks - assigned - set(notices))
    need(not missing and assigned <= marks and results, f"review unmatched date lines {missing[:8]}")
    return results, notices


def verify(path, pin):
    need(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= CAP, "invalid input")
    with path.open("rb") as stream:
        raw = stream.read(CAP+1)
    need(len(raw) <= CAP and sha256(raw).hexdigest() == pin, "pin mismatch")
    body = raw.decode("utf-8-sig")
    need(not any(token in body for token in ("\x00", "<!--", "```", "~~~")), "unsupported hidden or fenced text")
    rows = body.splitlines()
    need(len(rows) <= MAX_LINES and max(map(len, rows), default=0) <= 16000, "input shape")
    lines = [(i, s.strip()) for i, s in enumerate(rows, 1) if s.strip()]
    return collect(lines)


def summary(data, pin, show=None, tier=None, day=None):
    rows, notices = data
    need(not tier or show, "tier requires a model")
    chosen = [r for r in rows if (not day or r["starting"] == day) and
              (not show or r["model"] == show) and (not tier or r["tier"] == tier)]
    need(chosen, "no matching dated rows")
    report = dict(kind="dated_list_price_only", sha256=pin, publication_time=None, effective_timezone=None,
                  bill_verified=False, other_notice_lines=notices,
                  dates=dict(sorted(Counter(r["starting"] for r in chosen).items())),
                  model_rows=dict(sorted(Counter(r["model"] for r in chosen).items())), rows=len(chosen),
                  audio_equivalents=sum(r["metric"] == "audio_equivalent_10s" for r in chosen))
    counts = Counter()
    for row in chosen:
        if row["metric"] != "audio_equivalent_10s":
            delta = Decimal(row["usd_after"]) - Decimal(row["usd_before"])
            counts["higher" if delta > 0 else "lower" if delta < 0 else "same"] += 1
    report["direct_rates"] = {k: counts[k] for k in ("higher", "lower", "same")}
    if show:
        report["schedule"] = chosen
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--sha256", required=True)
    p.add_argument("--day", help="only rows whose new rate starts on this date")
    p.add_argument("--show", metavar="MODEL")
    p.add_argument("--tier", choices=TIERS)
    args = p.parse_args(argv)
    try:
        day = date.fromisoformat(args.day).isoformat() if args.day else None
        rows = verify(args.file, args.sha256)
        result = summary(rows, args.sha256, args.show, args.tier, day)
    except (ValueError, OverflowError, OSError) as e:
        p.error(str(e) if type(e) is ValueError else "could not read schedule")
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
