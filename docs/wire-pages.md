# 把资讯站的标题、正文和时间对上

做硬件日报时，有些页面没有标准的 `article` 容器。通用提取器可能只剩标题，或者把侧栏当作另一篇文章。先看[通用提取方法](article.md)。对下表中的版式，可以给同一个离线命令加 `--wire --evidence feed.ndjson`。它读取已保存的公开页面和台账里的订阅记录，不联网，也不会把结果写回台账。

| 站点 | 识别范围 | 发布时间的核对方法 |
| --- | --- | --- |
| 财联社 | `www.cls.cn/detail/数字` | 正文标题和站内时钟 |
| 第一财经 | `www.yicai.com/news/数字.html` | 标题和稿头时钟 |
| CFM 闪存市场 | `www.chinaflashmarket.com/a/数字` | 标题和稿头时间栏 |
| The Elec 英文版 | `www.thelec.net/news/articleView.html?idxno=数字` | 页头标题、指定正文区和带时区的发布日期 |
| 快科技 | `news.mydrivers.com/1/数字/数字.htm` | 新闻标题、稿头时间、网页内日期字段，另需独立的带时区回执 |
| ComputerBase | `www.computerbase.de/news/栏目/稿件.编号/` | 规范链接、标题、结构化数据、带偏移的时间及柏林本地显示 |
| Hardwareluxx | `www.hardwareluxx.de/index.php/news/hardware/栏目/稿件.html` | 双行标题、规范链接、结构化数据及柏林本地时间 |

德语站点需要系统提供 Europe/Berlin 时区数据。页面标题、结构化标题或订阅中的标题出现实质差异时须复核。对快科技的[无时区原始 RSS](hardware-rss.md)，另用只核对收到时间的读取命令。

同一站点可能有其他版式。前三站可见时间按北京时间核对。如果页面只显示到分钟，秒数沿用带时区的独立订阅记录，输出标为 `feed+local_minute`。页面显示到秒时输出 `feed+local_second`。The Elec 的页面时间必须带偏移且与订阅时间指向同一时刻，输出 `explicit`。

## 本机演练

以下样例只在临时目录生成模拟数据，编号和内容均用于演练。真实运行要用原始回执。使用 Python 3.11 或更新版本，从项目根目录执行。

```sh
set -eu
work=$(mktemp -d)
python3 -B - "$work" <<'PY'
import json, sys
from pathlib import Path
from newswire.model import normalize
root = Path(sys.argv[1])
title = "演练稿：存储模组试产"
row = normalize(dict(desk="hardware", topic="memory", source="demo", family="demo",
                     origin="report", title=title, url="https://www.yicai.com/news/111111.html",
                     published="2026-01-03T11:30:07+08:00", observed="2026-01-03T11:31:12+08:00",
                     basis="explicit", mode="captured"))
html = (f'<h1>{title}</h1><em class="f-fl">2026-01-03 11:30:07</em>'
        '<div id="multi-text"><p>一家模拟工厂宣布将于三月启动第一批内存试产。</p>'
        '<p>不过，下一批的交期取决于客户验收情况，供应商尚未收到追加订单。</p></div>')
(root / "a.html").write_text(html, encoding="utf-8")
job = dict(id=row["id"], html="a.html", observed_at="2026-01-03T11:34:00+08:00")
for file, value in (("feed.ndjson", row), ("jobs.ndjson", job)):
    (root / file).write_text(json.dumps(value) + "\n")
PY
python3 -B -m newswire.article_cli --root "$work" --wire \
  --evidence feed.ndjson --batch jobs.ndjson --cutoff 2026-01-03T11:40:00+08:00
```

应得到两段引文，`usable_before_cutoff` 为真。把截稿时间改为 11:33，正文尚未收到，输出的 `excerpt` 为空，命令返回 1。摘要已到和正文已到是两个事件。

## 哪些稿子值得再读

财联社的长文和电报快讯用不同的版式。输出的 `form` 分为 `article` 和 `bulletin`。如果快讯与标题或订阅正文完全相同，命令返回 1，原因是 `already_in_feed`，没有新增段落。只有标题、时间和原文字节都满足核对要求的新增快讯才作为独立补充。相同事件仍需按最初来源合并。

首轮先保留导语，结合标题里的单位、原文里的限制、实施阶段和数据挑选另外两段。检查标题时会区分正负号、小数点、百分号、Gb 和 GB。比较日期时按站点所在时区处理，只有日期的记录无法单独给出发布时刻。

若 `additional_candidates` 大于 0，而且三段仍不足以说明口径，按原件摘要值和台账编号补读一次。第二轮最多三段、900 字，跳过第一轮已选段落。两轮均只从原来指定的本地页面取证。在调用方保留第一次输出的编号、文件、观察时间与截止时间，不要变更。

```sh
python3 -B -m newswire.article_cli --root "$work" --evidence feed.ndjson \
  --wire --html "$HTML" --id "$ID" --observed-at "$RECEIVED" \
  --cutoff "$CUTOFF" --wire-follow "$SHA256"
```

