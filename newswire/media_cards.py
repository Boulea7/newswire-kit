"""Collect leads from saved, dated IT Home cards without following affiliate links."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
import sqlite3

from . import files, ithome, ledger, model, recovery, retail_page


_FIELDS = ("mall-data", "card-name", "card-abstract", "price", "card-btn-deep")
_AMOUNT = re.compile(r"([1-9][0-9]{0,6})(?:\.([0-9]{1,2}))? *元")
_PROBLEM = re.compile(r"起售|起步|券后|到手价|会员|定金|首付|预售|秒杀|赠送|拼单|包邮|单买|尾款|最低|元|[¥￥]")
_ACCESSORY = re.compile(r"支架|散热器|扩展坞|转换器|水冷头|风扇套件|外接盒|转接线|\bbracket\b", re.I)
_SYSTEM = re.compile(r"笔记本|游戏本|整机|一体机|迷你主机|迷你电脑|掌机|笔电|\blaptop\b", re.I)
_INCOMPLETE = re.compile(r"准系统|无硬盘|无内存|无系统|不含硬盘|不带硬盘|\bbarebones?\b", re.I)


class _Cards(ithome._Page):
    """Only fields in the same validated top-level commerce link can be paired."""
    def __init__(self):
        super().__init__()
        self.entries = []
        self.fields = None
        self.stack = []

    def handle_starttag(self, tag, attrs):
        inside = self.target == "a"
        super().handle_starttag(tag, attrs)
        if not inside and self.target == "a":
            self.fields = {}
        elif inside:
            if tag == "img":
                return
            if tag != "span":
                raise ValueError("unexpected card markup")
            name = dict(attrs).get("class")
            field = name if name in _FIELDS else ""
            if field:
                if field in self.fields or any(self.stack):
                    raise ValueError("ambiguous card field")
                self.fields[field] = ""
            self.stack.append(field)

    def handle_data(self, data):
        super().handle_data(data)
        if self.target == "a" and data.strip():
            field = next((f for f in reversed(self.stack) if f), None)
            if not field:
                raise ValueError("unmapped card terms")
            self.fields[field] += data

    def handle_endtag(self, tag):
        if self.target == "a":
            if tag == "span" and self.stack:
                self.stack.pop()
            elif tag == "a" and not self.stack:
                if tuple(self.fields) != _FIELDS:
                    raise ValueError("incomplete or reordered card")
                self.entries.append([ithome._collapse(self.fields[f]) for f in _FIELDS])
                self.fields = None
            else:
                raise ValueError("unbalanced card markup")
        super().handle_endtag(tag)


def inspect(body, row, *, observed_at, available_at, cutoff):
    """Return reported card amounts only. Never infer identity or effective payment."""
    model.normalize(row)
    when = model.parse_time
    stop = when(cutoff)
    pub = when(row["published"])
    if (row["mode"] != "captured" or not pub <= when(row["observed"]) <= when(row["recorded"]) < stop
            or not pub <= when(observed_at) <= when(available_at) < stop):
        raise ValueError("late or unwitnessed card")
    evidence = ithome.parse(body, row)
    page = _Cards()
    page.feed(body.decode("utf-8-sig"))
    page.close()
    if (page.fields is not None or page.stack or page.commerce != evidence["commerce_omitted"]
            or len(page.entries) != page.commerce):
        raise ValueError("card coverage changed")
    result = []
    for n, (store, name, note, price, button) in enumerate(page.entries,1):
        if store!="京东" or button!="直达链接" or not 2 <= len(name) <= 240 or len(note)>240:
            raise ValueError("unexpected retailer or empty model")
        desc = ithome._visible((name+" "+note).strip())
        product = ("accessory" if _ACCESSORY.search(desc) else "partial_system" if _INCOMPLETE.search(desc)
                   else "system" if _SYSTEM.search(desc) else "unspecified")
        match = _AMOUNT.fullmatch(price)
        # Keep the product as a manual task, but discard amounts with unresolved conditions.
        held = not match or any(rule.search(desc) for rule in
                                (_PROBLEM,retail_page.TERM,retail_page.OUT,retail_page.WAIT,retail_page.ZERO))
        amount = None if held else int(match[1])*100 + int((match[2] or "").ljust(2,"0"))
        result.append(dict(id=ledger.fingerprint([evidence["raw_sha256"], n, row["id"]])[:20],
                           scope="reported_card", lead_id=row["id"], article=row["url"], card=n,
                           published=row["published"], observed_at=observed_at, available_at=available_at,
                           digest=evidence["raw_sha256"], platform="jd", name=name, option=note, hint=product,
                           review="conditions" if held else "identify_sku", reported_fen=amount,
                           shop=None, item_id=None, sku_id=None, stock="unknown", region=None,
                           delivered_total_fen=None, approved=False))
    return result


def build(rows, readings, cutoff):
    pool = {r["id"]:r for r in rows}
    if len(pool)!=len(rows):
        raise ValueError("duplicate evidence key")
    root = Path(readings)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("missing readings")
    receipts = [files.decode(s) for s in recovery._load(root/"receipts.ndjson").decode("utf-8-sig").splitlines()
                if s.strip()]
    audit, cards = {}, []
    for receipt in receipts:
        key = receipt["id"]
        if key not in pool or key in audit or pool[key]["url"] != receipt["url"]:
            raise ValueError("unknown, repeated or unbound receipt")
        if receipt["status"]!="ok":
            audit[key] = "not_available"
            continue
        if not re.fullmatch(r"[a-f0-9]{20}",key):
            raise ValueError("invalid evidence id")
        body = recovery._load(root/(key+".html"))
        if sha256(body).hexdigest()!=receipt["sha256"]:
            raise ValueError("changed article")
        try:
            entries = inspect(body,pool[key],observed_at=receipt["observed_at"],
                              available_at=receipt["available_at"],cutoff=cutoff)
        except (UnicodeError,RecursionError,ValueError):
            audit[key] = "held"
        else:
            cards.extend(entries)
            audit[key] = "card" if entries else "no_card"
    return cards, dict(counts=dict(Counter(audit.values())),articles=audit,cutoff=cutoff,
                       pool=ledger.fingerprint(rows),cards=ledger.fingerprint(cards))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("--cutoff",required=True)
    p.add_argument("--view",choices=("live","asof"),default="live")
    p.add_argument("--readings",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a = p.parse_args()
    with closing(sqlite3.connect(a.db.resolve(strict=True).as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = ledger.window(db,"hardware",a.cutoff,hours=168,view=a.view)
    cards, audit = build(rows,a.readings,a.cutoff)
    a.out.mkdir(mode=0o700,parents=True,exist_ok=False)
    files.save(a.out/"audit.json",audit)
    files.save_lines(a.out/"cards.ndjson",cards)
    print(ledger.compact(dict(audit["counts"],leads=len(cards))))


if __name__=="__main__":
    main()
