"""Summarize repeated personal support requests. Keep distinct signals addressable."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from . import desk_index, files, ledger, model

# Prefer exposing an ambiguous title over concealing a service incident.
_EVENT = re.compile(
    r"群体|大规模|批量|集体|多人|多个地区|大范围|大量|普遍|全站|多地|官方|状态页|中断|涨价|降价|"
    r"计费|停用|停服|弃用|下线|回归|更新后|升级后|发布|上线|实测|开源|实装|复现|缺陷|"
    r"跨区|延迟|故障|公告|模型变更|驱动|算力|芯片|首发|量产|显卡|显存|断供|政府|监管|泄露|"
    r"\b(?:outage|incident|degrad\w*|many users|everyone|anyone else|all users|status page|"
    r"multiple (?:users|regions|devices|accounts)|across|widespread|confirmed|regress\w*|"
    r"roll(?:ing|ed)?[ -]?out|change[ds]?|launch(?:ed|es)?|released?|announc\w+|breaking|"
    r"model_not_found|sunset|billing|price\w*|charge[sd]|latency|deprecated?|discontinued?|"
    r"production|reproduc\w+|after (?:an? )?(?:driver|patch|updat\w*|upgrad\w*)|"
    r"new (?:issue|failure|model|limit|fee|bug)|all (?:requests|calls|models)|"
    r"(?:stopped|no longer) working|(?:still|suddenly) down|(?:since|started) \d+|"
    r"driver[s]?|black screen|overheat\w*|firmware|hardware|cuda|rtx|dgx|hbm\w*|"
    r"5\d\d|cve-\d+|breach|security|recall|disable[sd]? globally)\b|"
    r"(?<![\w.])v?\d+\.\d+(?:\.\d+)?(?![\w.])", re.I)
_PATTERNS = (
    ("verification", re.compile(
        r"收不到.{0,5}(?:验证码|短信)|短信验证|人工验证|验证.{0,4}账户|"
        r"\b(?:sms|otp|verification code|manual verification|phone verification)\b", re.I)),
    ("access", re.compile(
        r"(?:申请|请求|帮我).{0,20}(?:访问|权限|开通)|"
        r"\b(?:please (?:enable|activate|whitelist)|request(?:ing)?(?: to)? (?:access|enable|sync|activate)|"
        r"public api endpoints? access|access to (?:the )?api|api access (?:unavailable|request)|"
        r"permission (?:error|denied)|account verification|verify (?:my )?account|"
        r"request(?:ing)? (?:for )?free credits|(?:free|quota) request for|not found for account)\b", re.I)),
    ("account", re.compile(
        r"(?:不能|无法|如何|怎么|我的).{0,10}(?:登录|登陆|账号|账户|订阅|续费)|"
        r"\b(?:(?:can['’]t|cannot|unable to) (?:sign in|log in|login|access my account)|"
        r"(?:my )?account (?:locked|suspended|disabled)|reset my|forgot my|lost access to my|"
        r"how (?:can|do) i (?:cancel|manage|renew|restore|enable|activate))\b", re.I)),
    ("setup", re.compile(
        r"(?:怎么|如何).{0,6}(?:安装|设置|配置|绑定)|"
        r"\b(?:how (?:can|do) i (?:set up|configure|install|link|fix)|help (?:with|setting up) my)\b", re.I)),
)
_CODE = re.compile(r"\b(?:[45]\d\d)\b")
_REGION = re.compile(r"\b(?:us|eu|ap|ca|sa)[-_](?:north|south|east|west|central)\w*(?:[-_]\d+)?\b", re.I)


def route(title):
    """Classify a reading priority, never a factual judgement."""
    surface = desk_index._norm(title)
    if _EVENT.search(surface):
        return "signal"
    for kind, pattern in _PATTERNS:
        if pattern.search(surface):
            return kind
    return "unresolved"


def build(records, cutoff, *, minimum=3):
    """Return opaque pointers only. The caller retains the unabridged reading list."""
    if type(minimum) is not int or not 3 <= minimum <= 1000:
        raise ValueError("need 3–1000 distinct titles")
    stop = model.parse_time(cutoff)
    records = list(records)
    group = defaultdict(list)
    direct, index = [], {}
    for raw in records:
        row = model.normalize(raw)
        key = row["id"]
        if key in index:
            raise ValueError("repeated evidence")
        if (row["mode"] != "captured" or row["basis"] != "explicit" or
                not model.parse_time(row["published"]) <= model.parse_time(row["observed"])
                <= model.parse_time(raw["recorded"]) < stop):
            raise ValueError("unwitnessed forum row")
        if row["origin"] != "community" or row["text"].strip() not in ("", row["title"]):
            mode = "untouched"
        elif desk_index._hold(row):
            mode = "review_local"
        else:
            mode = route(row["title"])
        index[key] = dict(route=mode, pointer=len(index)+1)
        if mode in {"untouched", "unresolved", "review_local", "signal"}:
            direct.append(key)
            continue
        title = desk_index._norm(row["title"])
        # Keep account-verification geography and distinct product names visible.
        # A broad pattern identifies possible tickets, never proves one shared outage.
        region = tuple(sorted(set(_REGION.findall(title.lower()))))
        if mode == "verification" and not region and re.search(
                r"\b(?:in|for|from|to)\s+(?:the\s+)?[A-Z][a-zA-Z]{2,}\b|"
                r"[（(]\+\d+|地区|国家|国家码|区号|国外|境外", title):
            direct.append(key)
            index[key]["keep_location"] = True
            continue
        reason = (row["desk"], urlsplit(row["url"]).hostname, row["family"], mode,
                  tuple(sorted(set(_CODE.findall(title)))), region)
        group[reason].append((model.parse_time(row["published"]), key, row["url"]))
    bundles = []
    for reason, entries in sorted(group.items()):
        members = sorted(entries)
        if len({v[2] for v in members}) < minimum:
            direct.extend(v[1] for v in members)
            continue
        first, last = members[0][1], members[-1][1]
        bundle = dict(group=len(bundles)+1, site=reason[1], reason=reason[3], codes=list(reason[4]),
                      regions=list(reason[5]), titles=len(members), threads=len({v[2] for v in members}),
                      since=members[0][0].isoformat(), until=members[-1][0].isoformat(),
                      examples=[index[first]["pointer"], index[last]["pointer"]])
        bundles.append(bundle)
        for _, key, _ in members:
            index[key]["group"] = bundle["group"]
    wire = dict(groups=bundles, single=sorted(index[k]["pointer"] for k in direct))
    kept = len(wire["single"]) + sum(g["titles"] for g in bundles)
    if kept != len(index):
        raise ValueError("unaccounted title")
    local = dict(version=1, cutoff=cutoff, minimum=minimum, audit=index,
                 counts=dict(Counter(v["route"] for v in index.values())),
                 input_digest=ledger.fingerprint(records), output_digest=ledger.fingerprint(wire))
    return wire, local


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--desk", required=True, choices=model.DESKS)
    p.add_argument("--cutoff", required=True)
    p.add_argument("--view", default="live", choices=("live", "asof"))
    p.add_argument("--hours", type=int, default=24)
    p.add_argument("--minimum", type=int, default=3)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    uri = a.db.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = ledger.window(db, a.desk, a.cutoff, hours=a.hours, view=a.view)
    result, audit = build(rows, a.cutoff, minimum=a.minimum)
    a.out.mkdir(exist_ok=False, parents=True, mode=0o700)
    files.save(a.out / "local.json", audit)
    files.save(a.out / "forum.json", result)
    print(ledger.compact(dict(candidates=len(rows), groups=len(result["groups"]), counts=audit["counts"])))


if __name__ == "__main__":
    main()
