# 一周标题筛查与断点复核

主索引、备用页和小模型的提名分开计数。选题前可加一页[原文摘录与限制条件](context.md)，再按需回读全文。先在克隆目录用 Python 3.11 以上版本跑通合成样本。

```sh
d=$(mktemp -d "${TMPDIR:-/tmp}/newswire-sweep.XXXXXX")
echo "$d"
python3 -B -m newswire sources sources/*.ndjson --out "$d/sources.json"
python3 -B -c 'import json,sys,collections; q=json.load(open(sys.argv[1]));print(q["count"],collections.Counter(x["desk"] for x in q["sources"]))' "$d/sources.json"
python3 -B -m newswire import examples/history.ndjson --db "$d/db"
python3 -B -m newswire.sweep build --db "$d/db" --desk hardware --view archive \
  --cutoff 2026-01-03T00:00:00Z --out "$d/plan"
cat "$d/plan/desk/index.json"
```

这次可见 4 条，1 条为重复，主索引 3 条，备用页 0 页。无需让小模型对空输入作答。实际采集换成审核过的注册表和接收回执的库。AI 改用 `--desk ai`。一个栏目配一个截稿时间，给时间戳写明时区，结束时刻不包括在窗口里。先检查[来源回执](source-manifest.md)，空页、停采和未配置的渠道都要报。

## 只给模型必要的部分

| 步骤 | 输入和产物 | 如何复核 |
| --- | --- | --- |
| 分栏 | 七天材料按最近 24 小时、前一天、再往前五天分栏。主索引默认最多 20、8、16 条，总计 6400 字节。 | 只把 `desk/index.json` 交给主编。正文、网址、来源和可追溯编号留在本地。以每次输出的 `desk_bytes` 为准，另计提示、回复与重复请求。 |
| 补漏 | 因字节或栏位上限未入选的可读标题分成 `pages/`。每页默认 7200 字节，附页内编号与时间、来源标记。同址多版本保留 V 提醒。 | 先看 `sweep.json` 的 status、by_beat 和 previous。暂扣、已播、同源复制、旧轮已处理各有含义。公开的标题也可能夹带指令。 |
| 提名 | [备用页初筛](sweep-worker.md)仅接受页内编号。可以用本机模型，或在已授权的独立模型环境中逐页选。 | `pending` 还需处理。格式错误先保留回执，可拆页重选。不要把未答页填为空数组。 |
| 回读 | `nominate` 复算截止窗口和每页内容，输出 `review.json` 和有提名时的第二份 `desk/index.json`。 | 主编同时看两份索引，按各自的 batch [取回证据](desk-index.md)。`deferred` 列出未回页，`missed` 列出未展示的提名。增大预算后换目录再跑，不抹去失败。 |

## 尝试一次增量

仍使用前面的模拟库。这里把主索引的三个配额设为零，强制走一遍备用页。合成答卷仅用于测试，第一批每页都选第一项。后续真实采集请用实际校验过的 `answers.ndjson`。

```sh
python3 -B -m newswire.sweep build --db "$d/db" --desk hardware --view archive \
  --cutoff 2026-01-03T00:00:00Z --today 0 --previous 0 --tracking 0 --out "$d/reserve"
python3 -B - "$d/reserve/sweep.json" > "$d/replies.ndjson" <<'PY'
import json, sys
for batch in json.load(open(sys.argv[1]))["pages"]:
    print(json.dumps(dict(batch=batch, pick=[1])))
PY
python3 -B -m newswire.sweep nominate --db "$d/db" --sweep "$d/reserve" \
  --answers "$d/replies.ndjson" --out "$d/checked"
python3 -B -m newswire.sweep build --db "$d/db" --desk hardware --view archive \
  --cutoff 2026-01-04T00:00:00Z --today 0 --previous 0 --tracking 0 \
  --resume "$d/checked/resume.json" --out "$d/next"
```

`--resume` 只复用已通过校验且未获提名的确切证据版本。上轮没回答的页、入选项、主索引下沉项及后来补导的新版本继续参与。同批的主索引仍会重建。只使用本机可信目录的回执，摘要仅用于发现意外改动。换栏目、切视图、倒退时间都会拒绝。更换筛选标准或主编时重跑全量。每日封卷前也应补跑全量，避免把上一轮错误长期带下去。

`--since` 只适用于 `live` 和 `asof` 中的同一份连续账本，用于查看新到材料。它按旧时刻可见性跳过记录，不能推断上一轮实际读过哪些内容。补录工具的 `archive` 和事后回看的 `history` 禁用这种推断。正式盲测保留实际接收和落库时间，历史补导单列。

## 终审

按事件从[完整原文](reading-bridge.md)取回动作、数字、限制和相反证据。先读每条能改变判断的几段，只有必要时展开全文。同篇转述与原始采访共用证据链。硬件另查[供需与访谈](industry-feeds.md)、[同款批发](wholesale-compare.md)和[结算条件](retail-checkout.md)。先锁定候选、结论和未验证项，再与同日参考片逐事件对照。标题相似、分析师推测或聚合报价不能代替核验。
