"""A thin CLI over replayable collection, triage, private price checks and feeds."""
from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
import sqlite3
import sys

from . import collect, ledger, model, publish, retail, select, source_manifest, witness, worker
from .files import lines, read, save, save_lines


def parser():
    root = ArgumentParser(prog="newswire", description=__doc__)
    sub = root.add_subparsers(dest="cmd", required=True)

    def command(name, about, *, db=False, output=False, input_file=False, until=False):
        p = sub.add_parser(name, help=about)
        if db:
            p.add_argument("--db", type=Path, default=Path("run/news.sqlite3"))
        if input_file:
            p.add_argument("file", type=Path)
        if until:
            p.add_argument("--cutoff", required=True, help="exclusive timestamp with UTC offset")
        if output:
            p.add_argument("--out", type=Path, required=True)
        return p

    for cmd, help_text in [
        ("sources", "validate and count supplied registries offline"),
        ("manifest", "build a source clock and collection receipt manifest"),
        ("collect", "fetch from these approved public registries"),
        ("health", "summarize latest local receipts"),
    ]:
        p = command(cmd, help_text, db=cmd != "sources")
        p.add_argument("registries", nargs="+", type=Path)
        p.add_argument("--desk", choices=model.DESKS)
        p.add_argument("--source", action="append", help="restrict to an ID, repeat for more")
        p.add_argument("--out", type=Path)
        if cmd == "manifest":
            p.add_argument("--cutoff", required=True)
            p.add_argument("--observed-at", required=True)
            p.add_argument("--receipts", type=Path)
        if cmd == "collect":
            p.add_argument("--interval", type=float, default=3)
            p.add_argument("--timeout", type=float, default=14)
    command("import", "add an archive (NDJSON), never counted as a live fetch", db=True, input_file=True)
    p = command("skim", "build a small, numbered title index", db=True, until=True, output=True)
    p.add_argument("--desk", choices=model.DESKS, required=True)
    p.add_argument("--view", choices=ledger.VIEWS, default="live")
    p.add_argument("--hours", type=int, default=48)
    p.add_argument("--limit", type=int, default=120)
    p.add_argument("--picks", type=int, default=18)
    p = command("focus", "open chosen numbers against an unchanged shortlist", db=True, output=True)
    p.add_argument("source", type=Path)
    p.add_argument("--answer",type=Path,required=True)
    for cmd in ("pack", "show"):
        p = command(cmd, "build a compact story packet" if cmd=="pack" else "retrieve selected evidence",
                    db=True, until=True)
        p.add_argument("--view", choices=ledger.VIEWS, default="live")
        if cmd=="pack":
            p.add_argument("--desk", choices=model.DESKS, required=True)
            p.add_argument("--hours", type=int, default=48)
            p.add_argument("--limit", type=int, default=18)
            p.add_argument("--bytes", type=int, default=8200)
            p.add_argument("--profile",choices=("rotate","daily","focus"),default="daily")
            p.add_argument("--out", type=Path, required=True, help="packet directory")
        else:
            p.add_argument("ids", nargs="+")
            p.add_argument("--out", type=Path)
    p = command("work", "extract or verify one batch, offline by default", output=True, input_file=True)
    engines = p.add_mutually_exclusive_group()
    engines.add_argument("--answer", type=Path, help="verify a worker response instead of extracting")
    engines.add_argument("--send-deepseek", action="store_true",
                         help="explicitly approve sending this one batch and incurring API charges")
    command("publish", "export approved public entries to local files", output=True, input_file=True)
    p = command("serve", "serve exported feeds over loopback only")
    p.add_argument("directory", type=Path)
    p.add_argument("--port", type=int, default=8876)
    for name, about in (("alerts", "triage authorized notices into a private inspection queue"),
                        ("panel", "rotate a fixed watchlist independently of promotions")):
        p = command(name, about, output=True, input_file=True, until=True)
        p.add_argument("--watchlist", required=True, type=Path)
        p.add_argument("--limit", type=int, default=30)
        p.add_argument("--hours", type=int, default=24)
        if name == "panel":
            p.add_argument("--reserve", type=int, default=10)
    p = command("exchange", "import authorized CSV as unapproved private candidates", output=True, input_file=True)
    p.add_argument("--columns", required=True, type=Path)
    p.add_argument("--watchlist", required=True, type=Path)
    for cmd, about in [("retail", "audit paired CNY observations"), ("reconcile", "match reviewed SKU offers"),
                       ("board", "compare latest eligible domestic offers within a fixed watchlist")]:
        p = command(cmd, about, output=True, input_file=True, until=True)
        p.add_argument("--historical", action="store_true")
        if cmd != "retail":
            p.add_argument("--watchlist", type=Path, required=True)
            p.add_argument("--reviews", type=Path, required=True)
        if cmd == "board":
            p.add_argument("--hours", type=int, default=24)
            p.add_argument("--observed-before", help="historical price window end, exclusive; cutoff still limits reviews")
    return root


