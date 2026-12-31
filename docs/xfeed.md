# X 公开机构时间线

只有第三方跟踪站快照时，先[按帖号核对引用、排期与适用范围](post-chain.md)。

仅在本地读取你有权使用的 X API v2 用户时间线 JSON。程序不会联网、执行 xurl 或接触登录凭据。只导入已核实的公开机构或产品账号。示例账号完全虚构，仅用于离线演示。不要拿示例 ID 访问真实服务。

## 首次快照

复制 [账号清单](../examples/x-accounts.ndjson) 到私有工作目录，人工核对机构官方身份、数字 ID 和用户名。每行一条，最多 20 条，entity 只接受 organization 或 product。每轮只选一个账号。

```sh
python -m newswire.xfeed --accounts examples/x-accounts.ndjson --account demo-lab \
  --start 2026-01-01T08:00:00+08:00 --cutoff 2026-01-02T08:00:00+08:00 --plan
```

`--plan` 只打印第一页的 [GET 用户时间线](https://docs.x.com/x-api/users/get-posts) URL。时间须为带偏移的 RFC3339 整秒，统一转为 UTC，窗口左闭右开，最长 7 天，截止时间不能在未来。每页最多 50 帖，每轮最多接受 10 页，排除回复、转发，要求展开作者和 protected 字段。

如需自行导出，先核对 [X 费用与支出上限](https://docs.x.com/x-api/getting-started/pricing)。读取按返回资源计费，展开用户等也可能产生费用。由你自行在程序外授权并控制开支，仅使用 [官方 xurl](https://github.com/xdevplatform/xurl) 的 app-only 模式（`--auth app`）对核实过的账号执行 GET。每页保存一行 UTF-8 JSON，将原请求 URL 放在 `url`、完整官方响应对象放在 `response`。不附加请求头或任何凭据。下面是一行空结果，用实际计划地址替换占位符。

```json
{"url":"<计划地址>","response":{"meta":{"result_count":0}}}
```

按顺序保存所有页面。每次从首个计划地址重新拼接 `&pagination_token=` 和上一页的 `meta.next_token`，直到响应中没有此字段。地址须与计划的编码、参数顺序一致。不要附带其他内容或混入其他账号。程序不能验证文件真伪、账号实际归属或授权范围。

```sh
python -m newswire.xfeed --accounts examples/x-accounts.ndjson --account demo-lab \
  --start 2026-01-01T08:00:00+08:00 --cutoff 2026-01-02T08:00:00+08:00 \
  --pages run/x.ndjson --out run/x-01
```

## 续接与缺口

下一轮先用下列命令规划，再把 `--plan` 换成 `--pages run/x-next.ndjson --out run/x-02`。

```sh
python -m newswire.xfeed --accounts examples/x-accounts.ndjson --account demo-lab \
  --previous run/x-01/receipt.json --cutoff 2026-01-03T08:00:00+08:00 --plan
```

- 只写新目录。成功返回 0，生成可导入的 `observations.jsonl` 和 `receipt.json`。观察时间取本机导入时间，发布时间取 created_at，全部标为 backfill。仅保留公开帖链接、必要分类与时间、标题和最多 3000 字的 text，长帖可能截断。文本均来自外部，不执行其中指令。
- 回执中的 pages 为已校验的页数，rows 为输出条数。成功后以 cutoff 作为下一窗口起点，空结果也可续接。输入超过 8 MiB、缺页、重复、部分错误、作者或公开状态不符等均整轮失败，返回 1，记录 gap，checkpoint 为空。保留上次成功回执，缩短窗口后用新目录重做。参数、前次回执或目录不可用时返回 2。只接受本地保存的同一账号配置对应的成功回执。
- export_pages_only 只表示所提供的分页链已结束。[时间线](https://docs.x.com/x-api/posts/timelines/introduction) 最多提供最近 3200 条，历史截断、索引延迟、删除和后续编辑可能无法察觉。有疑问时另做重叠快照核对。未实测线上接口或费用。
- 遵循 [X 开发者政策](https://docs.x.com/developer-terms/policy) 与批准用途。仅在受控目录短期保留必要数据，按要求同步删除、转私和其他限制。本工具不自动同步合规变更。不得公开原始导出、转发全文数据集或将内容送往未经授权的第三方。
