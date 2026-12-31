# 从已存的行情日报核查昨日栏

只需一份[电脑报价网行情日报](https://diannaobaojia.com/news/)已经保存的 HTML、来源记录和 Python 3.11+。工具离线读取调价明细表。每张表只展示当天的一部分型号，榜外型号的报价和涨跌都未知。全部金额是该站的**未税渠道参考价**，不能推断库存、最终售价或电商成交。

先在项目根目录做离线测试。用例包括跨月、错号同名、旧价冲突、缺席、晚到、数值格式和回执改动。内含一份虚构日报和一次本地命令行演示。

```sh
python3 -B -m unittest discover -s tests -p test_wholesale_digest.py -v
python3 -B -m newswire.wholesale_digest --help
```

## 回读一份真实留档

从独立保存的收据取得下列参数。确认最终 URL 形如 `https://diannaobaojia.com/news/YYYY-MM-DD.html`，日期和页面一致。传入正文文件、收据中解压后正文的 SHA-256、整批可用时间与本期截稿时刻。两个时刻必须带时区。这里的日期只作演示。

```sh
python3 -B -m newswire.wholesale_digest run/movers.html \
  --day 2025-03-01 --observed 2025-03-02T03:00:00+08:00 \
  --cutoff 2025-03-01T22:00:00+08:00 --sha256 "$DIGEST" \
  --previous run/wholesale-2025-02-28
```

`--previous` 仅接收[完整渠道列表留档](wholesale.md)，可省略。必须是前一个自然日当天取回且可读的完整批次。程序重新验收原始列表，逐行复算差额和跌涨百分比。它不会将第二天 API 的上一笔报价猜成今天的报价，不跨空白日补曲线。收到时间等于截稿时刻已算晚到。只要 `post_cutoff` 为真，整份结果只作事后复核。

## 怎样选给主编的行

| 标记 | 编辑动作 |
| --- | --- |
| `same_id_name_price` | 同一来源的前次列表与本次表中编号、型号名称和昨日价格相符。还要人工核规格和条件，两次记录只算同一个来源。 |
| `similar_name_other_id` | 另一个编号的名称去空格后相似。单独查原始型号，禁止拼成一条涨跌。 |
| `changed_name`、`ambiguous_name`、`prior_held`、`price_conflict` | 名称不符、重名、旧条目被暂缓或金额冲突。暂停跨期比较。 |
| `not_checked`、`outside_list`、`id_missing` | 无前一天批次、品类不在清单里或没找到原编号。缺报，不记持平。 |

栏目组先读 `counts`、`post_cutoff` 和一小批同号同名的变化项。只对准备播出的行再读完整原表和前次列表。不要按榜单推算市场涨跌比例。校验值只验证数据是否原样保留，来源与接收时间仍需对照本地采集记录。
