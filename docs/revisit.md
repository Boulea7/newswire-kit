# 给漏掉的标题一次复查机会

增量筛查能省下重复阅读的费用。旧批次中落选的标题，可能在新消息出现后又值得追访。先看 `gaps` 提示的产品和服务变化，再让 `revisit` 单独检查库存、撤回、平台兼容、测试条件和上轮曾入选的记录。两步只读本机材料，不请求模型，不修改原始索引。

## 三分钟演练

以下使用合成历史数据。为了让漏选容易观察，第二次故意把主表名额降到零。真实采集应保留正常名额，使用实际接收时间和符合工作流的视图。

```sh
set -eu
umask 077
d=$(mktemp -d "${TMPDIR:-/tmp}/revisit.XXXXXX")
python3 -B -m newswire import examples/history.ndjson --db "$d/db"
python3 -B -m newswire.sweep build --db "$d/db" --desk hardware --view archive --cutoff 2026-01-02T21:00:00Z --out "$d/before"
python3 -B -m newswire.sweep build --db "$d/db" --desk hardware --view archive --cutoff 2026-01-03T00:00:00Z --today 0 --previous 0 --tracking 0 --out "$d/after"
python3 -B -m newswire.reread --db "$d/db" --index "$d/after/desk" gaps --previous
python3 -B -m newswire.revisit --db "$d/db" --index "$d/after/desk" --earlier-index "$d/before/desk" --skip-gaps > "$d/hints.json"
cat "$d/hints.json"
batch=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["batch"])' "$d/hints.json")
ref=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["rows"][0][1])' "$d/hints.json")
python3 -B -m newswire.reread --db "$d/db" --index "$d/after/desk" open "$batch" "$ref"
```

例中 `gaps` 列出一条，第二次又找到两条，分别是内存样片和墨水屏。末条命令回读第二张表的第一条证据。如更换输入，空表时跳过最后三行。

## 在真实轮次使用

1. 先依照[七天索引](sweep.md)与[本地初筛](sweep-worker.md)生成主索引和提名索引，核实收稿空窗和累计缺口。保留上一轮同栏目的库或可重放的快照。
2. 运行两种读取工具时，当前轮都先传 `--index run/current/plan/desk`。有提名时再传 `--index run/current/review/desk`，没有就省略第二项。子命令 `gaps --previous` 放在当前索引参数之后。
3. 给 `revisit` 加 `--earlier-db run/prior/evidence.sqlite`，再按相同顺序传一到两个 `--earlier-index`。使用同一个库可以省略前者。首次运行可以省略所有旧轮参数。两个截点必须递增，栏目和视图必须一致。工具用各自的库重建索引，仅用当前仍可见的记录。旧稿资格不跨版本继承。
4. `--skip-gaps` 会排除默认预算下 `gaps --previous` 已显示的条目。限定为未加 `--readings` 的读取。若先前用了其他预算或附加正文，省略此选项，按证据 ID 去重。重新打开时保持相同的库、索引顺序与读取选项。不要混用不同批次的短编号。
5. 每行依次是提示原因、回读编号、时间段、发布者类型和原始标题。同一类线索每个来源家族最多三条。默认 `--budget 2400` 限制序列化后 rows 数组的 UTF-8 字节数，不含外层字段。程序记录超出预算、来源上限和范围外的数量。仅覆盖当前与前一日两个 24 小时窗。追踪更早的新闻仍需回到完整七天索引。

## 怎样验收

把进入编辑视野的记录和最终选题分开测。固定截点，先请互不可见的编辑在未标记来源路径的标题集合里独立投票，再比较不同流程是否找回同一条记录。另行评估同事件不同报道。只有模型接收的输入可以统计为模型 token。给编辑新增的标题行、全文与人工核验成本要另计。

一次本地硬件试验保留了 117 条未见过标题且网址也未见过的同日记录。三位编辑各选五条优先和八条备选，至少两票视为共识。五个重点包含在十三个候选之内。

|编辑可见材料|重点命中|含备选命中|
|---|---:|---:|
|主表和增量提名|2/5|3/13|
|再加常规复查|2/5|5/13|
|改用单张补充表|3/5|6/13|
|两张复查表均看|4/5|9/13|

两表分别增加 2311 和 2394 字节。该试验筛查规则参考了同一天下午的早一批材料。晚间投票前已固定规则，按原记录编号判定。只用这个样本无法推断跨日表现、行业召回率或节目质量。存储政策、工作站和外语报道仍有遗漏。新闻断言需要回读原件，报价还需要另查具体配置与条件。
