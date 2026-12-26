"""Read saved English Steam video card surveys and compare overlapping monthly shares offline."""
import argparse
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from .model import parse_time

SOURCE = "https://store.steampowered.com/hwsurvey/videocard/"
OVERVIEW = "https://store.steampowered.com/hwsurvey/"
FILTERS = {"Windows, Mac and Linux": "combined", "Combined": "combined",
           "Windows Only": "pc", "Windows": "pc", "Mac Only": "mac", "Mac": "mac",
           "Linux Only": "linux", "Linux": "linux"}
LIMIT = 2_000_000
MONTHS = ("January February March April May June July August September October November December"
          .split())
PLATFORMS = {"ALL": "all", "LINUX": "linux", "WINDOWS": "windows", "MAC": "mac", "MACOS": "mac"}
LEFT = "substats_col_left"
MONTH = "substats_col_month"
LAST = MONTH + "_last_pct"
CHANGE = MONTH + "_last_chg"


def _platform(title, context):
    title = title.upper()
    for name, key in PLATFORMS.items():
        if title in (f"{name} VIDEO CARDS", f"ALL VIDEO CARDS ({name})",
                     f"ALL VIDEO CARDS - {name}", f"VIDEO CARDS ({name})"):
            if context and key not in ("all", context):
                raise ValueError("conflicting platform labels")
            return context or key
    if "VIDEO CARDS" in title:
        raise ValueError(f"unknown platform: {title}")
    return None


MAIN_COLUMNS = {"stats_col_mid": LEFT, "stats_col_right": LAST, "stats_col_right2": CHANGE}


class _Survey(HTMLParser):
    """Keep separate row and cell boundaries even with nested vendor icons and spans."""

    def __init__(self):
        super().__init__()
        self.titles = []
        self.stack = []
        self.cell = None
        self.row = None
        self.section = None
        self.sections = []
        self.filters = []
        self.hidden = []
        self.labels = []
        self.in_details = False
        self.in_summary = False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "a" and re.search(r"display:\s*none", attr.get("style") or "", re.I):
            link = attr.get("href") or ""
            if link.startswith("?platform="):
                self.hidden.append(link.removeprefix("?platform="))
        if tag not in ("div", "h1", "span"):
            return
        classes = set((attr.get("class") or "").split())
        context = self.stack[-1][1] if self.stack else None
        platform = attr.get("data-platform") or attr.get("data-os")
        if platform:
            context = PLATFORMS.get(platform.upper(), "unknown")
        elif (attr.get("id") or "").lower() in ("linux", "windows", "mac", "macos"):
            context = PLATFORMS[attr["id"].upper()]
        kind = "container" if attr.get("id") == "sub_stats" else None
        identifier = attr.get("id")
        if self.cell is not None and (identifier == "platform_pulldown"
                                      or self.in_summary and "stats_col_left" in classes):
            raise ValueError("nested overview labels")
        if identifier == "cat3_stats_row":
            self.in_summary = True
            kind = "summary"
        elif identifier == "cat3_details":
            if self.in_details or self.sections:
                raise ValueError("ambiguous overview section")
            self.in_details = True
            self.section = dict(title="Video Card Description", rows=[], platform="overview")
            self.sections.append(self.section)
            kind = "details"
        elif identifier == "platform_pulldown":
            kind = "filter"
            self.cell = []
        elif self.in_summary and "stats_col_left" in classes:
            kind = "label"
            self.cell = []
        elif "substats_row" in classes or (self.in_details and "stats_data_row" in classes):
            if self.row is not None or self.cell is not None or self.section is None:
                raise ValueError("unexpected row")
            self.row = []
            kind = "row"
        elif self.in_details and self.row is not None and classes.intersection(MAIN_COLUMNS):
            if self.cell is not None:
                raise ValueError("nested overview cells")
            kind = next(MAIN_COLUMNS[c] for c in MAIN_COLUMNS if c in classes)
            self.cell = []
        elif tag == "h1" or classes.intersection((LEFT, MONTH, LAST, CHANGE)):
            if self.cell is not None:
                raise ValueError("nested survey cells")
            kind = "h1" if tag == "h1" else next(c for c in (LEFT, MONTH, LAST, CHANGE) if c in classes)
            self.cell = []
        self.stack.append((kind, context, "col_header" in classes))

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag not in ("div", "h1", "span") or not self.stack:
            return
        kind, context, header = self.stack.pop()
        if kind in (None, "container"):
            return
        if kind == "details":
            self.in_details = False
            return
        if kind == "summary":
            self.in_summary = False
            return
        if kind == "row":
            self.section["rows"].append(self.row)
            self.row = None
            return
        value = " ".join("".join(self.cell).split())
        self.cell = None
        if kind == "h1":
            self.titles.append(value)
        elif kind == "filter":
            self.filters.append(value)
        elif kind == "label":
            self.labels.append(value)
        elif kind == LEFT and header and self.row is None:
            self.section = dict(title=value, platform=_platform(value, context), header=[], rows=[])
            self.sections.append(self.section)
        elif self.row is not None:
            self.row.append((kind, value))
        elif self.section is not None:
            if "header" not in self.section:
                raise ValueError("unexpected detail columns in overview")
            self.section["header"].append((kind, value))


