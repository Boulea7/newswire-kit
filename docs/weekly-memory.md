# 从同一张周表读出本周价、上周价和周内区间

[CFM 内存条](https://www.chinaflashmarket.com/price/ddrchannel)和[CFM 固态硬盘](https://www.chinaflashmarket.com/price/ssdchannel)使用渠道市场的美元报价。页面注明北京时间周二 11 时更新，法定节假日不报价。上周一列指上一个报价周。报告上一个报价周时不要自行补一个相隔七天的日期。

## 复现

使用 Python 3.11 以上标准库。在仓库根目录执行，先跑纯离线示例。

```sh
python3 -B -m unittest discover -s tests -p test_weekly_memory.py
python3 -B -m newswire.weekly_memory replay --help
```

确认[网络配置](network.md)允许访问 www.chinaflashmarket.com，换批后选一个新的空路径。工具只取 robots.txt 与两张公开渠道表。串行读取，不登录、不跳转，也不访问单项历史或购买页面。限流、权限、版式或来源规则不符时停下，在本地保留原因。失败时也查看 capture 返回的 sha256 和目录中的 receipt.json。

```sh
set -e
d=$(mktemp -d)
python3 -B -m newswire.weekly_memory capture "$d/snapshot" > "$d/proof.json"
pin=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["sha256"])' "$d/proof.json")
cutoff=$(python3 -c 'from datetime import datetime,timezone; print(datetime.now(timezone.utc).isoformat())')
python3 -B -m newswire.weekly_memory replay "$d/snapshot" --sha256 "$pin" --cutoff "$cutoff" --digest
```

上例模拟采集后立刻截稿。正式日报预先确定带时区的截稿时刻，按该时刻回放。请保留采集时的回执摘要。文件校验只能发现副本变化，不能证明网站所报价格真实。

## 阅读顺序

1. 看 `missing` 和 `aligned`。两页都在截稿前存完、且注明同一周报价时，后者才成立。缺一页保留另一页，不能合计成市场均值。归档后遭篡改会使整批验证失败。为避免泄漏，快报不带截稿后发生的错误详情。
2. 查看每页的 `quoted`、`saved` 和 `freshness`。仅最近 24 小时内发布的周表在短版 `cards` 中有数字。过了一天保留来源和行数，满一周后提醒复核时间。完整回放去掉 `--digest`，保留旧报价。节假日或停更均不填零。
3. 数字都用**美分**。短版每行是规格、本周价、涨跌额、周低点、周高点。完整行还有上个报价周、单品引用和页面摘要。每行的金额、百分比、单位、区间、规格与链接均须通过校验。表中出现新列、其他币种或者不认识的规格，先人工检查。
4. 例如模拟数据从 100 美元变到 101 美元，周内 96 到 103 美元，短版四个数字为 10100、100、9600、10300。即使本周和上次同价，区间也可能很宽。两张表来自同一机构。只能说明对应容量和接口的渠道行情。不能作为某品牌 SKU、国内某家电商到手价或内存原厂合约价格的证据。

若要比较其他报价，请看[不同来源的用法](price-sources.md)。