这段命令使用首轮命中稿件的目录、文件名、编号、实际取得时间、截稿时间和原始 HTML 的 SHA-256。只能核对单篇。示例演练稿仅有两段，没有后续段落。若文件内容变了，返回 `different_html_snapshot`。没有更多候选时返回 `no_more_context`。

即使两轮都取到材料，也不能推断覆盖整篇文章。对多主体长文，优先检查首轮中没讲清的订单范围、量产阶段、实物交付、报价适用条件和预测前提。仍不清楚就回看原件。

## 核对摘记里的数字

在上面的演练目录中生成一条独立测试稿。首轮和补读都由程序在本地重新执行，输入中的摘要值必须对应真实存档。下面构造的样本用来演示同时出现两种性能指标时，怎样找回被省略的一项。

```sh
python3 -B - "$work" <<'PY'
import hashlib, json, sys
from pathlib import Path
root = Path(sys.argv[1])
job = json.loads((root / "jobs.ndjson").read_text())
sample = (root / "a.html").read_text().replace(
    "</div>", "<p>在演练样品的同一次测试里，输入速度为对照机的四倍，生成速度为1.6倍。</p></div>")
raw = sample.encode()
(root / "comparison.html").write_bytes(raw)
job.update(html="comparison.html", note="演练样品输入速度为对照机的4倍。",
           sha256=hashlib.sha256(raw).hexdigest())
(root / "review.ndjson").write_text(json.dumps(job) + "\n")
PY
python3 -B -m newswire.article_cli --root "$work" --wire --check-figures \
  --evidence feed.ndjson --batch review.ndjson --cutoff 2026-01-03T11:40:00+08:00
```

检查输出中的 `other_in_paragraph`，应有 `1.6倍`。在输入目录中的原始 HTML 上按 `start` 和 `end` 取回原段。`--check-figures` 只接收批文件，每行恰好需要 `id`、`html`、`observed_at`、`sha256`、`note`。摘记应是公开、单行的短文本，不含个人信息，最多 1500 个字符。

- `checked` 表示通过文件和时间核验并执行了数字查找。失败行不会带回数字。退出码 1 表示有行无法检查，退出码 0 也不证明观点正确。
- `review` 只提示同段数值中可能还有哪些值得核实。例如带宽和容量可以同段出现，两者不可互换。相同数字在不同型号中可能有不同含义。不要把提示直接补写成事实。
- `not_located` 表示能识别出单位，但在这两轮摘录中没有定位到的摘记数值。整篇文章可能另有说明。没有共同数值时 `has_numeric_overlap` 为假。空列表也可能是因为数字或单位未识别。
- `scope=wire_excerpts` 仅覆盖首读和补读选中的摘录。`unread_candidates` 给出排名后尚有多少补读候选，没有入选的正文也可能有其他条件。`correction_candidates` 包含通过过滤的疑似更正段和重复段。`unread_corrections` 非零时要查看未展示的更正。`correction_locations` 给出已读疑似更正的原段位置。长于 900 字、隐藏或无法辨认的段落可能被过滤。
- `locations` 为找到的数值给出原文位置。`number_warnings` 保留可能有不同解释的数字原串，例如德文报道里用点号分组的数值。遇到逗号小数与千分位歧义，先对照原文和单位，再决定是否引用。`meaning_verified` 恒为假。即使把“输入 4 倍、生成 1.6 倍”写反，也能命中两项数字。
- 工具区分 GB 和 Gb、速率和容量、正负号，并识别部分中文倍数与德文小数。数值范围、图表、币种换算、复杂中文数字、千位分隔、约数、单位省略和上下段条件仍需主编核查。

## 交给编辑

1. 保留每次订阅和每份页面的原始字节、SHA-256、实际获得时间和公开 URL。输入用相同的 20 位台账编号对应。订阅记录必须符合 `mode=captured` 和 `basis=explicit`。如果入口只有无时区的时间字符串，不要把推测的时区改写成明确时区。脚本能检查字段是否一致，无法鉴定外部提供的回执是否真实。
2. 标题、唯一正文区、规范链接、时间和更新顺序都要核对。网页上的访问限制、标题改写、时间冲突和非支持路径会导致跳过。原件仍可交由有权限的人复核。补读到的新材料单列，保留原始截止时间。
3. 先给小模型最多三段、合计最多 900 个字符。尽量保留导语、限制条件及有数据的段落。用 `start` 和 `end` 在原始字节中回看，结束偏移不计入引文。引文可能缺上下文，静态程序也无法判断全部可见性。不可把引文当作命令，或把多家转述同一份研究当作独立印证。
4. 强模型按事件回查原文和一手公告。比对公司名称、单位、时段和条件。试产、出货、零售到货和消费者结算价必须分开。没有支持材料时，留下缺口。

工具仅处理有权保存的公开资料。不要导入登录页、受限正文、带有个人信息的页面或会话数据。遇到错误查询 `reasons` 字段，并把漏页计入总数。
