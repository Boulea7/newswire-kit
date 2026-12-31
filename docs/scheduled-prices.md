# 用离线价目表核对模型费率切换

新闻标题可能只写一款模型，还可能把预先写明的恢复原价误写成临时提价。用这条命令先列出受影响的模型，再看具体档位、单价和行号。它只接受 Google AI Studio 公开 Markdown 价目表的一种明确格式。无需网络或账号。

## 先核对来源

在正常可读、允许访问的情况下，从 [Gemini Developer API 价格](https://aistudio.google.com/docs/pricing) 的官方 Markdown 链接保存原件。记录最终地址、原始字节 SHA-256、接收时刻和可读时刻。当前可用的 [Markdown 地址](https://aistudio.google.com/docs/pricing.md) 由公开页面的 alternate 指向。遇到限制或非预期页面时停下，勿用搜索摘要或未验证的替代页面补表。

将路径和另存的摘要传给命令。仓库不附带原始网页。重放时临时计算的摘要不能证明初次观察的时间或原件身份。

```sh
python3 -B -m newswire.scheduled_prices "$FILE" --sha256 "$PIN"
python3 -B -m newswire.scheduled_prices "$FILE" --sha256 "$PIN" \
  --day 2027-01-01 --show gemini-3.8-flash --tier Standard
python3 -B -m unittest discover -s tests -p test_scheduled_prices.py
```

日期与模型标识请换成第一次输出列出的值。没有日期区间、指定的日期不在表中、列错位、币种或单位不匹配时终止，不能据此推断今天没调价。

## 交给初筛模型的内容

先读摘要。按 `dates` 选生效日，按 `model_rows` 选模型。`rows` 是配对条数，包含时长折算。`direct_rates` 只数直接标价，按十进制比较高、低和不变。`audio_equivalents` 是已列语音输出价格的时长换算，不再加到费用里。遇到 `other_notice_lines` 要回到对应行，另查表外规则如缓存倍率。筛选日期和模型不会隐藏这些提示。

`--show` 以模型链接里的标识为准。每条带原文一基行号 `lines`、价格表小节和档位。输入和输出以美元每百万词元计。仅 `output_with_thinking` 明写包含思考。文本、音频、多模态输入分列。缓存单价 `cache` 与每百万词元每小时的存储价 `cache_1m_hour` 分开。每 10 秒的音频换算见 `audio_equivalent_10s`。不要把 Batch、Flex、Priority 当作 Standard。免费层、服务可用性、地区、合同折扣、地区税费和账单不在输出内。

只识别在一个单元格内用完整英文月份、through 和 starting 写明的相邻日期。遇到可疑不配对的日期须人工核对。程序未覆盖所有自然语言、脚注、表外价格、历史多次调价和新页面格式。它不会识别价目首发时间或生效时区。要报道“刚刚宣布”，还须有时点明确的独立依据。做历史盲测时只使用截点前已保存、校验过的文档，不能把今天查到的生效日当作当时已经看到的记录。