def _months(header, year, month):
    if header and header[-1][0] == CHANGE:
        header = header[:-1]
    n = len(header)
    if not 2 <= n <= 12 or [k for k, _ in header] != [MONTH] * (n - 1) + [LAST]:
        raise ValueError("invalid month columns")
    result = []
    for i, (_, label) in enumerate(header):
        y, m = divmod(year * 12 + month + i - n + 1, 12)
        if label.upper() != MONTHS[m][:3].upper() or y < 1:
            raise ValueError("nonconsecutive months or title mismatch")
        result.append(f"{y:04}-{m + 1:02}")
    return result


def _percent(value, signed=False):
    if value in ("", "-", "—", "–", "N/A"):
        return None
    match = re.fullmatch(r"([+-]?)([0-9]{1,3})(?:\.([0-9]{1,2}))?%", value.replace("−", "-"))
    if not match or (match[1] and not signed):
        raise ValueError(f"invalid percentage: {value}")
    units = int(match[2]) * 100 + int((match[3] or "").ljust(2, "0"))
    if units > 10000:
        raise ValueError("out of range percentage")
    return (-units if match[1] == "-" else units) / 100


def _delta(old, new):
    if old is not None and new is not None:
        return round(new - old, 2)


def _table(section, year, month):
    if section["platform"] == "overview":
        months = [f"{year:04}-{month + 1:02}"]
    else:
        months = _months(section["header"], year, month)
    columns = [LEFT] + [MONTH] * (len(months) - 1) + [LAST, CHANGE]
    cards = {}
    mismatches = []
    for row in section["rows"]:
        if [k for k, _ in row] != columns:
            raise ValueError("missing or reordered cells")
        name = row[0][1]
        if not name or name in cards:
            raise ValueError(f"empty or duplicate card: {name}")
        shares = [_percent(v) for _, v in row[1:-1]]
        reported = _percent(row[-1][1], signed=True)
        deltas = {m: _delta(a, b) for m, a, b in zip(months[1:], shares, shares[1:])}
        if deltas and reported is not None and deltas[months[-1]] not in (None, reported):
            mismatches.append(name)
        cards[name] = dict(share_pct=dict(zip(months, shares)), delta_pp=deltas,
                           reported_delta_pp=reported, aggregate=name.casefold() == "other")
    if not cards:
        raise ValueError("empty survey table")
    coverage = {}
    for m in months:
        values = [c["share_pct"][m] for c in cards.values() if c["share_pct"][m] is not None]
        coverage[m] = dict(present=len(values), missing=len(cards) - len(values),
                           zeros=values.count(0), sum_pct=round(sum(values), 2) if values else None)
    return dict(title=section["title"], months=months, coverage=coverage, cards=cards,
                change_mismatches=mismatches)


