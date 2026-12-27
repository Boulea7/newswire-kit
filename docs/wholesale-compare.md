# 跨批次同品核价

只读[渠道采集器](wholesale.md)的原始留档。先在仓库根目录执行离线练习。Python 3.11+，无需联网或登录。

```sh
python3 -B -m unittest discover -s tests -p test_wholesale_compare.py -v
python3 -B -m newswire.wholesale_compare --help
```

## 两个报价日

[电脑报价网的公开说明](https://diannaobaojia.com/llms.txt)注明每天约北京时间 11 时更新。用已采完的两批目录分别替换 A 和 B。日期和截稿时刻仅为示例，必须换成本期的北京时间。新旧两份完整收据都要在截稿前可用。

```sh
A=run/channel-a
B=run/channel-b
python3 -B -m newswire.wholesale_compare "$A" "$B" \
  --expect-date 2026-01-03 --until 2026-01-03T22:00:00+08:00 --limit 3
python3 -B -m newswire.wholesale_compare "$A" "$B" \
  --expect-date 2026-01-03 --until 2026-01-03T22:00:00+08:00 --full > run/checked-pair.json
```

**给编辑 Agent 的最小交接**

1. 先读摘要的 `status`、`evidence`、`days`、`categories`、`examples`。只在 `adjacent` 时用“相邻两日”，`multi_day` 写明两端日期和间隔。其他状态均无可播涨跌。未带 `--expect-date` 时工具不会推定你需要哪一天。
2. 按品类给出两批 ID 并集数、同品可比数、涨平跌各多少。每一类都满足 `union = comparable + sum(held)`、`comparable = up + flat + down`。可比数为零时，写“没有可比较的条目”。`coverage.eligible` 只是单批初筛。
3. 只查例子对应的 `items[id]`。逐一核对 `before`、`after` 的型号、规格、站内编号、列表 URL、观察时间、正文 SHA-256。示例按人民币绝对变化额排序，各品类至多先选一条，再补齐限额。不能据少数实例推断市场均价或涨幅。
4. 口播可写“从 ＿＿ 到 ＿＿，电脑报价网有 ＿＿ 条显卡报价能对上同款，其中 ＿＿ 条下调。这块 ＿＿ 的未税渠道参考价从 ＿＿ 元变为 ＿＿ 元。零售实付待核。” 不推定税票、成色、可下单库存、实际调价时刻或全网最低价。

## 判定边界

- 原始日志需通过哈希、时间、来源、页数、条数、品类和唯一 ID 核验。缺页、篡改、元数据新增条款和错误时钟会返回 `rejected` 且退出码为 2。过期、同日修订、重读同一批、倒序和观测重叠会输出停止原因，分母归零。调用方必须读取状态。
- 同 ID 的后缀、包装、品牌、规格、保修、备注变化都单列。清货、订货、条件价、二手冲新、币种税费疑点、占位行、疑似重复款和新出现的行级字段暂缓。额外规则可能过度排除，也无法识别站方未披露的改款。未标注成色只能记为未标注。
- 缺价恢复、报价消失、两日无价、只出现一天各自归类。相邻日还要求后批的上次报价等于早批金额。若明细历史含同一日期但金额相矛盾，也会停用。源站单品历史与两次实际采集分列。

## 旧目录兼容

```sh
python3 -B -m newswire.wholesale_compare run/old-api --anchor run/old-index
python3 -B -m newswire.wholesale_compare run/old-api run/channel-b \
  --anchor run/old-index --expect-date 2026-01-03
```

旧版需含 `SHA256SUMS`、`api.jsonl`、可选 `details.jsonl` 和对应 gzip 响应。按日志顺序校验原文件哈希、解压后正文哈希与接收时钟。可用同一报价日先前封存的 `prices.json` 和 `integrity.json` 核对有价 ID、型号、规格、金额。跨天才看到的旧 API 必须有这份分类页佐证，配不上的行不计。分类页的品牌分组和保修备注无法用这份旧索引回证。

旧版保留 `available_at=null`，时间取真实响应，忽略目录名和文件修改时间。它只能做事后对比，指定 `--until` 会拒绝。单批 `selected_history` 是抽样型号的历史末两次报价，仅供查线索。明细历史不算另一批早期回执。工具不会重封旧档案。
