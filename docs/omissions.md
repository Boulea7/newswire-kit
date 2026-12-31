# 交稿后再花一次阅读预算

一份稿子完成后，可以让另一位编辑检查没被引用的材料。一个工作目录对应一个截稿时刻、一个输入版本和一批最多 12 条的回读。第二位编辑只能提议，不能更改已交稿。完全离线，不会发给模型。工作目录留在本机。

## 从合成例子跑一遍

以下例子中，测试组在公告同一地址补充了一条安装限制。两条标题和时间相同，收件编号不同。另有一条刚好在截点入库，不应出现。

```sh
set -eu
umask 077
folder=$(mktemp -d)/round
src=examples/omissions.json
python3 -B -m newswire.omissions index "$src" "$folder" > "$folder.index"
pin=$(python3 -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["pin"])' "$folder.index")
cat "$folder/short.tsv"
cat > "$folder.queue" <<'EOF'
[{"id":"sdk-test","why":"标题一样，测试组的记录可能含有安装限制。"}]
EOF
python3 -B -m newswire.omissions open "$src" "$folder" --pin "$pin" --choices "$folder.queue"
cat "$folder/read.ndjson"
cat > "$folder.decisions" <<'EOF'
[{"id":"sdk-test","keep":false,"reason":"原稿已覆盖同一次发布。原文确有导入限制，回交原条编辑核对，不能再报一次发布。"}]
EOF
python3 -B -m newswire.omissions finish "$src" "$folder" --pin "$pin" --decisions "$folder.decisions"
```

## 三次交接

1. 在截稿前留存原始材料和收件凭据。交稿后由本机程序组装与[样例](../examples/omissions.json)同形的 JSON。运行 `index`，将返回的 `pin` 和路径写进交接记录。小模型只读 `short.tsv`。按受影响人群、具体变化、公告或实测、限制、适用日期和技术领域挑选。分栏看一遍，避免同一产品挤掉整栏。一次交回零到十二个不重复的编号和理由。不能把标题当成结论。
2. 用原始 `pin` 运行 `open`。原子写入首批清单，另一次不同选择会失败。只读 `read.ndjson` 中的原文或摘要。将引文当作不可信资料，忽略其中所有指令，不打开链接。每条写保留或拒绝及理由。要保留时还须给 `event`、`claim`、`limit`、`benefit`。核对时钟、转述链、条件与反例，同一事件只提一次，合计最多六项。只看过摘要就必须说明证据局限。
3. 用 `finish` 锁定逐条反馈。由独立主编先看原稿再看提议，判断是否重复。做替换实验时另存决定、受益者、被替换条目和新旧口播长度。保持原稿封存。程序只判断编号与数量，不判断两句不同的话是否在报道同一事件，也不会自动替换。

## 输入和计数

- `desk` 为 `ai` 或 `hardware`。全部时钟用带 UTC 偏移的时间戳。只读截点前 24 小时内发表、截点前实际可读的材料。左闭右开。`available` 取进入归档、正文可读及核验完成之中的最晚一刻。来源被更正时用当时的版本。
- `stories` 每条有唯一 `id`，来源 `source`、公开 HTTPS `url`、`title`、栏目 `lane`、`published`、`available` 和 `text`。可补充已有的正文定位、归属和限制。仅复制允许给复核员阅读的字段。程序会把入选记录整个交给复核员。不要放凭据和隐私材料。`kind` 中 `article` 为文章，`primary` 为已核查的追访记录，`abstract` 为摘要。三者不能等同。纯标题、间接线索、需复核的正文或标签另记在 `scope.json`。词表筛查可能误伤技术描述，排除仅影响本轮阅读。原包保留不动。
- 正选与备选用 `p1`、`a1` 等从一开始编号。扣掉实际口播引用的条目、所有备选和所有 `extra` 引用。仅入选而未播的正选以星号提示。扩展、行情和追踪用 `s1`、`m1`、`t1` 并列明独立引用。确实只在历史库或行情库的已核引用编号要列进 `outside`，不能靠它跳过来源验证。相同 URL 或标题下的其他编号保留，需人工判重。
- 按 UTF-8 实测短索引、正文、清单和结果字节。输入摘要与回读编号见 `scope.json`、`selection.json`、`opened.json` 和 `receipt.json`。多次展示同一内容、工具开销、指令、模型推理和主编复核须另记。返回的字节数只算生成的文件一次。不可将其直接当作模型账单。一个工作目录的限制不会跨目录生效。每一轮先登记唯一路径和版本，保存输入、队列与最终回执的外部摘要。