def _sources(args):
    sources = collect.registry(args.registries)
    filtered = [s for s in sources if (not args.desk or s["desk"] == args.desk)
                and (not args.source or s["id"] in args.source)]
    if not filtered or set(args.source or []) - {s["id"] for s in filtered}:
        raise ValueError("no matching source or unknown ID")
    if args.cmd == "sources":
        return {"count":len(filtered), "sources":filtered}
    with ledger.connect(args.db, create=args.cmd=="collect") as db:
        if args.cmd == "health":
            return ledger.health(db,filtered)
        if not 1 <= args.timeout <= 120:
            raise ValueError("timeout must be between 1 and 120 seconds")
        return list(collect.collect(db, filtered, timeout=args.timeout, interval=args.interval))


def pack(db, *, desk, cutoff, hours, view, limit, byte_budget, out, profile="daily"):
    pool = ledger.window(db, desk, cutoff, hours=hours, view=view)
    selected = select.select(pool, limit=limit, byte_budget=byte_budget,profile=profile)
    return write_packet(pool,selected,desk=desk,cutoff=cutoff,hours=hours,view=view,
                        byte_budget=byte_budget,out=out,profile=profile)


def write_packet(pool,selected,*,desk,cutoff,hours,view,byte_budget,out,profile,evidence=None):
    cards = selected["cards"]
    batches = worker.jobs(cards)
    entries = {}
    for n, job in enumerate(batches, 1):
        name = f"job-{n:03d}.json"
        entries[name] = ledger.fingerprint(job)
    manifest = dict(version=2, profile=profile,desk=desk, cutoff=cutoff, hours=hours, view=view,
                    observed_pool=len(pool), kept=len(cards), jobs=entries,
                    card_bytes=len(ledger.compact(cards).encode()),
                    job_bytes=sum(len(ledger.compact(job).encode()) for job in batches),
                    input_bytes=len(ledger.compact(pool).encode()), budget=byte_budget,
                    cards_digest=ledger.fingerprint(cards),
                    history_contains_late_material=view in ("archive","history"),
                    require_local_receipt=view in ("live","asof"), pool_digest=ledger.fingerprint(pool))
    if out.exists() and any(out.iterdir()):
        raise ValueError("choose a new or empty packet directory to avoid stale files")
    if evidence is not None:
        save_lines(out/"evidence.ndjson", evidence)
        manifest.update(batch=selected["diagnostics"]["batch"],evidence_digest=ledger.fingerprint(evidence))
    if profile == "focus":
        reserve = selected["diagnostics"]["reserve"]
        manifest.update(reserve_count=len(reserve), reserve_digest=ledger.fingerprint(reserve),
                        reserve_bytes=len(ledger.compact(reserve).encode()))
        save(out/"reserve.json", reserve)
    save(out/"cards.json", cards)
    save(out/"checks.json", selected["diagnostics"])
    for name, job in zip(entries, batches):
        save(out/name, job)
    save(out/"manifest.json", manifest)
    return manifest


