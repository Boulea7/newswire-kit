# newswire-kit

Evidence-first collection, replay, and local retail observation tools for a daily news desk.

**新一期**　先用[单次交接](docs/daybook.md)生成一份计划，核对来源和暂停后再采一轮。先看 `brief.md`，初筛只给模型短卡。需要正文时回读[原段和限定语](docs/paragraph-limits.md)，有更正查[版本](docs/edition-versions.md)。模型发布查[仓库变动](docs/release-watch.md)和[公开修订差异](docs/hub-diff.md)。交稿后可[复查未引用的报道](docs/omissions.md)。API 优惠到期时按[价目档位和生效日](docs/scheduled-prices.md)核对。硬件查[行情表和促销稿](docs/bulletin-capture.md)、[异常展示价](docs/price-screen.md)与[返利条件](docs/offer-terms.md)。

**本机演练**　用 Python 3.11+ 在根目录执行 `python3 -B -m newswire.rehearse --out run/demo-01`，打开 `run/demo-01/review.md` 核对两篇模拟稿的限制。重复运行选新路径。[复核方法](docs/rehearse.md) · [一周筛查](docs/sweep.md) · [按编号选题](docs/desk-index.md) · [回读原稿](docs/reading-bridge.md)

## Quick start

Requires Python 3.11 or newer.

```sh
python -m unittest discover -s tests
python -m newswire --help
python -m newswire alerts examples/alerts.ndjson --watchlist examples/watchlist.ndjson --cutoff 2026-01-02T00:00:00+08:00 --out run/alerts
python -m newswire panel examples/alerts.ndjson --watchlist examples/watchlist.ndjson --cutoff 2026-01-02T00:00:00+08:00 --reserve 4 --limit 6 --out run/panel
# 可选的本机 RSS / JSON Feed / SSE，使用合成样本
python -m newswire publish examples/public.ndjson --out run/public
python -m newswire serve run/public --port 8876
```

`collect` only uses approved public registries. HTTP 401, 403, and 429 pause a host and leave a receipt. `work` is offline by default.

The local counter supports a user signed in to their own browser or app. It records store, region, SKU, stock, and two independent delivered-total readings in memory. It does not read cookies, place orders, claim coupons, or infer a price. Alerts create a queue for manual checking.

Wholesale pages carry separate basis, currency, tax, stock, date, and duplicate-candidate fields. A retail minimum requires the same product, region, full option, and two valid observations.

The repository contains no accounts, cookies, tokens, private pages, or real orders.

The loopback feed server is documented in [`docs/serve.md`](docs/serve.md). It is intentionally not a public relay.

- 每日来源时钟与失败回执：[docs/source-manifest.md](docs/source-manifest.md)
- 港交所主板公告与同一发行人的关联文件：[docs/hkex.md](docs/hkex.md)


## 给新开的 Codex 或 Claude Code

可以直接交给 Agent 这段任务，填上实际栏目、日期和时区。

> 先读 AGENTS.md，做一期指定栏目日报。确认截稿时刻、已批准的来源、观察库与回执。对一周资料按天分栏，先看主索引。让无工具小模型逐页初筛剩余标题，记录漏页。终审按编号展开关键证据，区分当日变化与后续补充。每条列最早来源、可核对的数字、适用条件和待证问题。交回本地日报、漏项清单、成本和可复算命令。演练和历史回放不能充作当天的实测。

[硬件行业与访谈](docs/industry-feeds.md) · [硬件订阅与增量回读](docs/hardware-rss.md) · [资讯站正文核时和数字核查](docs/wire-pages.md) · [同款批发价](docs/wholesale-compare.md) · [离线还原报价曲线](docs/wholesale-chart.md) · [本机核价](docs/retail-checkout.md) · [小模型初筛](docs/sweep-worker.md) · [复查漏选](docs/revisit.md) · [RSS、JSON 与 SSE](docs/serve.md)

对照价格时，先分开[经销商单价和含税单价](docs/dealer-table.md)、[显卡官网参考价](docs/brand-store.md)和[公开促销线索](docs/deal-leads.md)。一张表的多列只算一个来源。用[厂商入口和型号核价](docs/supply-capture.md)查明店铺链接出处，再核对板块日期、型号报价日和在架记录更新日。按[两轮核价清单](docs/price-rounds.md)优先复查疑似涨价和缺项，排队结果不能当报价。用[同店跨日核对](docs/retail-pairs.md)保留缺测，未查齐的清单只报已核实的单店变化。

[显卡挂牌与二手均价](docs/market-quotes.md)保留显存容量、统计窗口和实际存档时刻，缺报不补值。先检查当日覆盖和成批重复的报价，再用[来源分工](docs/price-sources.md)挑出需要回店核实的型号。

[CPU、内存、硬盘通路表](docs/pathway.md)逐栏保留更新时间，分别比对价格和库存。散片与原盒分开核实。

[CFM 内存条与固态周报](docs/weekly-memory.md)按报价周核对美元价、涨跌和高低点，过一天只在长版回放保留数字。

跨月时，先[按来源时区排查缺页](docs/archive-months.md)，避免月初漏掉前一天的报道。

[常规栏目巡查](docs/channel-news.md)用少量正文预算追踪供货、改版和售后。给盲评编辑导出截稿前封存的材料，事后追查另存。

[无手机采价](docs/public-prices.md)用一次公开检索生成候选和缺项，支持原页存档与离线重放。先查六组，检查日期、覆盖渠道和翻页缺口，再决定是否扩大范围。[按平台读活动稿](docs/promotion-sections.md)可以从已保存的文章中查历史原价。

[同日刷新检查](docs/price-refresh.md)读取同一自然日的多份已封存检索，区分页面刷新、缺测、换链接、时间冲突和可比较的展示价变化。它只输出公开展示线索，不能证明 SKU、库存或下单实付。

[比价页和厂商料号复核](docs/display-cards.md)把待确认规格、跨日标价和同店冲突分开记录。[检查显卡后缀和内存套条](docs/display-cards.md#内存套条和显卡后缀)时，先试合成示例，再按行号回看标价。盒装与散片可能共用处理器规格代码。厂商料号与电商 SKU 须分别核对。

有前后两日成对的粉象公开快照时，按[展示报价跨日对照](docs/public-offers.md#跨日对照)核实每个规格的样本数、最低价和中位数变化。新增一行更低的报价不代表原店降价。

[重复求助与真实故障](docs/forum.md) · [找采访章节和限制条件](docs/context.md) · [核对缺失正文](docs/recovery.md) · [从标题追回原段](docs/reread.md)

1. 跑[离线回放](docs/first-run.md)，验证四个时间视图。历史补录单列，现场选题只取实际落库的窗口版本。
2. 核对[来源时钟](docs/source-manifest.md)。只投递[小模型批次](docs/workers.md)给提炼者，编辑再按证据 ID 回到原文，核对首发、条件与独立性。
3. 硬件用[公开渠道报价](docs/wholesale.md)比较同一单品的两个完整报价日。遇到超时可[按原始回执恢复](docs/wholesale.md#传输中断后怎样保留证据)。单独记录店铺展示价。机主可以在自己的设备上登录，按[确认页核价说明](docs/retail-checkout.md)分两次记录一笔应付金额，不提交订单。
4. 只把审核通过的公开稿件交给 [briefcast-kit](https://github.com/Boulea7/briefcast-kit)。本机清单、原始页面和收据留在本机。
