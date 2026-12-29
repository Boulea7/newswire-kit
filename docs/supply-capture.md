# 从硬件看板核到具体型号

先看 [报价分工](price-sources.md)。本工具只访问铭瑄、佰维各自的公开页和航业算力的四个品类及所选型号，不会点进电商或读取登录态。店铺关系、挂牌、在售和成交分别取证。

## 先看访问范围

在仓库根目录用 Python 3.11+。默认只打印清单，带 `--live` 才会通过 HTTPS 各取一次。只使用新目录，示例目录名可换。保留 `run/` 下的私有存档，别公开原网页。测试使用内置合成页，可完全离线运行。

```sh
python3 -B -m newswire.supply_capture stores
python3 -B -m newswire.supply_capture boards
python3 -B -m unittest discover -s tests -p 'test_supply*.py'
```

## 一次读四张表，按编号核详情

```sh
python3 -B -m newswire.supply_capture boards --out run/boards --live
python3 -B -m newswire.supply_capture menu run/boards --find '9100 Pro 2T' '14600KF' '5080'
```

菜单只给行号、型号、品类和板块日期。关键词取并集，忽略大小写、全半角和标点，最多展示 36 行。命中行太多时改用具体的容量或型号重查，重查不用联网。板块可能仅展示前 200 行。菜单没有的型号不能判为缺货。多条写法相近的记录需要分别打开，不能按搜索词合并。

将输出里的 `board_pin` 和实际行号填入下例。两个编号仅作示范。再看一遍预览，确认所选行与网址后才加 `--live`，每批最多 12 页。

```sh
pin='替换成菜单里的完整 board_pin'
python3 -B -m newswire.supply_capture details run/boards --pin "$pin" --refs b1:35 b1:109
python3 -B -m newswire.supply_capture details run/boards --pin "$pin" --refs b1:35 b1:109 --out run/details --live
python3 -B -m newswire.supply_dates run/boards run/details --day 2026-12-29 --audit
```

用实际观察日替换示例日。先看 `failures`、`available`、`known_by_day_end` 和 `check_other_rows`，再看 [详情报价日、税别及更新时钟](supply-dates.md)。回测必须按真实截点另传 `--cutoff`。选择过的详情只能搭配原来那批板块。保留原页，即使同名同价也不能证明店铺或报价样本没换。

## 另查厂商给出的商城入口

```sh
python3 -B -m newswire.supply_capture stores --out run/stores --live
python3 -B -m newswire.maker_stores run/stores --cutoff "$(date -u +%FT%TZ)"
```

[店铺清单](maker-stores.md)只供查找。页脚的伙伴关系不能证明店主身份。到手价另用[本机逐规格核价](retail-checkout.md)，保留地区、变体、活动门槛与复核时间。

## 访问与失败

先检查站点的 robots.txt，同站顺序读取，间隔至少 3.5 秒，并遵守更长的站点间隔。遇到拒绝、非预期内容、跳转、限流或传输出错就停止该站后续页面。不会自动重试。保留请求状态、原始摘要、批次意图和整批可用时间。遇到限流请看 `requests.json` 的 `retry_after`，权限问题交给站点本人处理。不要更换身份或绕过限制。未写完整 `integrity.json` 的批次不能用于回测。缺口要计入报告。
