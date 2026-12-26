# 每日来源时钟与采集回执

`manifest` 只读本地来源注册表和可选的 `collect` 输出，不联网、不登录、不读取 Cookie。它把来源身份、截稿时刻、采集时刻和失败原因封装成可交给强模型的元数据。

```sh
python -m newswire manifest \
  sources/ai.ndjson sources/hardware.ndjson \
  --cutoff 2026-12-27T08:00:00+08:00 \
  --observed-at 2026-12-27T07:45:00+08:00 \
  --out run/source-manifest.json
```

传入 `--receipts` 可以附加 `collect` 的 JSON 数组，或包含 `receipts` / `results` 数组的 JSON 对象。

- `clock.cutoff_relation` 明确采集时刻在截稿前、截稿时或截稿后
- `clock.live_eligible` 防止截稿后材料被误当作现场日报证据
- 每个来源保留 `status`，未采集的是 `pending`
- 401、403、429、验证码和传输失败保留在 `failure`，不会静默变成空结果
- `handoff` 明确这份文件只含身份、时钟和回执元数据，模型仍需读取通过审计的 packet

模型输入建议先筛选 `ok`、`empty`、`unchanged` 和 `manual`，再读取对应 packet。看到 `failures` 时应在稿件中保留缺口说明。
