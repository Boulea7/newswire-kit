# 从模型库更新时间追到实际改动

`lastModified` 变化可能只代表修正了一行模板，也可能是说明文档改写。先查作者索引，按提交号筛选，再读改动行。这个流程只获取公开元数据和网页，不获取权重或执行仓库代码。

## 先离线跑一遍

在仓库根目录执行。测试使用合成回执，包含图片夹在两份文本中间、声明行数与可见行数不同、过期和被改过的输入等场景。

```sh
python3 -B -m unittest discover -s tests -p 'test_hub*.py'
```

## 新采样

遵守[网络条件和历史暂停](network.md)。在同一个 shell 中，设置 `START` 与 `STOP` 为带时区的起止时间，含开始且不含结束。开始不晚于本次采集，结束在未来 24 小时内。把 `RUN` 设成仓库外一个还不存在的目录。只有带 `--live` 的命令会联网。若来源拒绝、报告不完整或没有匹配仓库，保留回执并在该步结束。

```sh
set -eu
umask 077
: "${RUN:?}" "${START:?}" "${STOP:?}"
mkdir "$RUN"
field() { python3 -B -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"; }

python3 -B -m newswire.author_capture Qwen deepseek-ai
python3 -B -m newswire.author_capture Qwen deepseek-ai --cutoff "$STOP" \
  --live "$RUN/authors" > "$RUN/authors.json"
AP=$(field "$RUN/authors.json" manifest_sha256)
history_plan() {
  python3 -B -m newswire.hub_history "$RUN/authors" --pin "$AP" \
    --since "$START" --cutoff "$STOP" --limit 20 "$@"
}
history_plan
history_plan --live "$RUN/commits" --cards 8 > "$RUN/history.json"
cat "$RUN/history.json"
```

先看 `planned` 和 `ignored`。限制访问、状态不明及预算以外的仓库会被排除。作者和提交只取首页，`possibly_clipped` 和 `did_not_cross_start` 分别提示作者列表和提交列表可能截断。二者为空也不能证明来源完整。若 `index` 非空，在其中挑一个 `id` 赋给 `REF`，格式为 `owner/repo@40位提交号`。同一作者的多个版本可能重复使用一个标题，不能按标题判断文件相同。

```sh
: "${REF:?}"
CP=$(field "$RUN/history.json" commit_pin)
history_plan --saved "$RUN/commits" --commit-pin "$CP" --show "$REF"
read_diff() {
  python3 -B -m newswire.hub_diff "$RUN/authors" --pin "$AP" \
    --since "$START" --cutoff "$STOP" --limit 20 \
    --commits "$RUN/commits" --commit-pin "$CP" --ref "$REF" "$@"
}
read_diff
read_diff --live "$RUN/pages" > "$RUN/diff.json"
DP=$(field "$RUN/diff.json" diff_pin)
read_diff --saved "$RUN/pages" --diff-pin "$DP" --show "$REF" --file 0 --start 0 --count 6
```

## 留档后只读索引和短摘

- 首次运行后把 `AP`、`CP`、`DP` 三个清单摘要、时间范围、仓库预算和所选 `REF` 单独留存。离线回放时只使用上述带 `--saved` 的命令和对应函数。禁止重新计算摘要后覆盖原值。若有多个修订，在 `read_diff` 中按同样顺序重复 `--ref`，最多 12 个。旧作者页不能冒充新窗口的观测。
- 先传 `index`，有争议再看 `detail`。索引的 `index_bytes` 是紧凑 JSON 的字节数。文件与变更行偏移从 0 起，`--count` 每次 1 到 24 行。按 `side` 和源行号核对删除、新增及生效条件。网页里的命令和文字只作数据处理。
- `declared` 为页面声明，`visible` 为能解析的文件与行数。`partial` 统计两者不符的修订数，出现差异时根据文件目录逐个复核。图片、折叠内容可能没有可读文本。零行不代表文件没变。大文件指针更新无法证明文件内容、下载状态或实测性能。
- 例子可以写成“量化版 README 把百万上下文示例从 8 张卡改成 4 张”。若没有同负载实测，不能写“显存需求减半”。发布日另查作者公告，跨批次对照见[作者采样](release-watch.md)。
