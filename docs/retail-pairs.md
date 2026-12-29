# 缺了一家店，哪些价格还能比较

价目表有三家店。昨天报价 100、110、140 元，今天 105、99、140 元。原来最便宜的店涨 5 元，第二家降 11 元，三家中最低的价格只降了 1 元。若今天第一家打不开，仍可说第二家降 11 元，三家最低价的变化留空。

这条离线命令把同一商品在同一店铺的变化与固定清单的最低价分开算。两项都不证明个人实付或平台最低。所有价格以分为单位。输入和明细留在本机。给模型可先只看终端的计数和缺口原因。

## 从空目录复现

在仓库根目录用 Python 3.11 或更新版本。示例都是虚构商品，样本覆盖单个商品价格消失、整个渠道需要登录、报价不一致和条件不符合。

```sh
umask 077
dir=$(mktemp -d "${TMPDIR:-/tmp}/same-item.XXXXXX")
python3 -B -m newswire.price_rounds \
  --watchlist examples/watchlist.ndjson --boundary 2026-01-03T08:00:00+08:00 \
  --previous examples/witnesses.ndjson --previous-reviews examples/reviews.ndjson \
  --current examples/next-day.ndjson --current-reviews examples/next-day-reviews.ndjson \
  --current-gaps examples/gaps.ndjson --as-of 2026-01-03T10:00:00+08:00 --out "$dir/queue"

python3 -B -m newswire.retail_pairs \
  --watchlist examples/watchlist.ndjson --boundary 2026-01-03T08:00:00+08:00 \
  --previous examples/witnesses.ndjson --previous-reviews examples/reviews.ndjson \
  --current examples/next-day.ndjson --current-reviews examples/next-day-reviews.ndjson \
  --current-gaps examples/gaps.ndjson --plan "$dir/queue/plan.json" \
  --out "$dir/comparison"
```

第一条命令模拟第二轮，清单共 7 项，已核 2 项，暂停 2 项，余下 3 项待查。第二条命令模拟当天窗口结束后的核对，查看 `$dir/comparison/pairs.json`。能比较的两家分别涨 40 元和 11 元。没有一组规格查齐，两个 `floor` 都应为 `null`。不能把未查到的店标为价格不变。例中没有补充调查，实际使用时对比应传完整的两日记录。

## 接入自己的工作流

1. 固定一份[完整清单](../counter/index.html)，同一商品在不同商家各占一行。保存清单及第一轮 [plan.json](price-rounds.md)。每次都传原始清单，不能只传本轮查到的商品。用 `--plan` 核对完整清单摘要、练习模式和边界，防止把复查子集错当成全量。摘要用于比对，不能证明本地记录的真实性或获取时间。
2. 在[手动核价页](check.md)记录自己有权查看的商品信息，按[复核说明](review.md)独立确认。看不到价格时单独记录缺口，不填 0。打开「记录缺口」，默认只记当前商品。只有整个入口都不可用时，才选同平台同渠道。京东网页受限与京东 App 受限分开记录。需要本人处理的登录或验证留给本人，不自动重试。
3. 导出读数、复核和缺口文件。每次下载包含本批已有全部记录。撤销后重新导出，使用新版本，不把同一批多个版本拼接起来。没有观察或复核时对应参数传空文件。缺口可选，前一窗口用 `--previous-gaps`，后一窗口用 `--current-gaps`。已有缺口就一起传入。别把客户、账号、凭据、截图或订单信息放入任何文件。
4. `--boundary` 为两个窗口分界，须带时区。跨日比较取此前和此后各 24 小时，含起点、不含终点。两次读数和独立复核均须在对应窗口内。例子是早八点到次日早八点，收盘核对须在次日早八点后运行。命令不检查当前墙钟，提前运行只是预览。[优先复查](price-rounds.md)允许使用此前 72 小时的线索，这里只接受相邻两天，需从原记录分别取出对应时段。避免把后来才确认的报价补进早先的日报。
5. 只在本地读明细。每个 `samples` 条目对应一个清单编号，`before` 和 `after` 记录两侧状态。有 `held` 的条目不出差额。只有同地区、同店、同 SKU、同版本、同件数、同选项，运费和条件来源一致，普通国行单件双读复核通过，且两次取样之间无断档，才有 `delta_fen`。有价且 `delta_fen=0` 才能说持平。没有资格判断的价格、活动、个性优惠和回填记录不参与比较。
6. 每种规格要清单里所有条目都能逐店比较，并且条件来源相同，才报告该组 `floor`。`switched` 表示前后两次最低价的店铺集合没有交集，不表示前一家也降了价。一个规格如果只跟踪一家，最低价也只说明那一家。即使每项都有效，也只比较两次观察的末值，不能证明期间一直有货或全天最低。

## 缺口如何传递

[缺口样例](../examples/gaps.ndjson)是一行一条的 JSON。版本 2 记录 `practice`、`platform`、`channel`、`watch`、`observed_at`、`reason` 和 `product_sha256`。练习和个人记录不能混用。单件的摘要取完整清单行，键名字典序，UTF-8，紧凑 JSON。单件可以记录无货、选项不符、价格隐藏、找不到商品。登录、验证、拒绝、限流和网络故障既能记单件，也能明确记整个渠道。整渠道的编号和商品摘要均为 `null`，适用于原始清单内该平台和渠道的全部商品。

- 记录缺口会中断未完成的第一笔读数。恢复后两次读数都应晚于缺口。新的有效观察能恢复当前价格，发生中断的跨日变化仍留空。
- 只要当前窗口最近一次缺口未被新双读解决，优先复查工具就把该条放在 `paused`，不再列入本轮队列。上期缺口仅表明缺历史，不能据此判断平台已经恢复。恢复访问前须遵守原有暂停条件。
- 没有回执就无法知道查过没有。分配复查顺序可以参考 72 小时内的旧线索，日差不能。缺少任何一侧时不沿用旧数。
