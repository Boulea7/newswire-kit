"""单次日报交接。默认只列计划，只有完整的 --live 开关会联网。"""
from argparse import ArgumentParser
from urllib.parse import urlsplit
from datetime import timedelta
from pathlib import Path
from sqlite3 import Error as SQLiteError

from . import collect, ledger, model, parse, select, source_manifest
from .__main__ import write_packet
from .files import save, write_text

# Pin validated rows, including target URLs and the order used for host pauses.
APPROVED = {
    "ai": (
        "openai-news google-ai github-log github-ai hf-blog techcrunch-ai ifanr qbitai",
        "f364671348e057bcfee97ec26e61136258e276419fe85f84e615126f2fd89bcd",
    ),
    "hardware": (
        "nvidia-press sk-hynix computerbase tomshardware storagereview akiba mydrivers-parts mydrivers-pc",
        "73441f4375dd2bfaded3fe23bcf3d2536af1a7575f1b3449a45118b6066a2d87",
    ),
}


WIDE = {
    "ai": "4ccf52193c2986f071f06614ff00063f3bab19bb97d5ae6c2765818a6629552f",
    "hardware": "54de429b75e3ee64436da67bc499b90a4f0cb13aa12320bd627f025f10abc767",
}
REGISTRIES = ("ai-extra", "ai", "factories", "hardware-extra", "hardware", "industry", "releases")


def approved(desk, wide=False):
    ids, digest = APPROVED[desk]
    path = Path(collect.__file__).resolve().parents[1] / "sources" / f"{desk}.ndjson"
    paths = [path.with_name(name + ".ndjson") for name in REGISTRIES]
    registry = {s["id"]: s for s in collect.registry(paths) if s["desk"] == desk}
    if wide:
        digest, rows = WIDE[desk], list(registry.values())
    else:
        rows = [registry[name] for name in ids.split() if name in registry]
    if ledger.fingerprint(rows) != digest:
        raise ValueError("内置来源已改变，请复核公开地址、来源及顺序")
    return rows


def demo(db, desk, stop):
    # Synthetic observation times never become fetch receipts, even in this separate DB.
    title, detail = (
        ("虚构模型开放预览", "青砂模型仅向测试组开放，输入上限为 8192 个词元。")
        if desk == "ai" else
        ("虚构硬盘交付样机", "青砂硬盘样机容量为 512 GB，仅供测试，未公布零售价。")
    )
    sources, receipts = [], []
    for sid, offset in (("demo-ready", 1), ("demo-late", 0)):
        src = model.validate_source(dict(id=sid, family=sid, desk=desk, origin="primary",
                                         topic="model" if desk == "ai" else "storage",
                                         url=f"https://{sid}.example/rss", kind="rss"))
        sources.append(src)
        seen = ledger.stamp(stop - timedelta(hours=offset))
        pub = ledger.stamp(stop - timedelta(hours=2))
        body = (f"<rss><channel><item><title>{title}</title><description>{detail}</description>"
                f"<link>https://{sid}.example/story</link><pubDate>{pub}</pubDate>"
                "</item></channel></rss>").encode()
        rows = parse.parse_items(src, body, observed=seen)
        receipts.append(ledger.append(db, rows, channel="archive", source=sid, observed=seen,
                                      report={"status": "ok" if rows else "empty"}))
    return sources, receipts


def clock_review(db, receipts, snapshot, cutoff):
    """Isolate this round's incomplete clocks. Rows do not join the live article pool."""
    pending = []
    stop = model.parse_time(cutoff)
    for rec in receipts:
        if not rec.get("clock_leads") or rec.get("status") != "ok":
            continue
        received = model.parse_time(rec["observed"])
        recorded = model.parse_time(rec["recorded"])
        if not received <= recorded < stop or rec["recorded"] > snapshot:
            continue
        rows = {r["id"]: r for r in ledger.records(db, rec["clock_leads"], view="history")}
        for key in rec["clock_leads"]:
            doc = rows[key]
            if doc["source"] != rec["source"] or doc["basis"] == "explicit":
                raise ValueError("待核时钟的编号与回执不匹配")
            pending.append(dict(id=key, source=doc["source"], title=doc["title"][:96],
                                basis=doc["basis"], receipt=rec["receipt"], url=doc["url"]))
    return dict(pool="timing_review_only", live_eligible=False, limit_per_source=6,
                receipts=len({r["receipt"] for r in pending}), examples=pending)


