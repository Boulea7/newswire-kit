# 显卡挂牌价与二手均价

[成都显卡一号店行情中心](https://cdgpu.cn/market/)有按型号、容量拆分的公开行情。目录里的「全新显卡最近报价」也能给出没有详情链接的 Radeon 报价。详情页把全新挂牌价和二手成交均价分开，行内写明二手统计天数。两张表均记为同一个来源。页面没有提供原平台的逐单证据、样本量、店铺券、结算金额或全部缺报原因。

适合回答「这个行情页的同规格均价怎么动」「哪些型号值得回到商家页面核实」。四平台当日最低价、某店实际库存和个人到手价仍需查看[本机核价](retail-checkout.md)。不要用这里的价推算优惠，也别把二手均价变化说成所有商品一夜降价。

## 离线验收

```sh
python3 -B -m unittest discover -s tests -p 'test_market*.py'
python3 -B -m newswire.market_quotes --help
```

## 单次采集

在允许访问时运行。先取 robots.txt 和行情目录，只跟随目录中的消费级 RTX 行情链接。默认最多 12 个详情页，可选 1 到 32。按站点顺序收录，数量上限会影响较老型号的覆盖。逐页串行，收到上一页后至少间隔 3 秒。出现拒绝、访问验证、错误或不支持的 robots 策略时停下，保留已到手的部分。不要并行、循环重跑或绕过验证。查看 receipt.json 的 reason、最后一条状态以及可能的 retry_after，失败时不要假设未抓到的型号价格不变。

```sh
umask 077
work=$(mktemp -d)
python3 -B -m newswire.market_quotes capture "$work/batch" --limit 24 > "$work/pin.json"
cat "$work/pin.json"
```

将输出中的 sha256 与封卷时间一起保存在观察库之外。校验能发现文件改动，不能独立证明本机时钟准确。原始网页、回执和私人核价证据只留在本机。

## 回放给两级 Agent

下面取采集结束时的 UTC 截止点，查看中国时区当天的报价。正式日报把截止点替换为发布前预先设好的带时区时刻，并且在该时刻之前完成采集。

```sh
pin=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["sha256"])' "$work/pin.json")
until_time=$(python3 -c 'from datetime import datetime,timezone;print(datetime.now(timezone.utc).isoformat())')
day=$(TZ=Asia/Shanghai date +%F)
read_market() {
  python3 -B -m newswire.market_quotes replay "$work/batch" --sha256 "$pin" \
    --cutoff "$until_time" --day "$day" "$@"
}
read_market --coverage > "$work/coverage.json"
read_market --digest > "$work/desk.json"
read_market > "$work/evidence.json"
```

- 初筛模型只看 desk.json。按型号、序列、平均天数区分。金额和变化均为人民币分。空白变化不可作零处理。`new` 是挂牌，`used` 是二手统计。`pair` 表示同口径且有前一自然日，`one` 表示缺前一日，`window_changed` 表示平均窗口变化。滚动窗口重叠，不能把差值解释为当日成交均价的涨跌。
- 终审按型号和序列展开 evidence.json，回查 origin、observed、历史日、口径、冲突和缺报。列表与详情同日不同价或没有可核对的同日时，暂停使用对应的全新序列。二手序列独立评估。未展示的日子保持缺失。出现 held 先复查页面结构。部分成功可读，不能据此宣称覆盖完整。
- 两个时间分开。day 选择报价日，cutoff 按实际页面保存完成时刻截断，等于截止时刻的页面也排除。历史报价在截稿后才读到，只能用于事后核查。不要向盲测编辑传递回执、后读资料或仓库文件。

## 数据没变，还是网页没更新

先比 `latest` 里每种口径的历史可见型号数 `in_history`、当日报价数 `on_day` 和最近报价日 `last`。如果有 24 款历史二手记录，今天只有 0 款，日报应写今天没有新报价。旧字段 `unquoted_series` 会把只有挂牌的型号也算进缺二手报价的数量里，不宜直接算缺报率。

`--coverage` 按日期、挂牌或二手、平均天数分组。`quoted` 是当天报价数，`pairs` 只数前一自然日也有同口径的型号，`unchanged` 是其中金额相同的数量。没有记录的整天不会生成占位行。缺一天不跨天算涨跌。

当一组至少可比 10 款，且至少九成报价重复，标记 `check_repeat`。这是编辑复核提醒，无法证明停更，也可能是市场整体稳定。如果一对报价的任一端在提醒日，`--digest` 中该组全部可比行的状态改为 `check_repeat`，变化留空。原始金额、时间和可复算的差额仍在完整回放中。不要将被筛掉的样本视为持平或从历史回测分母中删除。

阈值来自历史样本探索，未在新一日独立验证。当天只有一个站时，先报告该站同口径的读数。检查另一种口径前，先读[报价来源分工](price-sources.md)，把平台估价、算力租赁和实物显卡区分开。
