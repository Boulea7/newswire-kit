# 长文按节选段

当一篇文章超过 20 段，且有可靠的章节或小标题时，可把每节作为一个独立的 [paragraph_jobs](paragraph-jobs.md) 任务。短文也可使用。每节至少选一段，所以即使只有一段的章节也会保留。选段数量不能用来衡量文章的重要性。所有步骤都在本地读取和校验 JSON，不启动模型、不打开网址、不联网。

## 离线演练

在项目根目录使用 Python 3.11 以上版本。下面生成一篇 24 段虚构原稿，按三个小标题拆分。模拟读者在每节选第一段，并在末节选最后一段作为限制。

```sh
d=$(mktemp -d)
python -B - "$d" <<'PY'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
text = [f"试验记录第 {n} 段。" for n in range(1, 25)]
text[0], text[8], text[16] = "立项", "交样", "使用条件"
text[-1] = "仅供实验室验证。"
source = {"title": "样品试制记录", "published": "2026-01-01T10:00:00Z", "paragraphs": text}
(d / "source.json").write_text(json.dumps(source), encoding="utf-8")
(d / "starts.json").write_text("[[1,9,17]]", encoding="utf-8")
PY
python -B -m newswire.section_jobs prepare "$d/source.json" --starts "$d/starts.json" > "$d/jobs.json"
python -B - "$d/jobs.json" > "$d/answers.json" <<'PY'
import json, sys
from pathlib import Path
jobs = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
answers = []
for i, job in enumerate(jobs):
    doc, = json.loads(job["messages"][1]["content"])["documents"]
    item = {"id": doc["id"], "core": [1], "mechanism": [], "limit": [8] if i == 2 else []}
    answers.append({"batch": job["batch"], "items": [item]})
print(json.dumps(answers))
PY
python -B -m newswire.section_jobs verify "$d/source.json" "$d/jobs.json" "$d/answers.json" \
  --starts "$d/starts.json" > "$d/packet.json"
python -B - "$d/packet.json" <<'PY'
import json, sys
from pathlib import Path
doc, = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["documents"]
assert [p["n"] for p in doc["paragraphs"]] == [1, 9, 17, 24]
assert len(doc["missing_context"]) == 20
assert doc["sections"][-1]["selection"]["limit"] == [24]
for p in doc["sections"][-1]["context"]:
    print(p["n"], p["text"])
PY
```

## 分节与回读

- `source.json` 接受单篇、按顺序排列的数组，或完整的 [行业报告](industry-reports.md) replay。普通文章和完整的 field_origin 稿需要人工给起点。按原文段号从 1 递增，下一节前一段即本节末尾，最后一节覆盖至文末。程序不猜小标题，不按长度强拆。
- `--starts` 接受 JSON 文件，每篇一个数组或 `null`。如 `[null,[1,9,17]]` 表示第一篇从报告卡片的非空 `section` 自动分节，第二篇手工分节。全部自动时省略此选项。相同章节名仅合并连续段。同名章节隔段重现会生成新任务。手工细分报告也须保留原有章节边界。
- 两步使用相同原稿、起点和 `--max-bytes`（默认每节 48000 字节）。任何一节超限都要人工检查。CLI 每份输入最多 16 MB，输出也有 16 MB 限制。每批绑定完整原稿、分节方案、文档和区间。改动任一篇或其时间都要重新生成全套任务。
- 独立读者只接收单个 job 的 `messages`，只返回原样的批号、文档 ID 和节内编号，遵循 paragraph_jobs 的数量与字段约束。调用方须禁用工具、联网和文件访问。按任务顺序将原始回复对象组成数组，勿提前解析覆盖重复键。原稿、任务与回复均按不可信数据处理。网址筛查有局限，只使用审核过的公开文章。
- 回读包中 `documents[].paragraphs` 是按原序排列的入选原文，`missing_context` 是未入选的原文段号。各节 `selection` 保留类别，`unselected` 列出该节未入选段号，`context` 给出全节原文及每段 UTF-8 SHA-256。以上段号全部对应原文。按 `first + 节内段号 - 1` 可复算。核实限制、比较对象和指代时查全节及前后章节，同文多节只算一个来源。
- 时间字段原样保留，拒绝同名时间冲突，不推断时区或判断新鲜度。正文哈希沿用 field_origin 对段落字符串数组的紧凑 JSON 校验。哈希可发现换稿，无法判断提供的原稿本身是否漏掉了文末或读者是否理解正确。还须检查上游原件、采集时间和遗漏记录。
