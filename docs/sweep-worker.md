# 离线初筛备用页

在仓库根目录用 Python 3.11+。默认仅生成提示，校验已有回答也只用标准库。程序不调用外部服务，不向模型提供工具，不运行回答。每次选新的输出目录。先用合成样本演练。

```sh
python3 -B -m unittest discover -s tests -p test_sweep_worker.py
d=$(mktemp -d "${TMPDIR:-/tmp}/sweep-worker.XXXXXX")
python3 -B -m newswire import examples/history.ndjson --db "$d/db"
python3 -B -m newswire.sweep build --db "$d/db" --desk hardware --view archive \
  --cutoff 2026-01-03T00:00:00Z --today 0 --previous 0 --tracking 0 --out "$d/sweep"
python3 -B -m newswire.sweep_worker --sweep "$d/sweep" --out "$d/export"
mkdir "$d/replies"
for task in "$d/export/tasks/"*.json; do
  printf '[]\n' > "$d/replies/$(basename "$task")"
done
python3 -B -m newswire.sweep_worker --sweep "$d/sweep" --replies "$d/replies" --out "$d/check"
python3 -B -m newswire.sweep nominate --db "$d/db" --sweep "$d/sweep" \
  --answers "$d/check/answers.ndjson" --out "$d/review"
```

示例用空数组代表已读但无提名。真实操作时，逐页查看任务的 messages，将每页独立交给无工具的人工或模型会话（如 DeepSeek、Codex），先检查资料是否允许提供给该会话。只保存原始 JSON 整数数组，文件名沿用该任务的完整文件名。不要复制任务外壳、代码块或解释。文件名是包含页摘要、批次、轮次和消息的任务规范 JSON 的 SHA-256。校验时使用同一份 sweep 和相同的每页上限。文件名能防止误混任务，无法证明回答来自哪台机器或哪个模型。

已有可信的本地 MLX 模型和兼容的 mlx_lm 时，可以直接生成。

```sh
python3 -B -m newswire.sweep_worker --sweep "$d/sweep" --model "$MODEL_DIR" --out "$d/local"
```

仅此模式加载模型。使用绝对本地路径、离线环境设置、禁用自定义远程代码，贪心解码，上限 96 个生成 token。模型目录和聊天模板需预先审核。程序不安装或下载依赖。模型配置摘要不覆盖权重。非 MLX 模式的 token 计数为 null。推理计时含模板和分词，不含模型加载。

## 复核

- 两套提示按 sweep 的 ai 或 hardware 自动切换，中英文同等处理。D/Y/W 指最近一天、前一天和更早的一周内线索，P/R/C/A/$ 指一手、报道、讨论、聚合、零售。V 提醒同一网址有多版，有时附引文。数字、否定、证据、价格条件和版本冲突要跨页对照原件。模型不会查证首发、可购性或真假。history 只作回放。
- 默认每页 4 条，用 `--limit` 指定 1–12。仅当首答全是互异、在页内的整数且超量，才生成一次只含原选项的重选任务。人工模式把补充回答放入原回答目录，保留首答，然后用新输出目录再校验。重选仍超量或任一轮格式有误则整页待处理，不截取前几项。
- `tasks/` 保存提示和页摘要，`attempts.ndjson` 记录轮次、任务摘要、原答、答复摘要、token 和状态，`audit.ndjson` 按证据 ID 标出入选、未选或待处理及重选范围。模型输出同样不可信。检查 `errors.ndjson` 和 `summary.json` 后再交稿。退出码 1 表示尚有错误，2 表示输入或环境异常。仅导出模式全部待处理。
- `answers.ndjson` 只含通过页的 batch 和 pick。总提名超过 120 条时只写 `over-limit.ndjson`，需降低每页上限重新筛选。程序按页清单重算批次，最终由 sweep nominate 对数据库、时窗和原始索引复验。再检查 review.json 的 deferred 与 missed，按 [编号索引](desk-index.md) 取回材料。

## 格式失败后的拆页

可在本地推理或校验时加 `--split-depth 2`。默认 0 关闭，最多 3 层。仅当本段首答违反格式、类型、唯一性或范围，且还有至少两条材料和两个名额，才拒绝整个回答并从原始材料中间拆开。两段平分名额，余数给后段，不转借名额。保留原页编号、批次、页摘要和父任务摘要。未收到回复、运行故障或超量重选失败不会触发拆页。深度 2 每页最多 7 个分段任务（含原页），各自至多一次超量重选，最坏共 14 次推理。拆页会影响跨段比较，应复看冲突和漏选。

`rejected.ndjson` 记录失败任务和是否拆页，超量过程另见 attempts。只有全页各段都通过才合并一次，按分段次序输出。若一段仍失败，整页不给提名，audit 中 decision 保留每条的分段判断，status 全页为 pending。错误清单列出未解决任务。校验已有回复时保留各轮原始文件，每个任务名仅消费一次，补齐新任务后用相同参数和新输出目录重验。

本地 MLX 可另加 `--constrain-splits`。仅对子段启用，在每一步贪心解码前屏蔽无法组成合法数组的 token。允许空选，数字只来自当前段，已选项不能重复，到名额上限仍可完成当前数字，不能再开新项。需要分隔符各能编码成一个 token 的分词器。此模式只改变新子任务的解码，原页的拒绝记录不变。所有生成结果仍须通过相同的 JSON 和编号校验。attempts 的 constrained 字段区分受限解码与自由生成。合法格式不保证选题质量。

```sh
python3 -B -m newswire.sweep_worker --sweep "$d/sweep" --model "$MODEL_DIR" \
  --split-depth 2 --constrain-splits --out "$d/split"
```
