# 离线核对商品报价

在仓库根目录用 Python 3.11 或更新版本运行。示例全为虚构数据。

```sh
python -m newswire retail examples/offers.ndjson --cutoff 2026-01-02T00:00:00+08:00 --out run/retail.json
python -m newswire retail examples/offers.ndjson --cutoff 2026-01-02T00:00:00+08:00 --historical --out run/history.json
```

默认模式有 5 条合格观察，淘宝同一款从 10900 分降至 9900 分。售罄、回填和已过期优惠各排除 1 条。历史模式允许回填及观察当时有效的优惠，合格观察增至 7 条，另有 1 条京东降价。

机主自行登录后可用[单页核价与收据](retail-checkout.md)，完成两次读数、金额拆分和复核，一份文件即可生成本地榜单。

## 准备观察记录

参照 [offers.ndjson](../examples/offers.ndjson)，UTF-8 每行一个 JSON 对象。只录入经授权核实的字段。输入和报告留在本地，避免包含账号、凭据、地址、图片和私人链接。工具不连接平台，不下载证据，也不核实截图真伪。

| 字段 | 含义与约定 |
| --- | --- |
| `platform` | 淘宝 `taobao`、天猫 `tmall`、京东 `jd`、拼多多 `pdd`、抖音 `douyin` |
| `channel`, `region`, `item_id`, `sku_id` | 渠道、地区代码、商品和规格的稳定编号。使用字符串，保留前导零 |
| `observed_at`, `origin`, `recorded_at` | 观察时间、来源、录入时间。现场记录 `captured` 可省略录入时间，默认为观察时间。后补 `backfill` 必填录入时间，且不得早于观察时间 |
| `variant`, `capacity`, `pack` | 完整选项、单件容量含单位、件数。仅单件整数 `1` 可比 |
| `stock`, `personal` | 仅确认有货 `in_stock` 且无个人专属条件 `false` 可比。售罄可记 `sold_out` |
| `member`, `subsidy`, `coupon`, `condition_source` | 会员档位、补贴及用券规则须具体，无要求填 `none`，未知填 `null`。条件依据取自详情 `detail`、提交前页面 `checkout` 或活动规则 `terms` |
| `starts_at`, `ends_at` | 无活动时都填 `null`。有补贴、券或限时活动必须填起止时间，包含开始时刻，排除结束时刻 |
| `list_fen`, `shipping_fen` | 列表标价、运费。运费已包含在总额内，免运费填整数 `0` |
| `reads` | 连续两次读数。每次独立抄录 `sku_id`, `variant`, `capacity`, `pack`, 顶部金额 `top_fen` 和提交前按钮金额 `button_fen`。须与目标选项一致，四个金额均为相同的含运费总额 |
| `evidence`, `missing` | 唯一的本地证据编号和缺失原因字典。完整时填 `{}`。仅列表价可缺，此时填 `list_fen: null` 和 `{"list_fen":"直接进入详情"}` |

各编号及地区、渠道限 1 至 80 个英文字母、数字、下划线或连字符，以字母或数字开头。金额用人民币分整数，除运费外必须为正。时间须带秒和时区，如 `2026-01-01T09:00:00+08:00`。观察和录入都必须严格早于截止时间。默认模式还要求活动在截止时仍有效。

## 读报告

`counts` 汇总输入和结果。`eligible` 列出通过核验的历次样本，不保证现在仍有货。`issues` 用从 1 开始的记录序号定位排除原因。

`changes` 按平台、渠道、地区、商品和 SKU 分组，按实际时间只比较最后两次观察。两次都要合格，规格、优惠条件、来源页面、运费和活动期须一致。重复证据编号、同组同一时刻的冲突记录均排除。遇到售罄或读数异常，保留该次观察的位置，避免跳过它计算降价。变化额 `delta_fen` 用本次总额减上次总额，负值表示降价，持平不列。历史报告可能包含截止前补录的证据，不能作为当时发过提醒的证明。

`captured` 的录入时间与观察最多相差 24 小时。两条记录即使都合格，若有历史补录、会员、券、补贴、限时活动、不同规格或其他条件变化，均不计算普通涨跌。`skipped_changes` 保留对应行号和排除原因。`backfill` 表示历史补录，`conditional` 表示附带条件，`campaign` 表示限时活动，`selection_changed` 和 `terms_changed` 表示规格或价格条件已变。
