# 用两轮核价找出需要回看的店铺

如果需要决定优先补哪家平台，先用[历史表格回算漏报](platform-loss.md)，按品类比较增加相同列数的结果。历史表格只用于评估，不能填入当日报价。

这条离线命令适合日常维护同一批商品。冷启动时逐个核对，已有历史后先查最近较便宜的渠道。若发现最低价可能上涨或第一轮没查齐，再把同款其余店铺列出来。涨价有时只是原先的低价商家暂时看不到了。

**命令只排队。** 不访问店铺，不登录，不执行定时任务，不会据此填写今日报价、发出提醒或计算跨店涨跌。

## 用虚构商品做一次演练

在仓库根目录用 Python 3.11+。工作目录只放在本机。

```sh
umask 077
dir=$(mktemp -d "${TMPDIR:-/tmp}/price-check.XXXXXX")
python3 -B -m newswire.price_rounds \
  --watchlist examples/watchlist.ndjson --previous examples/witnesses.ndjson \
  --previous-reviews examples/reviews.ndjson \
  --boundary 2026-01-03T08:00:00+08:00 --out "$dir/first"
: > "$dir/empty"
python3 -B -m newswire.price_rounds \
  --watchlist examples/watchlist.ndjson --previous examples/witnesses.ndjson \
  --previous-reviews examples/reviews.ndjson \
  --boundary 2026-01-03T08:00:00+08:00 \
  --current "$dir/empty" --current-reviews "$dir/empty" \
  --as-of 2026-01-03T12:00:00+08:00 --out "$dir/second"
python3 -B -m unittest discover -s tests -p test_price_rounds.py
```

第一轮分出两种规格，7 件中排入 6 件，延后 demo-1。第二轮故意提供两个空文件，表示本次仍未取得有效记录。两个规格都要扩查，7 件均在待查清单。若还没有历史，可把第一轮的两个观察文件均换成空文件。练习时不要把测试和个人记录混在一起。

## 换自己的清单

1. 先按[核价记录说明](retail.md)准备完整清单和独立复核记录。用平台允许的手动观察或有权使用的导出。**不要上传账号文件、截图、优惠码或收据。** 只在本机保存处理后的字段。
2. 固定本轮开始时间 `--boundary`。它是分割点，不是今天结束的时刻。把起点之前 72 小时内的观察和复核分别放进 `--previous`、`--previous-reviews`。只用当时已经拿到的资料，两份输入固定后不要补改。按[观察与复核的格式](../examples/witnesses.ndjson)提供一行一个 JSON。旧版观察缺少商品绑定时需要[对应的复核](../examples/reviews.ndjson)。历史回填、资格不明、过期、价格冲突、未完成复核等均不能给商品排序提供有效价格。
3. 用全量 `--watchlist` 跑第一轮。把新目录的 `watchlist.ndjson` 导入[本机核价页](../counter/check/index.html)。核对当前选项和价格。遇到登录、拒绝访问、验证或限流时保留缺口，不绕过也不自动重试。授权缺失不作库存判断。
4. 第二次仍给原始完整清单及同一份历史，另给本轮独立的 `--current`、`--current-reviews` 和带时区的 `--as-of`。收据和复核时间都须在本轮开始至该时刻之间，含起点不含终点，最长 24 小时。两轮不能共用证据 ID。两次输出目录必须不同，命令拒绝覆盖旧文件。第二轮已确认的商品从排队清单移除。仍未解决的条目保留，出现禁止访问的条目只作为缺口。
5. 给模型只传终端输出的计数便可。需要排查时在本机按 `plan.json` 的 `first`、`queue` 和 `reasons` 查看编号。状态 `expanded` 表示需要扩大复核的规格数，可能已没有其他可查商品。`current` 只记已取得有效观察的商品数。`deferred` 没查，不能算作持平或无货。`practice` 指示虚构清单。

有访问失败时，按[缺口和同店跨日核对](retail-pairs.md)把同一时段的 `--previous-gaps` 与 `--current-gaps` 分别传入。已明确记录且当前仍未解决的缺口会移到 `paused`，不在本轮重复排队。清单中只有部分规格查齐时，保留每店独立结果。

## 怎样选

- 仅限国行单件。按地区、型号、容量、品牌、版本、件数与已选规格原文严格分组。平台、店铺、渠道、商品与 SKU 编号仍逐件保留。不同平台描述不同时宁可拆开。清单本身若把不同料号写成同一选项，需要先纠正清单。
- 同组选最近有效报价较低的两个平台，以及与最低价格相差不超过 5% 的平台。选中平台的其他店铺也查。可用 `--near-bp` 调整，500 基点等于 5%。同价按平台名排序。没有可用记录的条目补查。以起点在上海的日历日期和规格编号错开轮查，每个规格每三天有一天全查。
- 第一轮缺项或当前观察最低高于历史提示值时，第二轮补查同组未确认的所有条目。不同时间与渠道保存的旧价格只用于分配注意力。第二轮有时会多查，仍会漏掉暂未查到的降价。
- `plan.json` 的 `watchlist_sha256` 用于本机检查两次清单是否一致。它不能证明来源可信或当时已获取。实际发布走[同店零售核对](retail.md)与[提交前条件核对](retail-checkout.md)，同时列明两天的有效门店数。不要把观测范围改变造成的低点变化描述成市场涨跌。需要独立抽查时保留[盲抽轮换](panel.md)。
