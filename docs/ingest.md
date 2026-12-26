# 离线解析订阅

`newswire.parse.parse_items(source, body, observed=..., mode="captured")` 接收已验证的来源配置、有限的 UTF-8 字节串和带偏移的采集时间，返回尚未入库的记录列表。补采用 `backfill`。调用方负责下载、规范化、去重与入库。

| kind | 可识别的结构 | 发布时间 |
| --- | --- | --- |
| rss | RSS 2.0 的 channel/item，使用 link | pubDate，缺失时读 dc:date。同一 UTC 秒内可用 dc:date 补足小数秒 |
| rss | RSS 1.0 的 rdf:RDF 根元素下，与唯一 channel 同级的 item，使用 link | 条目自身的 dc:date |
| atom | Atom 1.0 命名空间的 feed/entry，使用首个指向网页的 alternate 链接 | published |
| jsonfeed | JSON Feed 1 或 1.1 的 items 数组，使用 url | date_published |
| github | GitHub Releases 数组，使用 html_url，跳过草稿，缺名称时用 tag_name | published_at |
| sse | 以空行结束的事件，合并多行 data，读取本站公开快讯对象，只收来源指定的 desk | published |

RSS 1.0 按命名空间 URI 识别元素，允许默认命名空间或任意前缀。按 XML 中的条目顺序返回，不依赖 `rdf:Seq`，也不假定最新条目排在前面。缺少 `link` 时不会用 `rdf:about` 补齐。

带时区的 RFC 3339 时间记为 `explicit`。RSS 还接受四位年份、GMT、UTC 或数字偏移的邮件日期。纯日期记为 `date`。缺失、无时区或无法确认的时间记为 `unknown`，不拿更新时间、创建时间或采集时间补齐。

响应超过 4 MiB、编码错误、格式与来源不符、XML 含 DTD 或结构超限、整份 XML 或 JSON 语法错误时抛出 `ValueError`。SSE 忽略心跳、坏事件与末尾未结束的事件。单条缺标题、链接不符合公开 HTTPS 要求时跳过。标题和正文提取纯文本，分别最多保留 300 和 3000 字。不会访问外链、解析相对地址或执行正文指令。下游仍应把文本视为不可信数据，展示时按上下文转义。

JSON Feed、GitHub 和 SSE 的 JSON 对象不允许重复键。离线解析会跳过坏的 SSE 事件。采集器需要保存游标，因此对坏 JSON 和本版面格式错误的事件将整批记为 `invalid`，不推进游标。其他版面的事件正常跳过。持续出现 `invalid` 时需排查上游事件，防止后续采集受阻。

采集器升级解析器版本号后，普通订阅下次抓取将不带条件请求头。提前收到的稿件要等发布后重新观察才能进入 `live`。普通订阅到期后重新请求完整正文。SSE 单独保存补读游标，后续调用到期后交替补读与向前采集，不改写首次观察时间。每个来源最多保留 128 个待补读版本。补读中游标无法前进、8 批后仍未见目标版本、响应无效或队列超限时，回执的 `coverage` 标为 `replay_gap`。这依赖上游支持稳定游标和历史重放。升级前已越过的事件不会自动回补。
