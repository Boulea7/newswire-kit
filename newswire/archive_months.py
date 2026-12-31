"""Plan public hardware archive months and check section dates. Offline, no HTTP client."""
from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo

from .model import parse_time

SITES = {
    "benchlife": ("Asia/Taipei", "https://benchlife.info/%Y/%m/"),
    "pcwatch": ("Asia/Tokyo", "https://pc.watch.impress.co.jp/backno/top/index%Y%m.html"),
    "akiba": ("Asia/Tokyo", "https://akiba-pc.watch.impress.co.jp/backno/top/index%Y%m.html"),
    "computerbase": ("Europe/Berlin", "https://www.computerbase.de/%Y-%m/"),
}
TOKENS = re.compile(r"(?:[0-9]{4}-)?[0-9]{2}-[0-9]{2}")
UTC = timezone.utc


@dataclass(frozen=True)
class Month:
    site: str
    zone: str
    key: str
    url: str
    first_day: str
    last_day: str


def plan(site: str, since: datetime, until: datetime) -> list[Month]:
    """Newest first. The end is exclusive; enumerate local months, not UTC months."""
    if site not in SITES:
        raise ValueError("unknown site")
    if not all(isinstance(t, datetime) and t.utcoffset() is not None for t in (since, until)):
        raise ValueError("explicit offsets required")
    start, stop = since.astimezone(UTC), until.astimezone(UTC)
    if not timedelta(0) < stop - start <= timedelta(days=31):
        raise ValueError("expected a positive window up to 31 days")
    name, template = SITES[site]
    zone = ZoneInfo(name)
    first = start.astimezone(zone).date()
    last = (stop - timedelta(microseconds=1)).astimezone(zone).date()
    output = []
    while True:
        month = last.replace(day=1)
        output.append(Month(site, name, month.strftime("%Y-%m"), month.strftime(template),
                            max(month, first).isoformat(), last.isoformat()))
        if month <= first:
            return output
        last = month - timedelta(days=1)


def section_date(token: str, anchor: date) -> date:
    """The Elec uses MM-DD for recent posts and YYYY-MM-DD for earlier years.

    This is a page selection hint. Never turn a section label into a publication timestamp.
    """
    if not isinstance(token, str) or not TOKENS.fullmatch(token) or type(anchor) is not date:
        raise ValueError("invalid section date")
    if len(token) == 10:
        result = date.fromisoformat(token)
    else:
        year = anchor.year - int(token > anchor.strftime("%m-%d"))
        result = date.fromisoformat(f"{year:04d}-{token}")
    if result > anchor:
        raise ValueError("future section date")
    return result


def inspect(site: str, since: datetime, until: datetime,
            lookup: Callable[[Month], int]) -> list[dict]:
    """Visit only planned month indexes. A missing index does not imply site-wide denial.

    The caller supplies a policy-checked lookup and owns response storage, timing and pacing.
    A 200 only confirms receipt, not a successful parse. Exceptions stop iteration.
    """
    rows = []
    stopped = False
    for entry in plan(site, since, until):
        if stopped:
            status, state = None, "held"
        else:
            status = lookup(entry)
            if type(status) is not int or status not in range(100, 600):
                raise ValueError("invalid HTTP status")
            if status == 200:
                state = "received"
            elif status == 404:
                state = "index_missing"
            else:
                state, stopped = "stop", True
        rows.append(dict(**asdict(entry), http=status, state=state))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("site", choices=list(SITES))
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", required=True, help="exclusive timestamp with offset")
    ap.add_argument("--responses", help="offline rehearsal, comma-separated HTTP statuses in request order")
    args = ap.parse_args(argv)
    try:
        window = (args.site, parse_time(args.since), parse_time(args.until))
        if args.responses is None:
            data = {"requests": [asdict(row) for row in plan(*window)]}
        else:
            if not re.fullmatch(r"[1-5][0-9]{2}(?:,[1-5][0-9]{2}){0,2}", args.responses):
                raise ValueError("expected one to three status values")
            statuses = iter(map(int, args.responses.split(",")))
            rows = inspect(*window, lambda _: next(statuses, None))
            if next(statuses, None) is not None:
                raise ValueError("extra responses after end of plan or site hold")
            data = {"simulation": True, "checks": rows}
    except (ValueError, OverflowError) as exc:
        ap.error(str(exc))
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