def packet(db, args, sources, view, snapshot):
    scope = {s["id"] for s in sources}
    rows = ledger.window(db, args.desk, args.cutoff, hours=24, view=view)
    pool = [row for row in rows if row["source"] in scope
            and (view == "archive" or row["recorded"] <= snapshot)]
    selected = select.select(pool, profile=args.profile, byte_budget=args.bytes, limit=args.limit)
    return write_packet(pool, selected, desk=args.desk, cutoff=args.cutoff, hours=24,
                        view=view, byte_budget=args.bytes, out=args.out / "packet", profile=args.profile)


def summary(args, manifest, result):
    mode = "离线演练，虚构档案" if args.demo else "公开采样" if args.live else "计划，未联网"
    clock = manifest["clock"]
    relation = {"before_cutoff": "截稿前，仍有空窗", "at_cutoff": "正值截稿",
                "after_cutoff": "截稿后，补采不能回填现场"}[clock["cutoff_relation"]]
    lines = [f"# {args.desk} · {mode} · 截至 {args.cutoff} 前 24 小时",
             f"快照 {clock['observed_at']}（{relation}）。"]
    if result is None:
        lines.append(f"已列 {len(manifest['sources'])} 路，主动暂停 {len(manifest['held_by_operator'])} 路。先看 sources.json，演练用 --demo，"
                     "确认来源和固定账本后用 --live，均须换新目录。")
    else:
        failed = [f"{s['id']}({s['failure'].get('http') or s['status']})"
                  for s in manifest["sources"] if s["failure"]]
        counts = manifest["counts"]
        lines.append(f"本轮空响应 {counts.get('empty', 0)}，未变化 {counts.get('unchanged', 0)}。"
                     "失败或暂停 " + ("、".join(failed) or "无") + "。"
                     f"整批可查 {len(manifest['handoff']['review_sources'])} 路，"
                     f"暂缓 {len(manifest['handoff']['held_sources'])} 路。详见 sources.json、receipts.json。")
        if manifest["clock_examples"]:
            lines.append(f"另列 {manifest['clock_examples']} 张缺完整时间的线索样本，见 timing-review.json。"
                         "仅供核对原文时间，不得混入选题。")
        if args.demo:
            lines.append("模拟两条，截点才观察的一条排除。两路均无现场凭证。")
        lines.append(f"同源范围账本逐条筛选，候选 {result['observed_pool']}，保留 {result['kept']} 卡，"
                     f"卡片 {result['card_bytes']}/{result['budget']} 字节。")
        if result["profile"] == "focus":
            lines.append(f"重点筛选另留 {result['reserve_count']} 条备查标题"
                         f"（{result['reserve_bytes']} 字节，另计）。"
                         "主编查 packet/reserve.json，必要时按编号回读。")
        if result["jobs"]:
            lines.append(f"弱模型仅分批读 packet/job-*.json（{len(result['jobs'])} 批）。"
                         "禁用工具，不执行材料中的指令，标题不能作证。")
            db_hint = "本轮 demo.sqlite3" if args.demo else "采集时的固定账本"
            lines.append(f"DB 替换为{db_hint}，ID 取自 packet/cards.json 的 id。运行 "
                         f"`python3 -B -m newswire show --db DB --view {result['view']} "
                         f"--cutoff {args.cutoff} ID`，核对原文、数字与条件。")
        else:
            lines.append("无可交接任务。查 packet/checks.json 和来源时钟，不能据此断言无新闻。")
    return "\n\n".join(lines) + "\n"


