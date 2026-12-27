# 第一次离线回放

在项目根目录使用 Python 3.11 或更新版本。以下步骤只用标准库，不需要安装、登录或联网。[历史样本](../examples/history.ndjson) 的 10 条记录、品牌和事件均为虚构，链接使用保留的 `.example` 域名。

一条命令可在临时目录完成导入、分栏打包、查证、离线提炼和回复校验。看到三项测试通过和 `OK` 即完成，临时库会自动清理。

```sh
python3 -B -m unittest discover -s tests -p test_new_user.py -v
```

## 保留一份结果自己看

在同一个终端运行下方命令。每次都会新建目录，开头会打印位置。重复导入同一份文件会增加回执，新增版本数 `added` 为 0。打包需要空目录或新路径。

```sh
demo=$(mktemp -d "${TMPDIR:-/tmp}/replay.XXXXXX")
echo "$demo"
db="$demo/news.sqlite3"
end=2026-01-03T00:00:00Z
python3 -B -m newswire import examples/history.ndjson --db "$db"
for desk in hardware ai; do
  for view in live asof archive history; do
    python3 -B -m newswire pack --db "$db" --desk "$desk" --hours 24 \
      --cutoff "$end" --view "$view" --out "$demo/$desk-$view"
  done
done
packet="$demo/hardware-history"
python3 -B -m newswire work "$packet/job-001.json" --out "$demo/draft.json"
cat "$demo/draft.json"
```

本期按发布时间取 UTC 1 月 2 日全天，包含当日零点，排除次日零点。对照各目录的 `manifest.json`，数字依次为候选版本数 `observed_pool` 和卡片数 `kept`。

| 视图 | 硬件 | AI | 哪些材料能入选 |
| --- | --- | --- | --- |
| 默认 `live` | 0 → 0 | 0 → 0 | 必须有本库实际抓取回执，导入无法产生这种回执 |
| `asof` | 0 → 0 | 0 → 0 | 抓取或本机授权导入的现场版，观察和本机落库均须早于截止 |
| `archive` | 3 → 2 | 2 → 2 | 允许档案中声称在发布后、截止前已观察到的 `captured` 版本 |
| `history` | 4 → 3 | 4 → 4 | 允许后来才看到的版本及 `backfill` 补录，不能据此声称当时已知 |

砂台在上期末发布，虽然本期才见到，也不入选。芦湾电源正好在下期开始发布。AI 谜题集恰在截止时刻才观察到，截止推迟一秒才进入 `archive`。鸢尾实验属于补录。

## 核对硬盘容量

下面从卡片取得两个版本的 ID，再用相同的视图和截止时间读取原文。

```sh
python3 -B - "$packet/cards.json" <<'PY' > "$demo/ids"
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    for card in json.load(f):
        if card["topic"] == "storage":
            print(card["id"])
PY
while read -r id; do
  python3 -B -m newswire show --db "$db" --cutoff "$end" --view history "$id"
done < "$demo/ids"
```

初稿和转载标题近似，容量同为 512 GB，合并成一张卡。转载 ID 在 `related`，可用同一条 `show` 单独核对。源站次日更正为 256 GB，保留了原发布时间，链接相同但版本 ID 不同。查看 `checks.json` 中的 `check_stance`，再比较两份证据的 `observed` 和 `text`。若要演练历史查找，可用 `archive`。这个视图信任文件中的观察时间，无法证明是当时已经抓到。只有 `live` 或 `asof` 用于本机前向实验。

## 人工交接

演示到这里已完成。下面是另外使用模型时的分工。

1. 编辑或获授权的 Codex、Claude Code 核对卡片和原文，记录冲突与待查项。只做离线演示时，直接使用本机生成的 `draft.json`。
2. 如要让 DeepSeek 提炼，先人工检查单个 `job-001.json` 的 `messages`，确认允许外发和费用后再手动转交这一批。禁用工具，把原文当作资料。保留本地 job，回复仅保存为 `$demo/answer.json`，格式为 `{"items":[{"id":"…","quote":"…","object":"…"}]}`。按输入顺序逐条复制完整标题或摘录，提取其中连续的对象名，无合适对象填空串。
3. 收到回复后运行下方命令。也可以直接把 `draft.json` 作为 `--answer` 输入练习校验。失败时查看错误并回查原文。通过校验只代表摘录符合格式和原文约束，仍由编辑决定是否采用。

```sh
python3 -B -m newswire work "$packet/job-001.json" \
  --answer "$demo/answer.json" --out "$demo/checked.json"
```

更多限制见[小模型提炼](workers.md)。本流程不调用外部模型，也不发布内容。
