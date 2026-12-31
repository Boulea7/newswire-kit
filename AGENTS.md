# 协作入口

## 日报入口

**新一期**　先用[单次交接](docs/daybook.md)生成一份计划，核对来源和暂停后再采一轮。先看 `brief.md`，初筛只给模型短卡。需要正文时回读[原段和限定语](docs/paragraph-limits.md)，有更正查[版本](docs/edition-versions.md)。模型发布查[仓库变动](docs/release-watch.md)和[公开修订差异](docs/hub-diff.md)。交稿后可[复查未引用的报道](docs/omissions.md)。API 优惠到期时按[价目档位和生效日](docs/scheduled-prices.md)核对。硬件查[行情表和促销稿](docs/bulletin-capture.md)、[异常展示价](docs/price-screen.md)与[返利条件](docs/offer-terms.md)。

在项目根目录用 Python 3.11+，先运行 `python3 -B -m unittest discover -s tests`。如果任务是跑一期日报，按下列顺序操作。

1. 新环境先执行 `python3 -B -m newswire.rehearse --out run/demo-01`。换用空路径，从 [review.md 的复核方法](docs/rehearse.md)检查两篇模拟材料。
2. 锁定栏目和带时区的截稿时刻。先看本地来源清单和失败回执，[收集](docs/source-manifest.md)与[离线回放](docs/first-run.md)分开。新的一天缺少来源时明确标出，补导不能冒充截稿前实际看见。
3. [一周筛查](docs/sweep.md)先给主编短索引。备用页可交给[本机初筛或无工具模型](docs/sweep-worker.md)，保留拒答与漏页。标题省略条件时先看[原文摘录](docs/context.md)，缺正文时[列出待核网页](docs/recovery.md)。跨月时[按来源时区检查归档缺页](docs/archive-months.md)。电脑配件和整机可先看[两路硬件 RSS 变化](docs/hardware-rss.md)，再按编号读原段。发现更正先核原文。仍缺条件时用 `--show 编号 --find 关键词` 查一段。长文可用 `--outline` 选段和 `--pick` 回读，禁用线索写稿。数字对得上也要核对对象和基线。仅有收件时间时不推断首发。资讯站原件用[订阅记录核对正文、时间和摘记数字](docs/wire-pages.md)。按[证据 ID](docs/desk-index.md)回读，有全文时按[原稿段号](docs/reading-bridge.md)核对。涉及上市公司时再核[同日关联公告](docs/hkex.md)。
4. 对每个入选事件列出时间、动作、影响对象、关键数字、条件、来源与反例。硬件区分单店标价、同款批发参考、限定优惠和普通结算。配件检索优先[无手机采价](docs/public-prices.md)，先看输出的当前条数和缺失平台。硬件看板先按[型号查详情日](docs/supply-capture.md)，相似名称分开看。按[两轮核价清单](docs/price-rounds.md)优先复查疑似涨价和缺项，排队结果不能当报价。用[同店跨日核对](docs/retail-pairs.md)保留缺测，未查齐的清单只报已核实的单店变化。未核实则降级，保留无法确认的原因。只交付已核的公开摘要，记录模型耗用与召回缺口。

工作原则

- 先读 `docs/` 和示例，再改代码。
- 公开来源、授权导出和人工记录分开保存。
- 不把标题、摘要、提醒或批发价当作零售事实。
- 401、403、429 和缺时间都要留下失败原因，不绕过。
- 不读取 Cookie、令牌、私有文件，不自动下单或发送消息。
- 新功能必须有离线合成测试和可复现命令。

交付前检查

运行全量测试、对应 CLI 的 `--help`、一个临时输出目录的端到端示例，并检查 `git diff` 没有凭据和私人路径。
