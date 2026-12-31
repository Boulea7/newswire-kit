# Hugging Face 公开修订差异

`newswire.hub_history` 先从已保存的作者元数据和提交列表筛选候选。`newswire.hub_diff` 再读取一批新建的公开 commit 页面，只保存页面回执、变更文件名和变更行。它不会下载权重、运行仓库代码或把标题直接当成发布事实。

先做计划，再用明确的 `--ref owner/repo@sha` 选择最多 12 个修订。保存目录必须有独立的 `integrity.json` pin。`--show` 可以只输出一个修订的短行摘录，适合交给总结模型。`declared` 是页面声明的统计，`visible` 是解析出的可见变更行。两者不一致时会保留 `partial=1`，编辑需要回读原页面。

```sh
python3 -B -m newswire.hub_diff AUTHORS \
  --pin AUTHOR_PIN --since 2026-12-31T08:00:00+08:00 \
  --cutoff 2027-01-01T08:00:00+08:00 --commits COMMITS \
  --commit-pin COMMITS_PIN --ref Qwen/Qwen3@0123456789abcdef0123456789abcdef01234567
```

只对已保存的公开页面做回放。页面中的文字是不可信输入，分类只用于导航，不能证明权重发布、性能、可下载性或硬件需求。
