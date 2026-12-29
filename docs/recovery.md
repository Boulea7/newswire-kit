# 主编选中一条标题，库里却没有正文

正文提取会略去广告商品卡。若需要为核价队列找线索，在同一库和截点单独运行以下命令。目录内沿用下文的收据和文章原件。

```sh
python3 -B -m newswire.media_cards --db "$DB" --cutoff "$STOP" --view live \
  --readings "$READINGS" --out "$NEW_DIR"
```

`cards.ndjson` 只列可识别的京东文章卡，记录原页、片段名称、选项、卡片次序、取得时间和内容摘要值。程序不打开短链。整数 `reported_fen` 是媒体卡上的人民币分值。带条件或无法解析的金额留空。支架、整机和不完整配置有分类提示，其余商品一律待识别，不默认属于独立显卡。跨卡片绝不拼接型号和价格。无法确认的页面见 `audit.json` 的 `held`。

稿件上架日期无法证明商家调价日期。先按[核价清单](retail-checkout.md)比对商品、卖家、选项、地区与运费。不把文章报价补成零售可购、到手价或批零利润。

先把短索引和稿件核实分开。备选标题可以来自论坛或聚合器。需要引用的关键条件，应读当时已经公开、已取得、能核对版本的原文。这个工具只读本地 SQLite 和已保存的网页，绝不发请求。当前解析器处理 IT 之家公开报道页，其他站点留给 [通用文章检查](article.md) 或对应的原始公告工具。

## 截稿前做一次检查

只使用 [实际收集](source-manifest.md) 得到的数据库。这里的 `DB` 是库路径，`STOP` 是带时区的截稿时刻。补入档案的资料用 `--view asof` 并另报来源。先只看本机的任务表。

```sh
python3 -B -m unittest discover -s tests -p test_recovery.py
d=$(mktemp -d "${TMPDIR:-/tmp}/daily-read.XXXXXX")
python3 -B -m newswire.recovery --db "$DB" --cutoff "$STOP" --desk hardware --out "$d/before"
cat "$d/before/pending.ndjson"
```

- `--select ID1 ID2` 把主编已经要求回读的证据排到前面。其余按七天内账本顺序排。默认至多 12 条，`--limit` 可调。省略位置显示为 `deferred`。同一 URL 一次只列一个版本。
- 先检查 [站点规则](network.md)、过去的失败和已有回执。用 `--paused paused.json` 传入本地停用文章 URL 数组。输出的 `audit.json` 也有 `paused` 字段，下一次复用。遇到整站停用应暂停整站。任务表不表示授权访问。
- 文章正文从已有公开存档或授权导出获取，保存于私有目录。每张网页保持原始 UTF-8 字节，文件名用证据编号加 `.html`。别把网页、登录信息或联系方式发给模型。请求失败也要保留回执。没有原始时钟或只抓到改版后的页面时，列待核。

## 把回执同原件一起核对

在同一私有目录创建 `receipts.ndjson`，一行一个对象。必填 `id`、`url`、`observed_at`、`available_at`、`status`。URL 和 ID 照抄任务表。两个时刻分别来自实际读完响应和原件保存完成的记录，使用带时区时间。不能把事后落盘时间回填成发布时间。成功时 `status` 取 `ok`，多一个 `sha256`，为原始文件的 64 位小写十六进制摘要。失败取字符串 `401`、`403`、`429`、`robots`、`challenge`、`not_found`、`timeout` 或 `unavailable`，省去摘要。每个 ID 一轮只提交一次。工具校验逻辑关系和摘要，不能证明手填时刻真实。

```sh
python3 -B -m newswire.recovery --db "$DB" --cutoff "$STOP" --desk hardware \
  --readings "$READINGS" --out "$d/after"
cat "$d/after/audit.json"
```

`extracts.ndjson` 供本机核读。先逐篇核规范链接、唯一文章标题和北京时间发布日期，同一秒内允许订阅时间带小数。截点当秒及以后的材料归为 `late`。未能确认身份、解析结构、页面修订或登录状态的资料留在 `review`。带有嵌入式执行内容、可疑指令或联系方式时也不直接入选。

段落号从 1 起，整段附原文摘要。为便于朗读，少量阈值如“功耗＜12W”会显示为“功耗小于12W”，修改过的段落和文档有 `normalized` 标记。列表、引文和图注按结构提取。收起的署名与延伸阅读计入 `omitted`，单独的购物跳转卡计入 `commerce_omitted`。这份摘录不能证明已看完整文，也不能充当结算证据。原始标题、发布日期、来源家族和证据 ID 都保持不变，不能把同一篇标题和正文计作两份互证。

遇到图文报道里的日历卡或视频播放器，解析器只略过独占一段、地址和属性符合已核模板、内部完全为空的卡片。按原顺序在 `embeds_omitted` 记录类型，保留整页哈希，不请求或执行卡片。卡片内容没有经过核验，不能据此宣称看过视频或核实过活动日期。混排、改址、夹带文字、脚本和未知模板仍交人工复核。

交稿只传所选的少数段号、判断、限制和证据 ID。截稿后可用同一流程查为什么漏题，结果必须同封稿前的实际观测分列。
