"""Inspect English TrendForce price panels from a pinned bulletin_capture folder offline."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re

HOST = "https://www.trendforce.com"
DRAM = HOST + "/price/dram/dram_spot"
FLASH = HOST + "/price/flash/flash_spot"
REPORTS = HOST + "/research/memory-storage"
ROBOTS = "www.trendforce.com.robots.txt"
LOCAL = timezone(timedelta(hours=8))
TITLES = {DRAM: "DRAM", FLASH: "NAND Flash"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def timestamp(value):
    require(isinstance(value, str), "timestamp required")
    dt = datetime.fromisoformat(value)
    require(dt.utcoffset() is not None, "timestamp needs an offset")
    return dt.astimezone(LOCAL)


def read_file(folder, name, digest):
    path = folder / name
    require(path.is_file() and not path.is_symlink(), f"missing or unsafe file: {name}")
    with path.open("rb") as stream:
        raw = stream.read(1_000_001)
    require(0 < len(raw) <= 1_000_000 and sha256(raw).hexdigest() == digest,
            f"size or SHA-256 mismatch: {name}")
    return raw


def decode_record(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON key")
        return result
    return json.loads(raw, object_pairs_hook=unique)


def unseal(folder, digest, cutoff=None):
    manifest = decode_record(read_file(folder, "integrity.json", digest))
    files = manifest["files"]
    ready = timestamp(manifest["available"])
    intent = decode_record(read_file(folder, "intent.json", files["intent.json"]))
    receipts = decode_record(read_file(folder, "requests.json", files["requests.json"]))
    urls = intent["targets"]
    require(intent["kind"] == "market" and isinstance(urls, list)
            and len(urls) == len(set(urls)) and {DRAM, FLASH} <= set(urls) <= {DRAM, FLASH, REPORTS},
            "need exactly DRAM and NAND pages, optionally reports")
    expected = [(ROBOTS, HOST + "/robots.txt", "text/plain")]
    expected += [(f"{i}.html", url, "text/html") for i, url in enumerate(urls)]
    require(set(files) == {"intent.json", "requests.json", *(name for name, _, _ in expected)}
            and isinstance(receipts, list) and len(receipts) == len(expected), "incomplete capture")
    prev, stop = timestamp(intent["started_at"]), timestamp(intent["cutoff"])
    require(prev <= ready < stop and stop - prev <= timedelta(days=1), "invalid capture window")
    if cutoff is not None:
        stop = min(stop, timestamp(cutoff))
        require(ready < stop, "not available before cutoff")
    pages = {}
    for (name, url, mime), receipt in zip(expected, receipts):
        start, end = timestamp(receipt["start"]), timestamp(receipt["end"])
        require(prev <= start <= end <= ready, "invalid receipt order or late response")
        require(receipt["url"] == url and receipt["status"] == "ok" and receipt["http"] == 200
                and receipt["mime"] == mime and receipt["sha256"] == files[name],
                f"invalid receipt: {name}")
        raw = read_file(folder, name, files[name])
        if url in TITLES:
            pages[url] = (raw.decode("utf-8-sig"), end)
        prev = end
    return ready, stop, pages


# Exact column order matters, including the final chart column.
SESSION = "Session High|Session Low|Session Average"
DAILY = f"Item|Daily High|Daily Low|{SESSION}|Session Change|History"
WEEKLY = f"Item|Weekly High|Weekly Low|{SESSION}|Average Change|History"
RANGE = "High|Low|Average"
CONTRACT = "|Average Change|Low Change|History"
# Page, title stem, form, header. An empty header denotes a listing only.
SCHEMAS = {
    "dram_spot": (DRAM, "DRAM Spot Price", "chip", DAILY),
    "dram_contract": (DRAM, "DRAM Contract Price", "mixed", "Item|" + SESSION + CONTRACT),
    "module_spot": (DRAM, "Module Spot Price", "module", WEEKLY),
    "gddr_spot": (DRAM, "GDDR Spot Price", "chip", WEEKLY),
    "lpddr_spot": (DRAM, "LPDDR Spot Price", "chip", ""),
    "mobileDram_contract": (DRAM, "Mobile DRAM Contract Price", "mobile", ""),
    "flash_spot": (FLASH, "NAND Flash Spot Price", "chip", DAILY),
    "flash_contract": (FLASH, "NAND Flash Contract Price in Memory Card/UFD", "chip",
                       "Item|" + RANGE + CONTRACT),
    "wafer_spot": (FLASH, "Wafer Spot Price", "wafer", WEEKLY.replace("Average Change", "Session Change")),
    "memCard_spot": (FLASH, "Memory Card Spot Price", "card", DAILY),
    "pcc_oem_ssd_contract": (FLASH, "PC-Client OEM SSD Contract Price", "ssd", "Item|" + RANGE),
    "ssd_street": (FLASH, "SSD Street Price", "ssd", "Brand|Interface|Series|Capacity|" + RANGE + "|Change"),
    "wafer_contract": (FLASH, "NAND Flash Wafer Contract Price", "wafer", ""),
    "emmc_spot": (FLASH, "eMMC Spot Price", "embedded", ""),
    "emmc_contract": (FLASH, "eMMC/UFS Contract Price", "embedded", ""),
}


def clean(parts):
    return " ".join("".join(parts).split())


class Panels(HTMLParser):
    """Collect only table cells and local metadata inside a price-content div."""

    def __init__(self):
        super().__init__()
        self.lang = self.title = self.panel = self.field = self.part = self.cell = self.row = None
        self.panels = {}
        self.depth = 0
        self.table = self.in_title = False
        self.field_depth = 0

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        if self.panel is not None or tag == "html" or "price-content" in classes:
            require(len(attrs) == len(attributes), "duplicate attribute")
        if tag == "html":
            require(self.lang is None, "multiple roots")
            self.lang = attrs.get("lang", "")
        if tag == "title" and self.panel is None:
            require(self.title is None, "multiple titles")
            self.title = []
            self.in_title = True
        if tag == "div" and "price-content" in classes:
            key = attrs.get("id")
            require(self.panel is None and key in SCHEMAS and key not in self.panels,
                    "unexpected or duplicate panel")
            self.panel = self.panels[key] = {}
        if self.panel is None:
            require(tag != "table" or "price-table" not in classes, "unbound price table")
            return
        if tag == "div":
            self.depth += 1
            for name in ("price-title", "price-last-update"):
                if name in classes:
                    require(self.field is None and name not in self.panel and "table" not in self.panel,
                            "ambiguous panel metadata")
                    self.field = self.panel[name] = []
                    self.field_depth = self.depth
        if tag == "table":
            require("price-table" in classes and "table" not in self.panel and self.field is None,
                    "ambiguous table")
            self.table = self.panel["table"] = True
        if not self.table:
            return
        if tag in ("thead", "tbody", "tfoot"):
            require(self.part is None and tag not in self.panel, "ambiguous table section")
            self.part = tag
            self.panel[tag] = []
        elif tag == "tr":
            require(self.part and self.row is None, "unbound row")
            self.row = []
        elif tag in ("td", "th"):
            require(self.row is not None and self.cell is None, "unbound cell")
            if self.part != "tfoot":
                require(tag == ("th" if self.part == "thead" else "td")
                        and not {"colspan", "rowspan"} & attrs.keys(), "ambiguous columns")
            self.cell = []

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.field is not None:
            self.field.append(data)
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if self.panel is None:
            return
        if tag == "div":
            if self.field is not None and self.depth == self.field_depth:
                self.field = None
            self.depth -= 1
            if not self.depth:
                require(not self.table and self.panel.get("table"), "incomplete panel")
                self.panel = None
        elif self.table:
            if tag in ("td", "th"):
                require(self.cell is not None, "missing cell")
                self.row.append(clean(self.cell))
                self.cell = None
            elif tag == "tr":
                require(self.row is not None and self.cell is None, "incomplete row")
                self.panel[self.part].append(self.row)
                self.row = None
            elif tag in ("thead", "tbody", "tfoot"):
                require(self.part == tag and self.row is None, "incomplete section")
                self.part = None
            elif tag == "table":
                require(self.part is None, "incomplete table")
                self.table = False


def period_for(key, title, updated):
    stem = SCHEMAS[key][1]
    if key in ("dram_contract", "flash_contract"):
        months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
        stamp = re.fullmatch(re.escape(stem) + r" \(([12]H ([A-Z][a-z]{2}))\)", title)
        require(stamp and stamp[2] == months[updated.month - 1], f"{key}: month mismatch")
        return stamp[1]
    if key == "pcc_oem_ssd_contract":
        period = f"{(updated.month - 1) // 3 + 1}Q'{updated.year % 100:02d}"
        require(title == f"{stem} ({period})", f"{key}: quarter mismatch")
        return period
    require(title == stem, f"{key}: title mismatch")
    return None


def parse_row(key, columns, cells):
    require(len(columns) == len(cells), f"{key}: incorrect row width")
    row = {}
    for label, value in zip(columns, cells):
        field = label.lower().replace(" ", "_")
        if label == "History":
            require(not value, f"{key}: unexpected history data")
        elif label in ("Item", "Brand", "Interface", "Series", "Capacity"):
            require(value and value.isprintable(), f"{key}: missing description")
            row[field] = value
        elif label.endswith("Change"):
            match = re.fullmatch(r"([▲▼—]?)\s*([+-]?[0-9]+(?:\.[0-9]+)?)\s*%", value)
            change = None
            if match:
                arrow, number = match.groups()
                sign = Decimal(number).compare(Decimal(0))
                if not arrow or arrow == {1: "▲", -1: "▼", 0: "—"}[sign]:
                    change = number
            row[field + "_pct"] = change
        else:
            require(re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", value),
                    f"{key}: missing or ambiguous price")
            row[field] = value.replace(",", "")
    prefix = "session_" if "session_average" in row else ""
    low, average, high = (Decimal(row[prefix + suffix]) for suffix in ("low", "average", "high"))
    require(0 < low <= average <= high, f"{key}: inconsistent range")
    for prefix in ("daily_", "weekly_"):
        if prefix + "low" in row:
            require(0 < Decimal(row[prefix + "low"]) <= Decimal(row[prefix + "high"]),
                    f"{key}: inconsistent range")
    form = SCHEMAS[key][2]
    item = row.get("item", "")
    if form == "mixed":
        form = None
        if re.search(r"\b(?:SO-?|[URL]?)DIMM\b", item):
            form = "module"
        elif re.search(r"[0-9]+Gb\b", item):
            form = "chip"
    row["form"] = form
    row["grade"] = "eTT" if re.search(r"\beTT\b", item, re.I) else None
    return row


def panel_data(key, panel, end, as_of, max_age_hours):
    url, _, form, header = SCHEMAS[key]
    title = clean(panel.get("price-title", []))
    clock = clean(panel.get("price-last-update", []))
    data = dict(id=key, page=TITLES[url], url=url, market=key.split("_")[-1], form=form,
                received=end.isoformat(), updated=None, period=None, age_hours=None,
                status="no_quotes", count=0, ett_count=0, rows=[])
    if not header:
        require(not panel.get("thead") and not clock, f"{key}: listing changed")
        period_for(key, title, None)
        return data
    columns = header.split("|")
    require(panel.get("thead") == [columns], f"{key}: unknown columns")
    stamp = re.fullmatch(r"Last Update ([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}) \(GMT\+8\)", clock)
    require(stamp, f"{key}: missing or ambiguous table clock")
    updated = datetime.fromisoformat(stamp[1]).replace(tzinfo=LOCAL)
    require(updated <= end, f"{key}: update after response")
    period = period_for(key, title, updated)
    age = as_of - updated
    rows = [parse_row(key, columns, cells) for cells in panel.get("tbody", [])]
    require(rows, f"{key}: no quotes")
    data.update(updated=updated.isoformat(), period=period, age_hours=round(age.total_seconds() / 3600, 2),
                status="stale" if age > timedelta(hours=max_age_hours) else "within_age",
                count=len(rows), ett_count=sum(r["grade"] == "eTT" for r in rows), rows=rows)
    return data


def inspect_capture(folder, digest, *, cutoff=None, as_of=None, max_age_hours=24, table=None):
    require(1 <= max_age_hours <= 8760, "max age must be 1..8760 hours")
    require(table is None or table in SCHEMAS, "unknown table")
    ready, stop, pages = unseal(Path(folder), digest, cutoff)
    when = ready if as_of is None else timestamp(as_of)
    require(when >= ready, "capture unavailable as of requested time")
    tables = []
    for url, name in TITLES.items():
        source, end = pages[url]
        parser = Panels()
        parser.feed(source)
        parser.close()
        require(parser.lang == "en" and clean(parser.title or []) == f"{name} Price Trends | TrendForce",
                "page title or language mismatch")
        expected = [k for k, schema in SCHEMAS.items() if schema[0] == url]
        require(parser.panel is None and set(parser.panels) == set(expected), f"{name}: incomplete page")
        for key in expected:
            data = panel_data(key, parser.panels[key], end, when, max_age_hours)
            if table is None:
                del data["rows"]
            if table is None or key == table:
                tables.append(data)
    return dict(sha256=digest, available=ready.isoformat(), cutoff=stop.isoformat(),
                as_of=when.isoformat(), max_age_hours=max_age_hours, currency=None, unit=None,
                verified_retail=False, tables=tables)


def display(result):
    print(f"Archive {result['available']} | as of {result['as_of']} | age limit {result['max_age_hours']}h")
    print("Market observations only. Currency and unit unverified. No checkout prices.")
    print(f"{'Table':24} {'Form':9} {'Updated (+08)':16} {'Period':7} {'Rows':>4} {'eTT':>3}  Status")
    for t in result["tables"]:
        clock = t["updated"][:16].replace("T", " ") if t["updated"] else "-"
        print(f"{t['id']:24} {t['form']:9} {clock:16} {t['period'] or '-':7} "
              f"{t['count']:4} {t['ett_count']:3}  {t['status']}")
        for row in t.get("rows", []):
            print("  " + " | ".join(f"{k}={v if v is not None else ''}" for k, v in row.items()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sha256", required=True, help="trusted SHA-256 of integrity.json")
    parser.add_argument("--cutoff", help="additional exclusive acquisition deadline with UTC offset")
    parser.add_argument("--as-of", help="age reference with UTC offset, default capture availability")
    parser.add_argument("--max-age-hours", type=int, default=24)
    parser.add_argument("--table", choices=SCHEMAS, help="show historical rows for a single table")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = inspect_capture(args.folder, args.sha256, cutoff=args.cutoff, as_of=args.as_of,
                                 max_age_hours=args.max_age_hours, table=args.table)
    except (OSError, ValueError, OverflowError, KeyError, TypeError, RecursionError) as exc:
        parser.error(f"invalid capture: {str(exc)[:120]}")
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        display(result)


if __name__ == "__main__":
    main()
