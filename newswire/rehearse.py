"""离线演练选题、全文选段和终审。合成数据，模拟回答，不联网、不发布。"""

import argparse
from pathlib import Path
import sqlite3

from . import desk_index, files, ledger, paragraph_jobs, reading_bridge

SHORT = "合成样例·芦湾展示存储样机"
LONG = "合成样例·蕨谷公布内存样片测试"
BODIES = {
    SHORT: ["芦湾展示了容量为 512 GB 的固态硬盘样机。", "样机仅供实验室使用，尚未上市。"],
    LONG: [
        "蕨谷公布了首轮内存样片的台架测试结果。",
        "本轮测试用于排查新封装的散热问题。",
        "实验室去年开始搭建测试平台，最初只有两台独立台架。",
        "此次送测的四块样片来自同一批次，使用相同的封装材料。",
        "技术人员将进风温度保持在 25 摄氏度，并使用专用稳压电源。",
        "测试程序交替执行连续写入和随机读取，每分钟记录一次错误计数。",
        "四块样片均完成了 8 小时测试，期间未记录到读写错误。",
        "团队计划在下一轮扩大样本，并加入不同环境温度下的对照组。",
        "本次结果仅适用于上述台架条件，样片尚未通过整机认证。",
    ],
}
NOTICE = "合成数据 · 模拟选题与小模型回答 · 仅供复核，禁止发布"


def _sample(source, title, text):
    return dict(desk="hardware", topic="storage", source=source, family=source, origin="primary",
                url=f"https://{source}.example/trial", title=title, text=text, basis="explicit",
                published="2026-01-02T13:00:00Z", observed="2026-01-02T13:01:00Z", mode="captured")


def _originals(evidence):
    originals, matches = [], []
    for row in evidence:
        body = BODIES[row["title"]]
        original = dict(evidence_id=row["id"], title=row["title"], source=row["source"],
                        url=row["url"], published=row["published"], complete=True,
                        observed_at="2026-01-02T13:02:00Z", available_at="2026-01-02T13:03:00Z",
                        paragraphs=body, body_sha256=ledger.fingerprint(body))
        originals.append(original)
        if row["title"] == LONG:
            # Only this fictional excerpt has a simulated manual check.
            matches.append(dict(evidence_id=row["id"], original_id=reading_bridge.original_id(original),
                                title=LONG, url=row["url"], checked=True, checked_at="2026-01-02T13:04:00Z"))
    return originals, matches


def _mock_reply(job):
    choices = {SHORT: dict(core=[1], mechanism=[], limit=[2]),
               LONG: dict(core=[7], mechanism=[5, 6], limit=[9])}
    docs = files.decode(job["messages"][1]["content"])["documents"]
    return dict(batch=job["batch"], items=[dict(id=d["id"], **choices[d["title"]]) for d in docs])


def _cards(packet):
    lines = ["# 终审稿卡", "", f"> {NOTICE}", "", f"档案回放，截稿时间 {packet['cutoff']}"]
    for doc, title, binding in zip(packet["documents"], BODIES, ("exact", "separate"), strict=True):
        limit = len(BODIES[title])
        if (doc["title"] != title or doc["binding"] != binding or doc["selection"]["limit"] != [limit]
                or {"n": limit, "text": BODIES[title][-1]} not in doc["paragraphs"]):
            raise ValueError("稿件顺序、原稿绑定或末段限制核验失败")
        lines.extend(["", f"## {title}", "", f"{doc['url']} · {doc['metadata']['published']} · {binding}",
                      "", f"证据编号 `{doc['evidence_id']}`", ""])
        roles = {n: label for key, label in (("core", "核心"), ("mechanism", "过程"), ("limit", "限制"))
                 for n in doc["selection"][key]}
        for p in doc["paragraphs"]:
            lines.append(f"- **第 {p['n']} 段 · {roles.get(p['n'], '导语')}** {p['text']}")
        missing = "、".join(map(str, doc["missing_context"])) or "无"
        lines.extend(["", f"未展开段号（按证据编号查 [完整原稿](originals.json)） {missing}"])
    return "\n".join(lines) + "\n"


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    history = out / "synthetic.ndjson"
    files.save_lines(history, [_sample("reed", SHORT, " ".join(BODIES[SHORT])),
                               _sample("fern", LONG, BODIES[LONG][0]),
                               _sample("dune", "合成样例·砂台展示墨水屏", "屏幕两面可独立刷新。")])
    index, focus = out / "index", out / "focus"
    with ledger.connect(out / "news.sqlite3", create=True) as db:
        imported = ledger.archive(history, db)
        desk_index.write_index(db, index, desk="hardware", cutoff="2026-01-03T00:00:00Z", view="archive")
        board = files.read(index / "index.json")
        numbers = {r[3]: r[0] for r in board["rows"]}
        if not BODIES.keys() <= numbers.keys():
            raise ValueError("演练选题缺失")
        picks = dict(batch=board["batch"], pick=[numbers[t] for t in BODIES])
        files.save(out / "mock-picks.json", picks)
        desk_index.focus(db, index, picks, focus)
        originals, matches = _originals(files.lines(focus / "evidence.ndjson"))
        files.save(out / "originals.json", originals)
        files.save(out / "mock-matches.json", matches)
        source = reading_bridge.bind(db, index, focus, originals, matches=matches)
    jobs = paragraph_jobs.prepare(source)
    files.save(out / "jobs.json", jobs)
    answers = [_mock_reply(job) for job in jobs]
    files.save(out / "mock-answers.json", answers)
    packet = reading_bridge.verify(source, jobs, answers, lead=True)
    if not packet["review_only"] or packet["view"] != "archive":
        raise ValueError("需要仅供复核的档案回放")
    cards = _cards(packet)
    files.save(out / "review.json", packet)
    files.write_text(out / "review.md", cards)
    return (f"{NOTICE} | 导入 {imported['rows']} → 索引 {len(numbers)} → 选中 {len(source)}"
            f" → 选段 {len(jobs)} 批 → 核验 {len(packet['documents'])} 篇（含末段限制） | {out / 'review.md'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="全新输出目录，已存在则拒绝")
    args = parser.parse_args(argv)
    try:
        print(run(args.out))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