def run(a):
    if a.cmd == "manifest":
        sources = collect.registry(a.registries)
        receipts = source_manifest.load_receipts(a.receipts) if a.receipts else []
        result = source_manifest.build(sources, cutoff=a.cutoff, observed_at=a.observed_at, receipts=receipts)
        if a.out:
            save(a.out, result)
            return {"out": str(a.out), "sources": len(result["sources"]), "failures": len(result["failures"])}
        return result
    if a.cmd in ("collect", "sources", "health"):
        result = _sources(a)
    elif a.cmd == "import":
        with ledger.connect(a.db, create=True) as db:
            return ledger.archive(a.file, db)
    elif a.cmd in ("skim","focus"):
        from . import skim
        with ledger.connect(a.db) as db:
            if a.cmd=="skim":
                return skim.create(db,desk=a.desk,cutoff=a.cutoff,hours=a.hours,view=a.view,
                                   limit=a.limit,picks=a.picks,out=a.out)
            info,pool,selected,evidence=skim.resolve(db,a.source,a.answer)
            return write_packet(pool,selected,desk=info["desk"],cutoff=info["cutoff"],hours=info["hours"],
                                view=info["view"],byte_budget=None,out=a.out,profile="skim",evidence=evidence)
    elif a.cmd in ("pack","show"):
        with ledger.connect(a.db) as db:
            if a.cmd == "pack":
                return pack(db,desk=a.desk,cutoff=a.cutoff,hours=a.hours,view=a.view,limit=a.limit,
                            byte_budget=a.bytes,out=a.out,profile=a.profile)
            result = ledger.records(db,a.ids,view=a.view,cutoff=a.cutoff)
    elif a.cmd == "work":
        job = read(a.file)
        if a.answer:
            response = read(a.answer)
            if not isinstance(response,dict) or response.keys() != {"items"}:
                raise ValueError("expected an object with items")
            items = worker.verify(job, response["items"])
        elif a.send_deepseek:
            items = worker.deepseek(job,consent=True)
        else:
            items = worker.extract(job)
        result = dict(items=items)
    elif a.cmd == "publish":
        return publish.export(lines(a.file),a.out)
    elif a.cmd == "serve":
        publish.serve(a.directory,port=a.port)
        return
    elif a.cmd in ("alerts","panel"):
        if a.out.exists() and any(a.out.iterdir()):
            raise ValueError("choose a new or empty queue directory")
        params = dict(notices=lines(a.file), watchlist=lines(a.watchlist), cutoff=a.cutoff,
                      hours=a.hours, limit=a.limit)
        if a.cmd == "alerts":
            from .alerts import plan
            data = plan(**params)
        else:
            from .panel import plan
            data = plan(**params, reserve=a.reserve)
        save_lines(a.out/"watchlist.ndjson",data.pop("queue"))
        save(a.out/"plan.json",data)
        return data["counts"]
    elif a.cmd == "exchange":
        from .exchange import convert
        if a.out.exists() and any(a.out.iterdir()):
            raise ValueError("select an empty directory for the new intake")
        data = convert(a.file, read(a.columns), lines(a.watchlist))
        save_lines(a.out/"witnesses.ndjson",data.pop("witnesses"))
        save_lines(a.out/"pending.ndjson",data.pop("pending"))
        save(a.out/"report.json",data)
        return data["counts"]
    elif a.cmd == "retail":
        result = retail.audit(lines(a.file),cutoff=a.cutoff,live=not a.historical)
    elif a.cmd in ("board","reconcile"):
        args = (lines(a.file),lines(a.reviews),lines(a.watchlist))
        opts = dict(cutoff=a.cutoff,live=not a.historical)
        if a.cmd == "board":
            result = witness.board(*args,hours=a.hours,observed_before=a.observed_before,**opts)
        else:
            result = witness.reconcile(*args,**opts)
    else:
        raise ValueError("unknown command")
    if a.out:
        save(a.out,result)
        return {"out":str(a.out), **{k:result[k] for k in ("counts","status","practice") if k in result}} if isinstance(
            result,dict) else {"out":str(a.out),"records":len(result)}
    return result


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    try:
        result = run(args)
        if result is not None:
            print(ledger.compact(result))
    except (OSError, ValueError, RecursionError, sqlite3.Error) as exc:
        print(f"newswire: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

