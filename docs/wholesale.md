# 核对显卡、CPU、内存和固态的渠道价

[电脑报价网接口说明](https://diannaobaojia.com/llms.txt)将报价定义为人民币未税渠道参考价。该站通常在北京时间 11 点左右换批。引用需带报价日期、来源和税费口径。渠道观察无法证明零售库存、含税发票、运费、券后实付或成交。

前一天只有行情日报时，用[调价明细核对](wholesale-digest.md)回读已存网页，标记晚到、换编号和旧价冲突。

## 首次运行

在项目根目录用 Python 3.11+，只需标准库。先离线检查，合成测试覆盖 201 行分页、停采、回放、当天修订和跨日比较。

```sh
python3 -B -m unittest discover -s tests -p test_wholesale.py -v
python3 -B -m newswire.wholesale capture --help
python3 -B -m newswire.wholesale replay --help
```

首次联网前核实本机按[网络约定](network.md)允许匿名访问 `diannaobaojia.com`。如果使用本地代理，需信任该代理及其 DNS 策略。本模块只对固定域的 robots、概况、四个品类的列表和指定产品详情发匿名 GET，拒绝跳转和登录。不要添加账号信息。建议在换批后按需运行一次，跨天后再运行下一次。每个目录只写一次。

```sh
python3 -B -m newswire.wholesale capture run/channel-a
```

若 `summary.json` 显示 `stale_source_date`，源站还在报旧价。只保留元数据，等换批后另用新目录。成功后可从本次快照筛选想跟踪的 ID。示例取符合初筛的前五块固态。

```sh
python3 - <<'PY'
import json
rows = json.load(open("run/channel-a/snapshot.json", encoding="utf-8"))["items"].values()
print([(r["id"], r["name"]) for r in rows if r["cat"] == "ssd" and not r["exclude"]][:5])
PY
```

下一个报价日带上前一次成功目录。可选参数 `--watch` 每次跟一个上面查到的产品 ID，最多 12 个，如 `--watch ssd-0123456789`，示例 ID 为虚构。只为当批仍可用的条目取近 30 个历史报价点。若传入同一报价日的目录，会在概况处停下并返回 `already_observed_date`。

```sh
python3 -B -m newswire.wholesale capture run/channel-b --previous run/channel-a
python3 -B -m newswire.wholesale replay run/channel-b --previous run/channel-a
python3 -B -m newswire.wholesale replay run/channel-b --previous run/channel-a --full > run/channel-review.json
```

历史回测追加 `--until 2026-01-03T22:00:00+08:00`，换成实际截稿时刻。两份收据的 `available_at` 都须严格早于它。今天读到的历史序列只能作为追踪材料，不能倒填过去已经掌握的信息。

## 传输中断后怎样保留证据

先查看失败目录中的 `failure.json`。如果只差一部分列表，首次尝试已取回规则和概况，网络在读下一页时中断，可在当日、首个请求开始后 1 小时以内手动续一次。给一个空的新路径，沿用原来的 `--watch` 选择和顺序。首个补取请求须对应上次失败的地址。已收正文和时间原样复制，只有后面的请求会访问网络。普通请求超时预算为 15 秒，续传为 45 秒，仍遵守站点间隔。

```sh
python3 -B -m newswire.wholesale capture run/channel-resumed --resume run/channel-interrupted
```

若所有列表已经齐全，只在请求可选的单品历史时超时，可以直接离线保留目录和已拿到的历史。下面的命令不连网。传入最后一次失败的目录，即使它是续传失败的目录也可以。

```sh
python3 -B -m newswire.wholesale recover-lists run/channel-interrupted run/channel-lists
python3 -B -m newswire.wholesale replay run/channel-lists
```

结果里的 `recovery.watch_incomplete` 为真时，用 `missing_detail` 找到首个没拿到详情的型号。此后尚未访问的历史也未知。不要补点，不要把缺失算成持平。恢复时间由本次操作记入，截稿后恢复不能算进原来的实测覆盖。保留 `prior-failure.json`、`interruption.json` 等随包原始回执，回放会核对对应的失败地址、已收前缀、时间和摘要。

两个命令仅适用于明确的超时、连接断开或响应未读完。HTTP 拒绝、限流、策略禁止、校验失败、报价换批及跨日续传均不可用。续传再次中断时不会自动反复请求。

## 交给 Codex 或 Claude Code

> 先看 replay 打印的小摘要。按品类读 coverage 和 comparison，给出可比数、并集数、涨跌持平各多少、缺样和待核有多少。只开最值得核的几条 ID。逐条核对两天的型号、规格、价差、间隔和来源页。把以下句式补完整，证据不足就留空。
> 「电脑报价网在 ＿＿ 至 ＿＿ 的未税渠道参考价中，＿＿ 个可比条目有 ＿＿ 个下调。＿＿ 从 ＿＿ 元到 ＿＿ 元。零售实付待核。」

- `coverage.total` 是原始 ID 数，`priced` 是有数额的 ID 数，`eligible` 是本期初筛通过数。二手冲新、工包、拆、规格缺失、质保多价和疑似同名型号会暂缓。下架、缺货和电询不计作零元。分类依赖源站文字，未标记成色也不能称为全新。
- `comparison.categories` 的 `union` 按两日 ID 并集计，`comparable` 只数两日都通过且 ID、分类、品牌、名称、规格和备注相符的条目。涨、跌、平三项合计等于该分母。同日复读或修订不计涨跌。跨多个自然日只报区间变化。金额变化榜按绝对值排，最多六条，不能代表行业均价。
- `source_history` 是源站单品历史的末两点，`comparison` 才使用两次独立留存。两者分开看。`delta_1d` 仅相邻自然日有值。图表按真实日期绘制，断日不插值。跨日两份来源均来自同一站点，不能当作两个独立信源。
- `receipt.json` 记录 URL、请求时间、观察时间及响应 SHA-256。原始响应从 `00.raw` 按顺序对应。每次 replay 均核验 `receipt.sha256` 和全部响应，再重算结果。摘要和快照可供查阅，不参与回放。哈希仅防误改，不提供第三方授时或来源认证。
- 401、403、429、robots 限制、混批、重复页、时间错误等会停止采集，见 `failure.json`。请勿绕过限制或频繁重试。官方接口不可用时，可对之前留存的[显卡分类 HTML](quotes.md)单独做离线核对。
