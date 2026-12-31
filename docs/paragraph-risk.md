# 可选补读

使用 [离线索引](paragraph-index.md) 的同一原稿。必须明确指定每篇最多增加多少段。0 复现原索引，1、2 依次增加仍未读到的高风险段。每次都从原件计算，无需传第一次索引。按下面示例从项目根目录运行。

```sh
python3 -B -m newswire.paragraph_risk --extra 1 source.json > expanded.json
python3 -B -m newswire.paragraph_risk --extra 2 source.json > expanded2.json
PYTHONPATH=. python3 -B scripts/evaluate_paragraph_risk.py source.json reference.json
```

1 至 3 段短文原样全保留。额外选中段按风险排序列在 added 内，正文始终按原段号排列。多读两段包含多读一段的全部证据。补读看反例和前提、版本、含单位的数量、数字密度、动作和因果。风险分达到 3 才补，平分时优先原文靠前的段。没有满足条件的段就停。分数只决定展开顺序，不代表结论可靠程度。段落长度不等，每篇增加一段可能耗掉相当多的篇幅。

继续用 paragraph_index 的 --expect、--id 和 --pick 回查原件。特别是版本、基线与测试条件分散在各段时，不能只读结果数字。只复核被抽中段落会漏掉问答、上下文与反例。材料安全与原件核对要求同原索引。
