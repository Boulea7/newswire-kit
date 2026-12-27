# 从多张选题卡回到完整原稿

视频编辑可把 verify 的产物交给 [briefcast-kit 的交稿命令](https://github.com/Boulea7/briefcast-kit/blob/main/docs/handoff.md)。让小模型优先返回段号，主编只接收精简的核稿材料。新闻稿需要逐句核对限制、数字单位、条件和时间，不能直接用摘录生成成交结论。

[选题](desk-index.md)的 `focus/evidence.ndjson` 保存账本记录。它可能只有一段摘要，无法恢复分段。另存完整原稿后，用 `reading_bridge` 核对本机账本、稿件与时间，再生成[选段任务](paragraph-jobs.md)。仅供本地复核，Python 3.11 以上，不抓网页、不调用模型、不改数据库、不发布。

## 离线跑两篇

以下在仓库根目录同一终端运行。文中品牌、时钟和核对记录均为虚构。在真实流程中应于取得原文时独立保存段落和摘要值。不可从卡片或账本文字反推段号。

```sh
d=$(mktemp -d "${TMPDIR:-/tmp}/reading.XXXXXX")
echo "$d"
db="$d/news.sqlite3"
python3 -B -m newswire import examples/history.ndjson --db "$db"
python3 -B -m newswire.desk_index build --db "$db" --desk hardware \
  --cutoff 2026-01-03T00:00:00Z --view archive --budget 6400 \
  --watch 星砂 --out "$d/index"
cat "$d/index/index.json"
python3 -B - "$d" <<'PY'
from pathlib import Path
import sys
from newswire.files import read, save
d = Path(sys.argv[1])
board = read(d/"index/index.json")
titles = ["芦湾发布星砂固态硬盘", "蕨谷公布内存样片"]
numbers = {row[3]: row[0] for row in board["rows"]}
save(d/"picks.json", dict(batch=board["batch"], pick=[numbers[t] for t in titles]))
PY
python3 -B -m newswire.desk_index focus --db "$db" --index "$d/index" \
  --answer "$d/picks.json" --out "$d/focus"
cat "$d/focus/evidence.ndjson"
```

模拟本地已存的两份完整原文。第一篇为单段，第二篇比账本摘要长。仅第二篇需要在阅读原件、确认版本后单独记录对应关系。

```sh
python3 -B - "$d" <<'PY'
from pathlib import Path
import sys
from newswire.files import lines, save
from newswire.ledger import fingerprint
from newswire.reading_bridge import original_id
d = Path(sys.argv[1])
a, b = lines(d/"focus/evidence.ndjson")
one = ["星砂固态硬盘的样机容量为 512 GB。第二批样机仅供实验室测试。"]
two = ["内存样片通过 8 小时压力测试。", "这是首轮台架试验。", "试验使用专用电源。", "尚未通过整机认证。"]
first = dict(evidence_id=a["id"], title="芦湾发布星砂固态硬盘", source="reed-lab",
             url="https://reed.example/s1", published="2026-01-02T00:00:00Z",
             observed_at="2026-01-02T00:02:00Z", available_at="2026-01-02T00:03:00Z",
             complete=True, paragraphs=one, body_sha256=fingerprint(one))
second = dict(evidence_id=b["id"], title="蕨谷公布内存样片", source="fern-parts",
              url="https://fern.example/m", published="2026-01-02T13:00:00Z",
              observed_at="2026-01-02T13:06:00Z", available_at="2026-01-02T13:07:00Z",
              complete=True, paragraphs=two, body_sha256=fingerprint(two))
save(d/"originals.json", [second, first])
save(d/"matches.json", [dict(evidence_id=b["id"], original_id=original_id(second),
     url="https://fern.example/m", title="蕨谷公布内存样片", checked=True,
     checked_at="2026-01-02T13:08:00Z")])
PY
python3 -B -m newswire.reading_bridge prepare --db "$db" --index "$d/index" "$d/focus" "$d/originals.json" \
  --matches "$d/matches.json" > "$d/jobs.json"
python3 -B - "$d" <<'PY'
from pathlib import Path
import sys
from newswire.files import decode, read, save
d = Path(sys.argv[1])
job, = read(d/"jobs.json")
a, b = decode(job["messages"][1]["content"])["documents"]
save(d/"answers.json", [dict(batch=job["batch"], items=[
    dict(id=a["id"], core=[1], mechanism=[], limit=[]),
    dict(id=b["id"], core=[1], mechanism=[], limit=[4])])])
PY
python3 -B -m newswire.reading_bridge verify --db "$db" --index "$d/index" "$d/focus" "$d/originals.json" \
  --matches "$d/matches.json" "$d/jobs.json" "$d/answers.json" --lead > "$d/review.json"
python3 -B -m json.tool --no-ensure-ascii "$d/review.json"
```

结果按选题顺序返回。第一篇 `binding=exact`，第二篇 `binding=separate`。第二篇带回第 1、2、4 段，`missing_context=[3]`。按 `evidence_id` 找回 originals.json 对应原稿，从 1 开始读第 3 段。此例只说明台架测试，不能写成整机通过认证。编辑同时查看 focus/checks.json 的来源、转载和版本提示。回复漏选限制也可能通过格式校验。

## 接入自己的稿件

- 准备和校验均使用同一份 SQLite、index、focus 目录、原稿数组及可选核对表。程序只读重建 168 小时窗口，按当前视图比对候选池、卡片和版本的同一笔观察、落库及渠道。缺稿、多稿、重复 ID、账本窗口变化都整批拒绝。只传 `jobs.json` 每批的 `messages` 给隔离读者，回复按批次组成数组。两步的 `--max-bytes` 应一致，默认 48000。文件上限 16 MB。错误退码 2，勿使用重定向留下的空文件。
- 原稿字段照示例，另可有 `modified`。每篇都须声明完整，按原顺序提供非空单行字符串数组，保留段内空格。正文摘要值为对数组的紧凑 UTF-8 JSON 计算 SHA-256，使用 `ledger.fingerprint`。版本 `original_id` 使用上例函数，依次绑定来源、网址、标题、刊发、修改、取得、可用和正文摘要值。缺修改时间用 null。不要用三段摘录、自动断句、标题或拼接的转载补全文。
- 默认两步都省略 `--matches`。来源、标题和网址必须相同，刊发时刻须指向同一瞬间。段间用一个空格连接、连续空白归一后须与账本正文完全一致。短账本不含段界，哈希只能发现已保存数组的变化，无法证明人为声明的完整性。
- 独立长文仅对已明确核对的文章提供 `--matches`。只接受同一来源、网址、标题和刊发时刻，且账本的非空正文必须是更长正文中连续、逐字一致的摘录。核对项绑定双方版本、网址、标题及核对时间。无法确证、仅有标题、摘要改写或换站转载时退出本流程，人工回源。不得批量自动生成真实核对声明。
- 原文要求刊发 ≤ 修改（如有）≤ 取得 ≤ 可用 < 截稿，已知修改不得晚于账本观察。独立核对还需不早于可用和账本观察且早于截稿，live 和 asof 还要求核对不早于落库。全部时间须带秒和明确时区。账本补录、逆序、截止后观察到的版本转人工。archive 和 history 即使通过也只供回放，两者允许本机事后落库。回执的 `observed/recorded/channel` 在 `witness`，原稿的 `observed_at/available_at` 在 `metadata`，时钟不能互相代填。独立原稿不会被登记为现场抓取。结果始终为 `review_only`，不会反写账本。
- 离线回归可运行 `python3 -B -m unittest discover -s tests -p test_reading_bridge.py -v`。
