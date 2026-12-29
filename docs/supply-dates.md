# 核对供应行情的报价日

可先按[网页采集和行号菜单](supply-capture.md)保存两批。在项目根目录用 Python 3.11+ 离线运行。两个目录依次是行情板块和详情存档。

```sh
python3 -B -m newswire.supply_dates run/boards run/details --day 2026-12-29
python3 -B -m newswire.supply_dates run/boards run/details --day 2026-12-29 --cutoff 2026-12-30T08:00:00+08:00 --audit
python3 -B -m unittest discover -s tests -p 'test_supply_dates.py'
```

`--day` 仅比较详情走势表首行的价格日。早于、等于、晚于目标日分别记为 `stale`、`same_day`、`future`。工具不会回填历史行情，也不会把晚抓的网页视为当时已知。要检查截稿前是否拿到存档，请另传带时区的 `--cutoff`，默认截至运行时。

`available` 是两批资料都已可用的北京时间。`known_by_day_end` 只判断在目标日结束前能否拿到两批，不能代替更早的实际截点。`check_other_rows` 列出同品类下仅空格、全半角、大小写或标点不同的其他行，供并排核对，不代表同一商品。`labels` 保留表头与详情的口径。即使数字相同，也不能据此把单品的主报价当成多条原始报价的平均数。

单行 JSON 的 `rows` 仅覆盖传入的详情目标。先看 `failures`，非空时退出码为 1。单页失败保留其他核对结果。清单或日志不可信时整次拒绝。

- `d0` 指详情目录的 `0.html`。`ref=b1:35` 指板块目录 `1.html` 型号表的第 35 个静态可见数据行。按链接精确匹配，核对详情规范网址、面包屑、标题与走势口径。同名行另标 `same_name_rows`，同链接重复则隔离。
- `boards` 是板块统计日。`price_day` 是详情统计日和最新走势行共同确认的日期。`cny` 是板块行、主报价和走势行一致的整数元金额。`n` 为板块和走势行核对的报价数。首行缺数量或冲突就隔离详情。历史行缺有效数量的日期列入 `excluded_no_count`，不采用其金额，也不把横线当作零。其他历史行只检查日期顺序，不验价格。
- `group_mean` 表示合并品牌的组日均价，组内在架型号数不能充当报价数。`item_tax_in` 仅收标为全新、含税的单品主报价，走势可能涉及不同成色和税别。`listing_day` 单列在架记录更新日，与走势日不同会标 `different_dates`，金额相同也不能推断在架记录于走势日更新。
- `publishable` 恒为 false。供应行情不能证明零售价、结算、库存或成交。静态解析跳过脚本、模板、折叠区及常见隐藏标记，不执行页面代码或计算外部样式。

只支持 https://ai.olbaba.com 的 gpu、ssd、cpu、ram 板块及其 /p/ 详情。每批需有 `intent.json` 的 `started_at` 和有序 `targets`，对应从 0 编号的 UTF-8 HTML。`requests.json` 按目标顺序排列，可带首条 robots.txt 日志。目标请求须为 200、ok、text/html，带时区的起止时间、HTTP GMT 服务器时间和原件 SHA-256。`integrity.json` 的 `files` 须列出日志、意图和原件摘要，`available` 记录整批可用时间。页面日期按 UTC+8 与抓取日核对。`--audit` 增列来源网址、时间和摘要，便于按文件回查。摘要只能核对本地一致性，无法证明来源真实性。
