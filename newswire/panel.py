"""Build a rotating manual check queue without using prices as observations."""

from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

from . import alerts
from .model import parse_time
from .witness import catalog


def _rotate(watches, day, reserve):
    groups = defaultdict(list)
    for key in sorted(watches):
        groups[watches[key]["platform"]].append(key)
    markets = sorted(groups)
    if reserve < len(markets):
        # Count prior visits to each market, even on days it was skipped.
        chosen = []
        for slot in range(day * reserve, (day + 1) * reserve):
            visit, index = divmod(slot, len(markets))
            group = groups[markets[index]]
            chosen.append(group[visit % len(group)])
        return chosen

    # Same quotas every day. Pass unused slots from small markets to larger ones.
    quotas = Counter()
    remaining = min(reserve, len(watches))
    while remaining:
        for market in markets:
            if quotas[market] < len(groups[market]):
                quotas[market] += 1
                remaining -= 1
                if not remaining:
                    break
    return [groups[market][(day * size + i) % len(groups[market])]
            for market, size in quotas.items() for i in range(size)]


def plan(watchlist, notices, *, cutoff, hours=24, limit=30, reserve=10):
    """Schedule blind checks first, then fill free slots with validated notices."""
    if type(limit) is not int or type(reserve) is not int or not 1 <= reserve <= limit:
        raise ValueError("expected integers with 1 <= reserve <= limit")
    local_day = parse_time(cutoff).astimezone(ZoneInfo("Asia/Shanghai")).date()
    watches = catalog(watchlist)
    blind = _rotate(watches, local_day.toordinal(), reserve)
    panel = set(blind)

    report = alerts.plan(notices, watchlist, cutoff=cutoff, hours=hours, limit=limit)
    matched = {row["watch"]: row for row in report["routes"]}
    routes = []
    for key in blind:
        routes.append({**matched.get(key, {}), "watch": key, "action": "manual_check",
                       "source": "both" if key in matched else "blind"})
    for key, row in matched.items():
        if key not in panel:
            action = "manual_check" if len(routes) < limit else "deferred_limit"
            routes.append({**row, "action": action, "source": "notice"})

    queued = routes[:limit]
    selected = {row["watch"] for row in queued}
    queue = [watches[row["watch"]] for row in queued]
    counts = report["counts"]
    sources = Counter(row["source"] for row in queued)
    counts.update(queued=len(queue), deferred=len(routes) - len(queue), gaps=len(watches) - len(queue),
                  blind=sources["blind"], notice=sources["notice"], both=sources["both"],
                  blind_total=len(blind))
    coverage = report["coverage"]
    coverage.update(blind=dict(Counter(watches[key]["platform"] for key in blind)),
                    queued=dict(Counter(row["platform"] for row in queue)),
                    unmatched=sorted(coverage["unmatched"]), gaps=sorted(watches.keys() - selected),
                    deferred=[row["watch"] for row in routes[limit:]])
    report.update(local_day=local_day.isoformat(), reserve=reserve, routes=routes, queue=queue,
                  policy="Blind rotation by Shanghai day and platform. Notices favor promoted "
                         "products and fill remaining slots newest first. Manual checks only. "
                         "Queue coverage does not establish price or stock.")
    return report
