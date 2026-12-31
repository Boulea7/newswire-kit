# 离线核对 Hugging Face 模型仓库

用两轮公开作者列表发现值得回查的变动。脚本只读本地 JSON，不访问网络。每一轮可并列多个目录，同一作者只交一次。没有上轮就省去 `--previous`。两轮的作者集合可以不同。

```sh
python3 -B -m newswire.release_watch run/now --previous run/old \
  --since 2025-01-03T00:00:00Z --cutoff 2025-01-03T12:00:00Z
python3 -B -m newswire.release_watch run/now --previous run/old \
  --since 2025-01-03T00:00:00Z --cutoff 2025-01-03T12:00:00Z --show lab/A
python3 -B -m unittest discover -s tests -p test_release_watch.py
```

1. 先查 `issues` 和 `previous_issues`。缺件、失败、重复作者或页内任何一行异常都会使对应批次或作者页失效，其他有效页仍可读。两轮须按顺序完成。使用带时区的时间，回执生成时间恰好到达截稿或更晚的批次整批排除。
2. `pages` 按作者给出 [行数, 限额]，查满也只看到最近一页。`no_baseline` 表示没有可用的该作者上轮页。`new_to_window` 只表示上轮页中没有这个 ID。`not_observed` 包括跌出列表、未查作者和缺页，不能判断撤回。总计覆盖全部有效行。
3. `index` 每行给出仓库 ID、lastModified 和标记。优先列同 ID 变化，未变只计数。未匹配项按 `--since` 筛 lastModified。同 ID 有变化时即使时间较早也列出。默认最多 20 行，用 `--limit` 调到 1 至 500。`--show` 可查未列出的 ID，批次、文件和行号都从 0 起算。
4. `older_repo` 表示建仓早于 since，省略 since 时与同仓上轮收件时间比。`first_safetensors_observed` 仅表示同 ID 上轮无该字段，本轮返回统计对象。`total` 是参数统计，`totalFileSize` 是总字节，仅显式 `totalShards` 才记录分片数。字段单边缺失记为 coverage。没有 safetensors 统计时也可能有其他格式。修订 SHA 或访问条件变化要回查。建仓、修改、统计出现都不能证明何时公开权重或实际可下载。另查作者公告、对应修订的文件清单和访问条件。

## 输入约定

每个目录的 `integrity.json` 含 available 和 files（文件名到 SHA-256）。`intent.json` 含 started_at 和有序 targets。只收 https://huggingface.co/api/models 的单作者查询，按 lastModified 降序，指定 limit，逐项 expand createdAt、lastModified、sha、gated、private、disabled、safetensors，可加 pipeline_tag。`requests.json` 数组按完整 URL 匹配唯一回执，须有 start、end、http=200、status=ok、mime=application/json 和正文 sha256。第一个目标对应 `0.html`，依次递增，内容为 UTF-8 JSON 数组。只校验使用的文件，清单本身须来自可信的本地留档。合成目录示例见 [测试](../tests/test_release_watch.py)。

## 公开作者列表采样

先检查[网络条件和历史暂停](network.md)，指定 1 至 40 个公开作者名。先看计划。若需新采样，设定未来 24 小时内且带时区的独占截点和新目录。

```sh
python3 -B -m newswire.author_capture Qwen deepseek-ai
python3 -B -m newswire.author_capture Qwen deepseek-ai --cutoff "$STOP" --live "$FRESH"
python3 -B -m unittest discover -s tests -p 'test_author_capture.py'
```

只查公开元数据，每个作者最多 15 个最近修改的仓库，不取权重，不读令牌。入口先检查 robots.txt，按站点要求至少隔五秒。记录清单摘要、已校验页数与失败状态。遇到拒绝、登录或限流要停止，保留不完整回执，不能用空结果推断作者从未发布。仅在审过完整性后按前面的命令比较。没有前一轮时先建基线。仓库消失也可能只是滑出前 15 个。

遇到新修订，接着按[提交号回查文件与改动行](hub-diff.md)。先分清说明文档、模板、文件指针和可见代码，再写结论。
