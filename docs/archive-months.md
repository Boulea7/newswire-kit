# 跨月巡查硬件栏目

月初第一篇稿件发布前，本月归档有时会返回 404。如果窗口还包含昨天，检查上个月对应的独立归档。两个月的状态要分别保留。下面的工具只生成计划和离线验收结果，不访问网络。

## 先按站方时区切分

```sh
python3 -B -m newswire.archive_months pcwatch \
  --since 2026-12-29T00:05:00+08:00 --until 2027-01-01T00:05:00+08:00
```

窗口含起点、不含终点，最长 31 天。使用 `benchlife`、`pcwatch`、`akiba`、`computerbase` 选择 [BenchLife](https://benchlife.info/)、[PC Watch](https://pc.watch.impress.co.jp/backno/top/index202612.html)、[AKIBA PC Hotline!](https://akiba-pc.watch.impress.co.jp/) 或 [ComputerBase](https://www.computerbase.de/)。输出按归档月从新到旧排列。台湾、日本和德国的本地月界不同。德国的夏令时按 IANA 时区库转换。

## 回放一次缺页

```sh
python3 -B -m newswire.archive_months pcwatch \
  --since 2026-12-29T00:05:00+08:00 --until 2027-01-01T00:05:00+08:00 \
  --responses 404,200
python3 -B -m unittest discover -s tests -p test_archive_months.py -v
```

模拟结果为 1 月 `index_missing`、12 月 `received`。这只说明第二页有 HTTP 响应，候选数仍需核对页面内容。将参数换成 `--responses 429`，12 月会变成 `held`，不会索要第二个响应。401、403、重定向、服务异常、超时均不可转为缺页。演练数据带 `simulation`，不得用作采集回执。

## 接入已有采集器

`archive_months.inspect(site, since, until, lookup)` 会按计划逐月调用 `lookup(month)`。由调用方核对[来源与访问权限](network.md)、限速并保留响应原件和时间。只对允许读取的月目录返回真实 HTTP 整数状态。站点禁止、网络异常或页面要求验证时应抛出异常结束该站。遇到 404，只允许继续下一个已在时间窗内的月份。正文 404、非首页分页错误均不能据此判断月目录缺失。

[The Elec 半导体栏目](https://www.thelec.net/news/articleList.html?sc_section_code=S1N2&view_type=sm)可能同时涉及短日期和完整年份。用 `section_date("2026-12-29", date(2027, 1, 1))` 保留原年份。只给 `12-29` 时按栏目最近一个已过去的同月日定位候选。参数是站方本地日期，短日期只适用于近期倒序列表。遇到无效日期、日期冲突或缺年份的旧档，留待复核。列表日期只用来定位文章。

**入稿前**要确认正文时区、发布时间和最后更新时间，按回执可用时间裁剪，再检查标题和正文是否描述同一个动作。空目录、未请求、未读到正文、时间不明与核实后的零条候选分开统计。