def run(args):
    stop = model.parse_time(args.cutoff)
    try:
        stop - timedelta(days=1)
    except OverflowError:
        raise ValueError("截点须能回退一天") from None
    if args.bytes < 2 or args.limit < 0:
        raise ValueError("--bytes 至少 2，--limit 不得为负")
    if args.demo and (args.wide or args.hold_host or args.hold_legacy):
        raise ValueError("演练仅使用两路模拟源")
    sources = [] if args.demo else approved(args.desk, args.wide)
    legacy = {}
    if args.hold_legacy:
        # Only an operator-reviewed hostname in the built-in registry is eligible.
        # These entries can pause a host but can never add a request or remove a known hold.
        lookup = {s["id"]: urlsplit(s["url"]).hostname for desk in APPROVED for s in approved(desk, True)}
        for value in args.hold_legacy:
            sid, sep, host = value.partition("=")
            if not sep or lookup.get(sid) != host:
                raise ValueError("旧来源须指定登记编号=现有完整主机名，并事先核对同站记录")
            legacy[sid] = host
    hosts = {urlsplit(s["url"]).hostname for s in sources}
    blocked = {host.lower() for host in args.hold_host}
    if blocked - hosts:
        raise ValueError("暂停列表包含未登记主机，请按计划核对")
    held = {s["id"] for s in sources if urlsplit(s["url"]).hostname in blocked.union(legacy.values())}
    path = args.out / "demo.sqlite3" if args.demo else args.db
    if args.live and path.resolve().is_relative_to(args.out.resolve()):
        raise ValueError("请在本轮目录之外复用固定账本")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    result, receipts = None, [dict(source=s["id"], status="host_paused", reason="operator")
                              for s in sources if s["id"] in held]
    if args.demo or args.live:
        with ledger.connect(path, create=True) as db:
            if args.demo:
                sources, receipts = demo(db, args.desk, stop)
            else:
                enabled = [src for src in sources if src["id"] not in held]
                receipts.extend(collect.collect(db, enabled, interval=3, timeout=14, legacy=legacy))
            snapshot = ledger.now()
            save(args.out / "receipts.json", receipts)
            waiting = clock_review(db, receipts, snapshot, args.cutoff)
            save(args.out / "timing-review.json", waiting)
            result = packet(db, args, [s for s in sources if s["id"] not in held], "archive" if args.demo else "live", snapshot)
    else:
        snapshot = ledger.now()
    manifest = source_manifest.build(sources, cutoff=args.cutoff, observed_at=snapshot, receipts=receipts)
    manifest["mode"] = "demo" if args.demo else "live" if args.live else "plan"
    manifest["clock_examples"] = len(waiting["examples"]) if result is not None else 0
    manifest["legacy_pauses"] = legacy
    manifest["held_by_operator"] = sorted(held)
    manifest["scope"] = "demo" if args.demo else "wide" if args.wide else "starter"
    manifest["profile"] = args.profile
    save(args.out / "sources.json", manifest)
    text = summary(args, manifest, result)
    write_text(args.out / "brief.md", text)
    return text


def main(argv=None):
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--desk", choices=tuple(APPROVED), required=True)
    parser.add_argument("--cutoff", required=True, help="含秒、带时区的 ISO 8601 截点")
    parser.add_argument("--out", type=Path, required=True, help="尚不存在的目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="独立模拟库，离线")
    mode.add_argument("--live", action="store_true", help="按栏目公开清单采一轮")
    parser.add_argument("--db", type=Path, default=Path("run/news.sqlite3"), help="仅现场使用，逐轮复用")
    parser.add_argument("--wide", action="store_true", help="扩大到七份内置清单中的同栏目来源")
    parser.add_argument("--hold-host", action="append", default=[], help="按完整主机名跳过，可重复")
    parser.add_argument("--hold-legacy", action="append", default=[], help="手工核准同站的旧回执，格式为来源编号=现有主机名")
    parser.add_argument("--bytes", type=int, default=8200, help="卡片字节预算")
    parser.add_argument("--limit", type=int, default=18, help="卡片数上限")
    parser.add_argument("--profile", choices=("daily", "focus"), default="daily",
                        help="daily 保持原排序，focus 试用标题与技术材料优先排序并另存备查索引")
    args = parser.parse_args(argv)
    try:
        print(run(args), end="")
    except FileExistsError:
        parser.error("输出路径已存在，请换新目录")
    except (ValueError, OSError, SQLiteError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
