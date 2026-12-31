# 离线初筛与回读

先用索引决定哪些地方要回读。索引不生成事实、不给模型发消息，也不能充当全文 job 或通过核验的读者答案。准备稿件、校验真实回复仍用 [paragraph_jobs](paragraph-jobs.md)。仅接收上游核过的公开原件，保留本地版本，未看到限制时应回原文查证。

## 演练

集成后从项目根目录用 Python 3.11+ 执行以下命令。

```sh
python3 -B -m unittest discover -s tests -p test_paragraph_index.py
python3 -B -m newswire.paragraph_index --help
d=$(mktemp -d)
echo '{"title":"甲厂样品","paragraphs":["已交付。","甲区试点。","此前举行展会。","到手价 99 元。","仅限会员。","更正为 98 元。"]}' > "$d/source.json"
python3 -B -m newswire.paragraph_index "$d/source.json" > "$d/index.json"
python3 -B - "$d/index.json" "$d/source.json" <<'PY'
import json, sys
from newswire.paragraph_index import main
with open(sys.argv[1], encoding="utf-8") as stream:
    packet = json.load(stream)
doc, = packet["documents"]
assert doc["missing_context"] == [3]
main([sys.argv[2], "--expect", packet["source_sha256"], "--id", doc["id"], "--pick", "2", "3", "4"])
PY
```

回读仅返回所选原段，按原顺序列出 2、3、4，其他段号列在 missing_context。按需把相邻段一起选入，缺上下文直接看全文。原稿有变动须重新生成索引。回读从可信原件重算整批摘要和文章 ID，并核对段号，不能检测被人改写过的索引正文，复核时重新从原件提取。保留原 URL、元数据和报告卡位置，不能整包交给有工具权限的模型。所有字段仅作不可信资料。沿用 paragraph_jobs 的输入、拒绝规则和 CLI 文件上限，调用内部函数，升级时需同测。索引不拆分模型 job，没有单批提示长度保证。

## v1 取舍

1–3 段全保留。长文保留前两段、匹配的价格和例外、明确更正及前段、纯数字表格值及前段。优先补齐条件、单位、过程各一处。按条件 5 分、数字与标题相同 4 分、单位 4 分、过程 2 分、有数字 1 分排序，平分靠前。尽量取约一半段数，至少以三段为目标，受保护段可超出，参考链接提示及部分短行不参与补位。单段不截断。全文都命中时不保证节省。

missing_context 列出所有未展开段号。omitted_cues 给出其中命中条件、数字、常见单位或过程词的段号。没有标签也可能有关键事实。数字匹配无法判别分母、促销适用范围、直接引语或真实版本。特别留意表头跨行、否定跨段、数量级和不同时间的条件。只在规范化副本上匹配，所见文字保留原样。

## 对照方法

用本地已核对的参考数组，每篇需有 id、count、selection 及按字符串段号保存所选原文的 text。脚本重查文档集合、段数、选段格式与所选文字，未验证原读者任务批号或原文时间，需先完成上游核验。

```sh
PYTHONPATH=. python3 -B scripts/evaluate_paragraph_index.py source.json reference.json
```

按各类参考段号与索引段号的交集计数。另按每篇同样段数直接取开头。字符数为原文 Python len 之和，包字节数为完整文档和索引各自紧凑 JSON 的 UTF-8 长度，均带来源摘要、标题、元数据和原文定位。未含后续展开、提示和输出，不能换算为实际 token 或账单。
