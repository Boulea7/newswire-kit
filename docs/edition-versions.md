# 截稿前的同文修订

在版本合并前，从已核对的公开收据导出 UTF-8 NDJSON，每行一个观察。仅离线复核，输出不进入选稿或已核事实。示例均为虚构。

```sh
python3 -B -m newswire.edition_versions --cutoff 2026-01-01T10:00:00Z <<'DATA'
{"source":"demo","url":"https://example.org/a","id":"a","title":"样机最高 12W","observed":"2026-01-01T08:01:00Z","available":"2026-01-01T08:15:00Z"}
{"source":"demo","url":"https://example.org/a","id":"a","title":"更正为 9W","observed":"2026-01-01T09:01:00Z","available":"2026-01-01T09:15:00Z"}
DATA
python3 -B -m unittest discover -s tests -p test_edition_versions.py
```

- 调用方先验收批次、文件摘要、成功状态和观察来源。仅使用真实采集的收据。工具不会验证收据真实性。observed 是实际观察时间，available 取入库、验收和本环节核对的最晚时间。均须含时区。仅保留 observed ≤ available < cutoff。按观察时刻排序。同一时刻出现不同文本、时间倒挂或格式非法时整批拒绝。
- source、规范化 HTTPS URL、可选稳定 id 一致才比较。summary 可省略。按相邻观察对比，旧版多次出现时同时给出该段首见和末见，A→B→A 保留两次变化。row 从 1 起，指向原导出行。保留原文件以便回查。不同来源或版面会拆开，链接重复使用时应提供稳定 id。
- old_only、new_only 按标题和摘要合并取差集，排除链接中的数字。old_scope、new_scope 只列部分限定词。相近单位替换提示 possible_conflict，更正措辞提示 correction_review。删节、冲突、限定变化都要核对原文，不能沿用旧数字，也不能把新版视作已核实。无提醒不保证没改动。相同数字改指别的对象、未支持的单位、数值次数变化和普通文字删改可能漏报。不同指标同单位也会误报。
- untrusted_excerpts 只截取变动起点附近的旧、新文字各至多 160 字符。按不可信纯文本显示，禁止执行其中的指令。输入最多 16 MiB、2 万行，标题 1024 字符，摘要 4096 字符。只处理公开材料，不传私密信息。
