# 每日来源时钟与采集回执

`manifest` 只读本地注册表和一轮 `collect` 的 JSON 回执。它回答哪些源在截稿前抓到并落库、哪些需要检查。回执没有逐条原文，不能直接计算事件命中率。

## 先跑离线演练

在仓库根目录运行。下面的合成时间仅供测试。省略回执会得到一份待采清单，所有来源为 `pending`，`clock.live_eligible` 为假。

```sh
run=$(mktemp -d)
python3 -m newswire manifest sources/ai.ndjson \
  --cutoff 2026-01-03T08:00:00+08:00 --observed-at 2026-01-03T07:45:00+08:00 \
  --out "$run/plan.json"
python3 -B -m unittest discover -s tests -p test_source_manifest.py -v
```

测试用模拟的 RSS 响应跑真实解析、SQLite 入库、回执审查与选题。五路回执中一路晚到、一路提前看到了未来稿件、一路是昨天的消息。余下首发与转载两条，进入 `pack --view live --hours 24` 后合成一张卡。另有同一 URL 从 512 GB 更正为 256 GB 的演练，次日才看到的更正只在后见视图可读。

## 每轮如何交接

先用 `collect` 为已核准的来源采集，保留原数据库和本轮 `--out` 文件。以下命令只处理本地数据。先设置 `registry`、`receipts` 和 `db` 路径，`desk` 为 `ai` 或 `hardware`。按栏目设置带时区的截点 `cutoff`，`snapshot` 填本轮采集完毕时实际记录的时刻。建议用下方微秒时钟，避免秒级截断造成快照早于落库。

```sh
# 在本轮 collect 返回后立即记录，并随本轮输出保留。重放时读取原值。
snapshot=$(python3 -c 'from datetime import datetime, timezone; print(datetime.now(timezone.utc).isoformat())')
run=$(mktemp -d)
printf '%s\n' "$snapshot" > "$run/snapshot.txt"
python3 -m newswire manifest "$registry" --receipts "$receipts" \
  --cutoff "$cutoff" --observed-at "$snapshot" --out "$run/sources.json"
python3 -m newswire pack --db "$db" --desk "$desk" --hours 24 --view live \
  --cutoff "$cutoff" --bytes 8200 --limit 18 --out "$run/packet"
```

- 每个来源每轮一条，接受数组或只含一种外包装 `receipts` / `results` 的对象。同一来源多轮分别存档，不能拼接成一条回执。注册表包含全部来源，`manifest` 当前不按 `--desk` 或 `--source` 过滤，也不读 `--db`。
- 先看 `counts`、`failures` 与 `handoff.held_sources`。待查的来源查各自 `timing` 和 `failure`。401、403、429 等仍算失败。空响应、未变化、待采或手工来源均不提供新文章。
- 小模型只需读一批 `packet/job-*.json`。强模型处理冲突和遗漏，用 `show --view live` 在同截点查看证据。8200 是卡片序列化的字节预算，提示词另计。不要把完整回执、数据库或长正文反复发给模型。
- 每日回测在本机按同一事件比一次。优先核对首发主体、动作、版本、时间和条件。转载、重复标题与同一动作的多次观测不增加命中数。改写稿、更新稿、不同语言及跨日再报道仍需对照上期和首发原文。见[选题与盲点](ranking.md)。

## v2 时间边界

`clock.cutoff_relation` 只描述外层快照。逐来源的 `live_eligible` 表示该批元数据可送去查原文。必须是带正整数回执号的成功 `fetch`，且观察 ≤ 落库 ≤ 快照 < 截点。另给 `available` 或 `available_at` 时，每个都应在落库与快照之间。明确给出的发布时间不能晚于观察，缺时区、日期级时间、补录和未来稿件均暂缓。普通批量回执要求 `clocks.explicit` 覆盖全批且 `future=0`。混批时可通过账本逐条找回合格记录。

外层 `clock.live_eligible` 仅在至少有一个可复查来源且全部 `ok` 回执通过时为真。它不证明全天无中断、所有源都成功或任何一条消息属于本日。上例中的旧消息也有按时完成的抓取回执。v1 只看手填快照，可能让 07:59:30 抓到、08:01 才落库的材料通过 08:00 截点，现在会标记为 `recorded_at_or_after_cutoff`。

手填的 JSON 可以改写。最终可见性由原库的 `pack --view live` 决定。它按同一回执检查明确发布 ≤ 观察 ≤ 本机落库 < 截点，发布时间还须落在当日左闭右开窗口。它不读取外部附件的可用时间。截稿后补到的截图、全文或复核材料须另存并单独审核，禁止附加到当日证据上。生成清单的 `generated_at` 不充当采集凭证。
