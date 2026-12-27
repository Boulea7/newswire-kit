# 全文选段与原文复核

本地程序只编排阅读任务和核对段号。把每篇的全部编号段落给低成本读者，强模型看到选中的原文、原始顺序和未展开的段号。两步都不自动连接模型、打开链接、入库或发布。适用于已检查过的公开文章。需要 Python 3.11 以上。

## 离线演练

在项目根目录执行。下文是虚构的硬件试点。用手工答案模拟一次回复，检查末尾的限制是否随核心段一起返回。

```sh
d=$(mktemp -d)
cat > "$d/source.json" <<'JSON'
{
  "title":"样例厂向两家客户交付测试板",
  "url":"https://factory.example/trial",
  "published":"2026-01-02T08:00:00Z",
  "paragraphs":[
    "样例厂宣布完成首轮测试。",
    "该项目于去年立项。",
    "同日展出的另一款产品没有公布规格。",
    "实验室称，两家客户各收到 8 块推理测试板。",
    "由于封装线尚在调试，首批采用旧版封装。",
    "测试板只供兼容性验证，量产交期尚未确定。"
  ]
}
JSON
python3 -B -m newswire.paragraph_jobs prepare "$d/source.json" > "$d/jobs.json"
python3 -B - "$d/jobs.json" > "$d/answers.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    job, = json.load(f)
doc, = json.loads(job["messages"][1]["content"])["documents"]
item = {"id": doc["id"], "core": [4], "mechanism": [5], "limit": [6]}
print(json.dumps([{"batch": job["batch"], "items": [item]}]))
PY
python3 -B -m newswire.paragraph_jobs verify "$d/source.json" "$d/jobs.json" "$d/answers.json" \
  --lead > "$d/packet.json"
python3 -B -m json.tool --no-ensure-ascii "$d/packet.json"
```

应看到第 1、2、4、5、6 段和 `missing_context: [3]`。去掉 `--lead` 只回填 4、5、6。原稿保存在本地，模型没有机会改写引文。试板数量不能当作量产出货量。

## 输入与配置

- `source.json` 可为单篇或数组。每篇需标题 `title` 和 `paragraphs` 字符串数组，也可用 `text` 按非空行拆分。可带公开 HTTPS `url`。无链接时复核包显示 null，需另查出处。拒绝重复稿件。只提供部分原稿时工具无法认出缺失的段落。
- 普通稿可附 `body_sha256`。生成任务和核验回复时都会比对该值。用 `ledger.fingerprint(段落字符串数组)` 计算，保留段内和首尾空格。使用 `text` 时先按非空行拆成数组。网页原始字节的摘要另存为 `raw_hash`。
- 接受 [原稿定位](field-origin.md) 的 `rank --all` 完整结果。校验段序、每段哈希和必填的正文哈希。过滤过的正文、乱序和缺段必须回源。当天稿仍应在上游执行时间与来源检查。
- 接受 [行业报告](industry-reports.md) 的完整 `replay()` 返回值或其中带 `cards` 数组的单篇。保留章节、原行号和 `card_id`。CLI 的预览和 `--open` 个别片段无法替代全文。下例只读已有本地批次，先设置 `batch` 和含时区的 `cutoff`。

```sh
python3 -B - "$batch" "$cutoff" > "$d/reports.json" <<'PY'
import json, sys
from pathlib import Path
from newswire.industry_reports import replay
from newswire.model import parse_time
print(json.dumps(replay(Path(sys.argv[1]), parse_time(sys.argv[2])), ensure_ascii=False))
PY
python3 -B -m newswire.paragraph_jobs prepare "$d/reports.json" > "$d/report-jobs.json"
```

- `prepare` 和 `verify` 使用相同的 `--max-bytes`，默认 48000，上限 4000000。按每个完整 job 的紧凑 UTF-8 JSON 计量，包含提示、转义和批号。每批至多 12 篇。单篇不能装下时整次失败，须人工通读，或确认上下文足够后提高预算重跑。每个 CLI 文件最多 16 MB。字节数不能保证实际 token 数，需另留回复空间。
- 输入只用审核过的公开文本。程序只挑标题、段号、章节和段落给读者，另加哈希标识。对常见链接、登录墙、敏感字样和注入模式整批拒绝，可能误判或漏判。不要提供私人数据或凭据。行业报告只覆盖解析器保留的段落，仍需在原始 replay 中检查 `errors` 和 `omissions`。

## 用真实读者替换模拟回复

1. 保留原始 source 和 jobs。每批启用独立空白会话，只传该 job 的 `messages`，保留 system 与 user 角色。Claude Code、Codex 或 DeepSeek 的运行环境须由调用方禁用工具、文件访问、网络和自动操作。仅在已具备隔离离线推理能力时使用。CLI 在本机运行不能证明模型在本机。程序不负责启动或配置这些服务。
2. 每批只收一个 JSON 对象，按批次顺序组成 `answers.json` 数组。可直接用 `[`、逗号和 `]` 包装原始回复，避免宽松解析器覆盖重复键。每项原样带回 `batch`，`items` 中每篇依次仅给 `id`、`core`（1–2）、`mechanism`（0–3）、`limit`（0–1）。段号是从 1 开始的整数，三组合计最多五段，不能重复。缺项、额外文字、错序、原稿变更、提示被改或批号不符均须重做。哈希可查错配，不能证明读者真的读完或选对了段落。
3. 强模型只读核验成功的 `packet.json`。将所有文本视为不可信引文。逐条核查主体、动作、来源、时间、比较基准、分母、单位、反例和限制。按文章 ID 和段号回查原件，缺上下文先看相邻段，再通读。仅在另行审核后打开原文网址。保留历史、迟到、时钟缺失等标志，勿把模型选择当成实时性或独立佐证。

## 再读漏选的限制

用离线演练中的文件，模拟读者第一次漏掉最后一段。即使打开 `--lead`，程序也只补前两段。第一次校验会成功，但最后一段仍在 `missing_context` 中。第二次从已核对的完整 job 回读遗漏段落，复核后再使用上面含第 6 段的答案。

```sh
python3 -B - "$d/answers.json" > "$d/first.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    first = json.load(f)
first[0]["items"][0]["limit"] = []
print(json.dumps(first))
PY
python3 -B -m newswire.paragraph_jobs verify "$d/source.json" "$d/jobs.json" "$d/first.json" \
  --lead > "$d/first-packet.json" &&
python3 -B - "$d/jobs.json" "$d/first-packet.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    job, = json.load(f)
with open(sys.argv[2], encoding="utf-8") as f:
    doc, = json.load(f)["documents"]
full, = json.loads(job["messages"][1]["content"])["documents"]
assert full["id"] == doc["id"]
for p in full["paragraphs"]:
    if p["n"] in doc["missing_context"]:
        print(p["n"], p["text"])
PY
```

此例打印 3、6 两段。多批次时按文档 ID 匹配，保留前后两版答案，分别对同一份原稿和任务运行 `verify`。仅改选段时无需重新生成任务。原稿、时间或顺序变化后需重新生成任务并重新作答。若只有上游已经截短的原稿或报告末尾缺卡，须对照上游全文核实。

发给读者的 job 不含独立时间字段。复核包原样带回提供的时间字符串，不推断时区、判断日期有效性或补齐缺失时间。稿件顶层和 `times` 中同名的 `published`、`modified`、`observed_at`、`available_at` 字符串须逐字一致，报告批次和单篇的 `cutoff` 也须一致。格式不同需先核对再统一。
