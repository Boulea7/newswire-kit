# 用行业 RSS 查找供需报道和访谈

[可选来源表](../sources/industry.ndjson) 供硬件栏目单独筛查。综合财经流中有大量无关消息。先在小库里查标题、摘要和时间，核实后再选题。

| 来源 ID | 适合寻找的线索 | 核实要点 |
| --- | --- | --- |
| `wallstreetcn`、`chinanews-finance` | 华尔街见闻的研报转述、中新网财经的产业消息 | 分开记录媒体发布时间和报告日期。标明转述层级，保留预测条件。 |
| `semiconductor-digest`、`eetimes`、`eetimes-tw` | 产能、封装、存储供需 | 两个 EE Times 版本归为同一家族。追溯厂商通稿，翻译和转载同源去重。 |
| `seagate-ir`、`ssd-review` | 希捷公告、The SSD Review 的具体产品评测 | 厂商口径与样品实测各有范围，均不能证明市场成交价。 |
| `no-priors`、`lex-fridman` | 海外高管访谈的节目名、嘉宾和简介 | 记录的是节目发布时间。原话、录制时间、合作或产品发布需另查。 |

## 采集一次

在仓库根目录运行离线合成测试。联网前按[网络说明](network.md)审核地址、代理和站点限制。示例只取两个公开 RSS，不跟随文章、音频附件或简介里的链接。可按需替换来源 ID。复用同一数据库保留缓存、暂停和限流状态。遇到拒绝访问、限流或验证页时停止该站采集。

```sh
python3 -B -m unittest discover -s tests -p test_industry_feeds.py -v
run=$(mktemp -d)
db="$run/news.sqlite3"
python3 -B -m newswire collect sources/industry.ndjson --db "$db" \
  --source wallstreetcn --source no-priors --timeout 30 --interval 12 \
  --out "$run/receipts.json"
cat "$run/receipts.json"
```

逐源核对 `status`、`rows`、`clocks`、`observed` 和 `recorded`。短订阅可能只保留最近几十条。检查多轮回执中有无 `no_overlap`，扩大回看时间无法找回从未抓到的条目。更多说明见[采集回执](source-manifest.md)。

## 不预设公司名或事件标题

下面用当前时间作排他截点。复查旧版时，把 `cutoff` 换成当时带时区的截点。用标题和摘要查存储关键词，英文缩写允许紧邻汉字。访谈近七天的所有标题都保留，嘉宾和简介里有时找不到关键技术名词。直接查本地账本可以避开打包时的条数和字节限制。

```sh
cutoff=$(python3 -c 'from datetime import datetime, timezone; print(datetime.now(timezone.utc).isoformat())')
python3 -B - "$db" "$cutoff" <<'PY'
import re, sys
from pathlib import Path
from newswire import ledger

terms = re.compile(r'存储|内存|記憶體|半导体|半導體|芯片|DRAM|NAND|HBM|SSD|memory|semiconductor', re.I)
with ledger.connect(Path(sys.argv[1])) as db:
    for row in ledger.window(db, "hardware", sys.argv[2], hours=168, view="live"):
        interview = row["source"] in {"no-priors", "lex-fridman"}
        if interview or terms.search(row["title"] + " " + row["text"]):
            print(row["published"], row["source"], row["title"], row["url"])
PY
```

`live` 要求明确发布、实际抓取、落库都在截点前。七天只用于找线索，按日选题时另查 24 小时窗口。仅作事后核查可用 `history`，注明后见补录。RSS 描述清洗后最多保留 3000 字符，没搜到原话时仍要核对出处。

No Priors 缺少单集链接或只给节目主页时，用订阅地址加 `#` 和 UUID 格式的 GUID 定位 XML 中的条目。片段供本地查找，不保证浏览器能跳转到单集。该源 RSS 邮件格式的 `-0000` 表示可确定 UTC 时刻，发行地时区未知。其他源保持原有时间校验。
