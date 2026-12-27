"""Offline, byte-bounded desk index, cross-day follow-ups and ID-based reading."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from datetime import timedelta
from pathlib import Path
import re
import sqlite3
import unicodedata

from . import ledger, model, worker
from .files import read, save
from .priority import grade
from .select import _candidate, _quality

BANDS = ("today", "previous", "tracking")
_SENSITIVE = re.compile(
    r"(?:/(?:users|home|volumes|private|tmp|var|etc|root)/|[a-z]:[\\/]|~/|"
    r"(?ai:\bcookie\b|\bbearer\b|(?:\b|[_-])(?:token|auth|session|sign(?:ature)?)\s*[:=])|"
    r"gh[pousr]_[a-z0-9]{20,}|sk-[a-z0-9_-]{20,}|[\w.+-]+@[\w.-]+\.[a-z]{2,})", re.I)
_CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
_LINK = re.compile(r"https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_?&=./:%#+~-]*")
_EXIT = re.compile(r"停售|停产|退出|断供|撤销|召回|停供|停更|停止支持|停止开发|"
                   r"\b(?:discontinu\w+|recall(?:ed|s)?|end of life|sunset|withdraw\w*)\b", re.I)
_QUOTES = re.compile(r"《([^《》]{8,180})》")
_MARKET = re.compile(
    r"价[格差]|到手|券|满减|单价|合约价|现货|未税|含税|二手|补贴|运费|"
    r"[$¥￥€£]|\d\s*(?:元|円|美元)|\b(?:price[sd]?|pricing|discount|msrp|tax|stock|usd|cny)\b", re.I)
_TURN = re.compile(
    r"停售|停产|量产|退出|减产|扩产|供货|分配|缺货|改款|下调|上调|涨幅|跌幅|调查|"
    r"预览|规范|采购|环比|同比|现货|合约|\b(?:preview|supply|survey|shortage|discontinu\w*)\b", re.I)
_PREFIX = re.compile(r"^(?:快讯|速报|breaking|news)\s*:\s*",re.I)
_GENERIC = re.compile(r"release notes|update|changelog|v?\d+(?:\.\d+){1,4}",re.I)
_REVIEW = ("sku", "capacity", "seller", "region", "stock", "currency", "tax", "shipping",
           "eligibility", "coupons", "time_window", "second_reading")
_FULLWIDTH_ASCII = {n: n - 0xFEE0 for n in range(0xFF01, 0xFF5F)}


def _norm(value):
    return " ".join(unicodedata.normalize("NFKC",value).split())


def _search(value):
    return "".join(c for c in _norm(value).casefold() if c.isalnum())


def _literal(value):
    # Fold ASCII width without NFKC turning 10⁶ into 106.
    return " ".join(unicodedata.normalize("NFC", value.translate(_FULLWIDTH_ASCII)).split())


def _title(row):
    # Keep case, decimal dots, Unicode units and negations for clustering.
    return _PREFIX.sub("",_literal(row["title"])).replace("正式发布","发布").rstrip("。!")


def _short(title):
    return len(_search(title)) < 6 or bool(_GENERIC.fullmatch(title))


def _hold(row):
    # Public secondary links can remain in the local evidence file. No body containing
    # a URL can supply an index hint. Reject private parameters and unsafe surrounding text.
    def checked(m):
        try:
            model.public_url(m[0])
        except ValueError:
            return m[0]
        return " "
    body=_LINK.sub(checked,row["text"])
    return any(worker._unsafe(t) or _SENSITIVE.search(_norm(t)) for t in (row["title"],body))


def _price(row):
    from .beats import offer
    text=_norm(row["title"]+" "+row["text"])
    return row["origin"]=="retail" or offer(text) or bool(_MARKET.search(text))


def _group(row):
    title=_title(row)
    body=_literal(row["text"])
    # Without explicit price conditions matching, never collapse independent price observations.
    if _price(row):
        return ("price",row["id"])
    if _short(title) or len(body)<12:
        return ("local",row["url"],title,body)
    return ("copy",title,body)


def _band(pub,stop):
    age=stop-model.parse_time(pub)
    if not timedelta(0)<age<=timedelta(days=7):
        raise ValueError("outside seven-day window")
    if age<=timedelta(days=1):
        return "today"
    return "previous" if age<=timedelta(days=2) else "tracking"


def _settings(desk, cutoff, view, today, previous, tracking, budget, watch, aired):
    if desk not in model.DESKS or view not in ledger.VIEWS:
        raise ValueError("invalid desk or view")
    model.parse_time(cutoff)
    if any(type(n) is not int or not 0<=n<=200 for n in (today,previous,tracking)):
        raise ValueError("each band limit must be 0–200")
    if type(budget) is not int or not 128<=budget<=100000:
        raise ValueError("budget must be 128–100000 bytes")
    if not isinstance(watch,(list,tuple)) or len(watch)>32 or any(
            not isinstance(w,str) or len(w)>64 or len(_search(w))<2 or worker._unsafe(w)
            or _SENSITIVE.search(_norm(w)) for w in watch):
        raise ValueError("expected up to 32 public search aliases of 2–64 characters")
    if not isinstance(aired,(list,tuple)) or len(aired)>1000 or any(
            not isinstance(k,str) or not re.fullmatch("[0-9a-f]{20}",k) for k in aired):
        raise ValueError("expected previously aired evidence IDs")
    return dict(desk=desk, cutoff=cutoff, view=view, today=today, previous=previous, tracking=tracking,
                budget=budget, watch=sorted(set(map(_search,watch))), aired=sorted(set(aired)))


def _groups(rows, config):
    stop=model.parse_time(config["cutoff"])
    buckets=defaultdict(list)
    titles=defaultdict(set)
    quoted=defaultdict(set)
    urls=defaultdict(set)
    audit={}
    for row in rows:
        key=row["id"]
        if key in audit or row["basis"]!="explicit" or row["desk"]!=config["desk"]:
            raise ValueError("invalid row in desk pool")
        model.normalize(row)
        band=_band(row["published"],stop)
        audit[key]=dict(band=band, published=row["published"], observed=row["observed"],
                        recorded=row["recorded"], channel=row["channel"], origin=row["origin"],
                        source=row["source"], family=row["family"], topic=row["topic"])
        if _hold(row):
            # A public feed may append a contact address. Do not forward any of that
            # body or splice text around it. Keep the original ID in the local ledger.
            body,n=_CONTACT.subn(" ",_norm(row["text"]))
            if (config.get("profile")!="beats" or not n or _hold(dict(row,text=body))
                    or _hold(dict(row,text=""))):
                audit[key]["status"]="withheld"
                continue
            audit[key]["contact_hidden"]=True
            row=dict(row,text="")
            group=("contact",key)
        else:
            group=_group(row)
        buckets[group].append(row)
        titles[_literal(row["title"])].add(group)
        urls[row["url"]].add(group)
        if band in ("today","previous"):
            for title in _QUOTES.findall(row["text"]):
                quoted[_literal(title)].add(key)
    links=defaultdict(set)
    for title,ids in quoted.items():
        if len(titles[title])==1:
            links[next(iter(titles[title]))].update(ids)
    queues=defaultdict(list)
    sent=set(config["aired"])
    for group,items in buckets.items():
        earliest=min(model.parse_time(r["published"]) for r in items)
        chosen=min(items,key=_quality)
        key=chosen["id"]
        band=_band(earliest.isoformat(),stop)
        ids=sorted(r["id"] for r in items)
        status="aired" if sent.intersection(ids) else "reserve"
        audit[key].update(status=status, lane=band, first_report=earliest.isoformat(),
                          related=[i for i in ids if i!=key], families=len({r["family"] for r in items}))
        for other in ids:
            if other!=key:
                audit[other].update(status="copy",leader=key)
        if status=="aired":
            continue
        flags=["contact_hidden"] if audit[key].get("contact_hidden") else []
        title=chosen["title"]
        body=chosen["text"]
        query=_search(title+" "+body)
        if any(term in query for term in config["watch"]):
            flags.append("watch")
            audit[key]["watch_hits"]=[t for t in config["watch"] if t in query]
        pivots={p for p in links[group].difference(ids) if model.parse_time(audit[p]["published"])>=earliest}
        if pivots:
            flags.append("linked")
            audit[key]["pivots"]=sorted(pivots)
        if any(len(urls[r["url"]])>1 for r in items):
            flags.append("version")
        if _price(chosen):
            flags.append("price")
        if not body:
            flags.append("title_only")
        if len(items)>1:
            flags.append("copies")
        if model.parse_time(chosen["published"])!=earliest:
            flags.append("repost")
        if any(model.parse_time(r["observed"])>=stop or model.parse_time(r["recorded"])>=stop
               or model.parse_time(r["observed"])<model.parse_time(r["published"])
               or r["mode"]=="backfill" for r in items):
            flags.append("replay")
        score=grade(chosen).points+4*bool(_TURN.search(title+" "+body[:240]))
        if _EXIT.search(title):
            score+=6
        audit[key].update(flags=flags,score=score)
        # Aliases and quotes retrieve a record, but never affect its publication band.
        order=("watch" not in flags,"linked" not in flags,-score,-earliest.timestamp(),key)
        queues[band].append((order,chosen))
    lanes={}
    for k,q in queues.items():
        if config.get("profile")=="beats":
            from .beats import order as mix
            lanes[k]=mix((r for _,r in q), audit)
            continue
        # Rotate equally actionable sources before spending another slot on a single family.
        prior=Counter()
        ranked=[]
        for (watch,linked,score,stamp,uid),r in sorted(q):
            exposure=prior[watch,linked,r["family"]]
            prior[watch,linked,r["family"]]+=1
            ranked.append(((watch,linked,score+min(8,exposure),stamp,uid),r))
        lanes[k]=deque(r for _,r in sorted(ranked))
    return audit,lanes


def _interleave(queues):
    while any(queues.values()):
        for lane in BANDS:
            if queues.get(lane):
                yield lane,queues[lane].popleft()


def build(db, *, desk, cutoff, view="live", today=20, previous=8, tracking=16,
          budget=6400, watch=(), aired=(), profile="standard", shortlist=None):
    cfg=_settings(desk,cutoff,view,today,previous,tracking,budget,watch,aired)
    if profile not in ("standard", "beats"):
        raise ValueError("unknown profile")
    if profile=="beats":
        cfg["profile"]=profile
    if shortlist is not None:
        if (profile!="beats" or not isinstance(shortlist,list) or not 1<=len(shortlist)<=120
                or not all(isinstance(key,str) for key in shortlist) or len(set(shortlist))!=len(shortlist)):
            raise ValueError("expected 1–120 different nominations")
        cfg["shortlist"]=shortlist
    rows=ledger.window(db,desk,cutoff,hours=168,view=view)
    audit,queues=_groups(rows,cfg)
    if shortlist is not None:
        if any(audit.get(key,{}).get("status")!="reserve" for key in shortlist):
            raise ValueError("nomination is not an eligible group leader")
        keep=set(shortlist)
        for lane in queues:
            for row in queues[lane]:
                if row["id"] not in keep:
                    audit[row["id"]]["status"]="not_nominated"
            queues[lane]=deque(r for r in queues[lane] if r["id"] in keep)
    batch=ledger.fingerprint([1,cfg,ledger.fingerprint(rows)])[:16]
    wire=dict(batch=batch,view=view,rows=[])
    size=len(ledger.compact(wire).encode())+1
    ids=[]
    filled=Counter()
    for lane,row in _interleave(queues):
        key=row["id"]
        rec=audit[key]
        if filled[lane]>=cfg[lane]:
            rec["status"]="lane_limit"
            continue
        number=len(ids)+1
        item=[number,lane,rec["flags"],row["title"]]
        want_hint=_short(_title(row)) or any(x in rec["flags"] for x in ("watch","version","price"))
        if want_hint and row["text"] and not worker._unsafe(row["text"]):
            hint=_candidate([row],False,daily=True)[1]["excerpt"]
            if hint:
                item.append(hint)
        extra=len(ledger.compact(item).encode())+int(bool(ids))
        if size+extra>budget:
            rec["status"]="byte_limit"
            continue
        size+=extra
        wire["rows"].append(item)
        rec.update(status="chosen",number=number)
        ids.append(key)
        filled[lane]+=1
    # Bind ordinal numbers to this exact ranking, even if scoring changes in a newer build.
    wire["batch"]=batch=ledger.fingerprint([batch,ids,wire["rows"]])[:16]
    info=dict(version=1,config=cfg,batch=batch,ids=ids,audit=audit,index_bytes=size,
              status=dict(Counter(r["status"]for r in audit.values())),filled=dict(filled),
              pool_digest=ledger.fingerprint(rows),
              missing_aired_ids=sorted(set(cfg["aired"]).difference(audit)))
    return info,wire


def write_index(db, out, **options):
    if out.exists() and any(out.iterdir()):
        raise ValueError("choose a new or empty index directory")
    info,wire=build(db,**options)
    save(out/"index.json",wire)
    save(out/"local.json",info)
    return {k:info[k]for k in ("batch","index_bytes","status","filled")}


def focus(db, folder, answer, out):
    """Recompute the dated pool and verify the handoff before exposing any text."""
    from .__main__ import write_packet

    local=read(folder/"local.json")
    if not isinstance(local,dict) or not isinstance(local.get("config"),dict):
        raise ValueError("expected a desk index")
    info,wire=build(db,**local["config"])
    if (ledger.compact(info)!=ledger.compact(local)
            or ledger.compact(wire)!=ledger.compact(read(folder/"index.json"))):
        raise ValueError("source pool or index changed, rebuild")
    if (not isinstance(answer,dict) or set(answer)!={"batch","pick"}
            or answer["batch"]!=info["batch"]):
        raise ValueError("wrong index batch")
    picks=answer["pick"]
    if (not isinstance(picks,list) or len(picks)>12
            or any(type(i)is not int or not 1<=i<=len(info["ids"]) for i in picks)
            or len(picks)!=len(set(picks))):
        raise ValueError("expected at most 12 different displayed row numbers")
    cfg=info["config"]
    keys=[info["ids"][i-1]for i in picks]
    rows=ledger.window(db,cfg["desk"],cfg["cutoff"],hours=168,view=cfg["view"])
    if ledger.fingerprint(rows)!=info["pool_digest"]:
        raise ValueError("changed evidence pool")
    by_id={r["id"]:r for r in rows}
    selected=[by_id[i]for i in keys]
    cards=[]
    notes={}
    for r in selected:
        key=r["id"]
        meta=info["audit"][key]
        group=[r]+[by_id[k]for k in meta["related"]]
        card=_candidate(group,False,daily=True)[1]
        if meta.get("contact_hidden") or worker._unsafe(r["text"]):
            card["excerpt"]=""
        cards.append(card)
        notes[key]=dict(meta,first_release_verified=False,auto_publish=False,
                        price_review=list(_REVIEW) if "price" in meta["flags"] else [])
    result=dict(cards=cards,diagnostics=dict(batch=info["batch"],review=notes))
    return write_packet(rows,result,desk=cfg["desk"],cutoff=cfg["cutoff"],view=cfg["view"],
                        hours=168,byte_budget=None,out=out,profile="desk_index",evidence=selected)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,prog="python -m newswire.desk_index")
    cmd=p.add_subparsers(required=True,dest="cmd")
    for name in ("build","focus"):
        sub=cmd.add_parser(name)
        sub.add_argument("--db",type=Path,required=True)
        sub.add_argument("--out",type=Path,required=True)
        if name=="build":
            sub.add_argument("--desk",choices=model.DESKS,required=True)
            sub.add_argument("--profile",choices=("standard","beats"),default="standard")
            sub.add_argument("--cutoff",required=True)
            sub.add_argument("--view",choices=ledger.VIEWS,default="live")
            for key,n in (("today",20),("previous",8),("tracking",16),("budget",6400)):
                sub.add_argument("--"+key,type=int,default=n)
            sub.add_argument("--watch",action="append",default=[],help="repeat with public product aliases")
            sub.add_argument("--aired",action="append",default=[],help="already aired evidence ID")
        else:
            sub.add_argument("--index",type=Path,required=True)
            sub.add_argument("--answer",type=Path,required=True)
    a=p.parse_args(argv)
    try:
        with ledger.connect(a.db)as db:
            db.execute("BEGIN")
            if a.cmd=="build":
                result=write_index(db,a.out,**{k:v for k,v in vars(a).items()if k not in ("cmd","db","out")})
            else:
                result=focus(db,a.index,read(a.answer),a.out)
        print(ledger.compact(result))
    except (OSError,sqlite3.Error,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        p.exit(2,"Invalid desk, changed pool, input or output. Check local files, limits and batch.\n")


if __name__=="__main__":
    main()