def snapshot(raw: bytes, observed: str):
    clock = parse_time(observed)
    if len(raw) > LIMIT:
        raise ValueError("oversized archive")
    page = _Survey()
    page.feed(raw.decode("utf-8-sig"))
    page.close()
    if any(kind for kind, _, _ in page.stack) or len(page.titles) != 1:
        raise ValueError("incomplete page or ambiguous survey heading")
    title = re.fullmatch(r"Steam Hardware & Software Survey: ([A-Za-z]+) ([0-9]{4})", page.titles[0])
    if not title or title[1] not in MONTHS:
        raise ValueError("expected English survey month")
    year, month = int(title[2]), MONTHS.index(title[1])
    if not year or (year, month + 1) > (clock.year, clock.month):
        raise ValueError("survey later than observation month")
    meta = dict(sha256=sha256(raw).hexdigest(), observed=clock.isoformat(),
                survey_month=f"{year:04}-{month + 1:02}")
    if page.labels or page.filters:
        if (len(page.sections) != 1 or page.sections[0]["platform"] != "overview"
                or page.labels != ["Video Card Description"] or len(page.filters) != 1):
            raise ValueError("ambiguous overview or missing platform")
        platform = FILTERS.get(page.filters[0])
        if platform is None or (page.hidden and page.hidden != [platform]):
            raise ValueError("unknown or conflicting overview platform")
        source = OVERVIEW if platform == "combined" else OVERVIEW + "?platform=" + platform
        key = "windows" if platform == "pc" else platform
        return dict(meta, source=source, basis="overview", platform_label=page.filters[0],
                    tables={key: _table(page.sections[0], year, month)})
    tables = {}
    ignored = []
    for section in page.sections:
        key = section["platform"]
        if key is None:
            ignored.append(section["title"])
        elif key in ("unknown", "overview") or key in tables:
            raise ValueError(f"unknown or repeated platform: {key}")
        else:
            tables[key] = _table(section, year, month)
    if not tables:
        raise ValueError("no video card tables")
    return dict(meta, source=SOURCE, basis="video_card_detail", tables=tables,
                ignored_sections=ignored)


def compare(previous, current):
    """Match only common platform/month/model cells. Keep coverage changes separate."""
    if previous["source"] != current["source"]:
        raise ValueError("cannot compare different survey sources or filters")
    if parse_time(previous["observed"]) >= parse_time(current["observed"]):
        raise ValueError("observations must increase")
    if previous["survey_month"] > current["survey_month"]:
        raise ValueError("survey month moved backwards")
    start, end = previous["survey_month"], current["survey_month"]
    y1, m1 = map(int, start.split("-"))
    y2, m2 = map(int, end.split("-"))
    adjacent = (y2 - y1) * 12 + m2 - m1 == 1
    overlap = {}
    for key in sorted(previous["tables"].keys() & current["tables"].keys()):
        a, b = previous["tables"][key], current["tables"][key]
        months = sorted(set(a["months"]) & set(b["months"]))
        old, new = a["cards"], b["cards"]
        revisions, availability = [], []
        monthly = {} if adjacent else None
        matched = 0
        for name in sorted(old.keys() & new.keys()):
            if adjacent:
                monthly[name] = _delta(old[name]["share_pct"][start], new[name]["share_pct"][end])
            for month in months:
                x, y = old[name]["share_pct"][month], new[name]["share_pct"][month]
                change = _delta(x, y)
                matched += change is not None
                if x != y:
                    target = revisions if change is not None else availability
                    target.append(dict(name=name, month=month, previous_pct=x, current_pct=y,
                                       revision_pp=change))
        overlap[key] = dict(months=months, comparable_cells=matched, revisions=revisions,
                            availability_changes=availability, monthly_delta_pp=monthly,
                            only_previous=sorted(old.keys() - new.keys()),
                            only_current=sorted(new.keys() - old.keys()))
    return dict(previous=previous, current=current, overlap=overlap)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", nargs="?", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--previous-at", help="previous capture time with offset")
    parser.add_argument("--current-at", required=True, help="current capture time with offset")

    parser.add_argument("--overview", type=Path, help="separate overview for the same month")
    parser.add_argument("--overview-at", help="overview capture time with offset")

    def read(path, observed):
        if not path.is_file():
            raise ValueError("expected local HTML file")
        with path.open("rb") as stream:
            return snapshot(stream.read(LIMIT + 1), observed)

    args = parser.parse_args(argv)
    try:
        if bool(args.previous) != bool(args.previous_at):
            raise ValueError("supply previous and --previous-at together")
        if bool(args.overview) != bool(args.overview_at):
            raise ValueError("supply --overview and --overview-at together")
        result = read(args.current, args.current_at)
        if args.overview:
            overview = read(args.overview, args.overview_at)
            if (result["basis"] != "video_card_detail" or overview["basis"] != "overview"
                    or overview["survey_month"] != result["survey_month"]):
                raise ValueError("expected a separate overview for the current detail month")
            result["overview"] = overview
        if args.previous:
            result = compare(read(args.previous, args.previous_at), result)
    except (ValueError, OSError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
