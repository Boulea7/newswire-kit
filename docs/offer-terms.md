# 拆开金额和条件

用[采集时保存的目录与外部摘要](bulletin-capture.md)离线回读一批促销稿。媒体稿和电商商品卡的价格可能不同。

```sh
python3 -B -m newswire.offer_terms "$FOLDER" --pin "$PIN"
python3 -B -m unittest discover -s tests -p 'test_offer_terms.py'
```

定位用 `file`、文件 SHA-256 和原文 `source`。`spans` 是金额、门槛和折扣，`gates` 是每类条件的首次出现。段号从 1 起，第 0 段只表示标题里的条件。按文章解析器保留的普通段落、附注和说明顺序，先合并行内文本及连续空白，再用 Unicode 字符位置 `[start, end)` 回查。金额以分记录。原价与近期最低价归入参考项。补贴上限、估算、晒单礼物、返卡、红包及次单优惠均单列。百分号不能推导实际减免。

- `listed_amounts_only` 只核对同段同件、已列明金额的算术。`residual_fen` 等于活动标价减列明的减免再减文中宣称的实付。正值表示差额没有解释，负值也要核实。零仅说明这条算式能对上。
- `non_cash_or_delayed` 表示存在延后兑现、赠品或等值折算。不要从付款额扣掉。
- `needs_context`、`incomplete` 继续查叠加规则、资格、时间、地区、数量和单件基数。`attribution_uncertain`、`not_parsed`、`unsupported_length` 保留缺口。
- `prior_status` 指[商品卡与正文的严格对照](offer-math.md)。这里可能只在正文里找到等式。即使等式成立，也没有证明卡片对应同一个规格。两个检查结果不能相加或折算成实付覆盖率。

例如 999 元减 20 元再享补贴，若只列了百分比和宣传到手价，不能预设补贴基数。遇到同品牌同容量且 GPU 型号、内存代际或时序不同的记录，分别保留。
