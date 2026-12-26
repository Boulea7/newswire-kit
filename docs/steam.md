# 离线核对 Steam 显卡调查

使用本地保存的英文原始 HTML，每份最多 2,000,000 字节，UTF-8 编码。命令仅输出 JSON，不联网。示例中的时间请换成实际留档时间。

```sh
python -m newswire.steam --help
python -m newswire.steam run/detail.html --current-at 2025-02-05T12:00:00Z
python -m newswire.steam run/detail.html --current-at 2025-02-05T12:00:00Z \
  --overview run/main.html --overview-at 2025-02-05T12:01:00Z
python -m newswire.steam run/old.html run/new.html \
  --previous-at 2025-02-05T12:00:00Z --current-at 2025-03-06T12:00:00Z
```

## 区分来源

- [详情页](https://store.steampowered.com/hwsurvey/videocard/)的 `tables.all` 只表示 ALL VIDEO CARDS。该标签不能确定平台分母。忽略总分布和 DirectX 分组。明确标记的平台分表单列，如 LINUX VIDEO CARDS、ALL VIDEO CARDS (Windows) 或带 data-platform="mac" 的分区。相同平台重复、月份不连续、缺列、同表重名均报错。
- [主表](https://store.steampowered.com/hwsurvey/)可单独作为输入。读取 Video Card Description 展开行，以当前平台选择器识别 combined、windows、mac 或 linux，有隐藏选项时交叉核对。每份文件只含所选范围。主表单列本月和页面变动，不反推上月。可用 `--overview` 把同月主表单独附在本次详情输出的 `overview`。两种来源不得拼接、互算修订或替补缺值。
- `source` 是按页面结构和筛选项标记的标准来源。留档方核实实际网址和真实性。每页保留文件 SHA-256、带偏移的采集时刻（转 UTC）与标题调查月。拒绝调查月晚于采集 UTC 月的页面。调查月、抓取时间、首次公布时间分别看待。

## 阅读与复核

`share_pct` 是各月显示百分数，`delta_pp` 为相邻月份显示值之差，`reported_delta_pp` 为页面标示的最新变动，后两者单位为百分点。两值可算且与标示不同时列入 `change_mismatches`。缺值为 null，显示零保留；`coverage` 按月列有值、缺值、零和可见份额和。Other 是汇总项，计入合计，做型号排行时排除。型号只整理空白，保留 Laptop、Ti 等后缀。调查份额不能证明销售量或市场份额。

详情页由英文标题和连续月份列确定年份，可跨年。仅回看该页列出的月份和型号。历史列可能随样本、显示精度及页面修订变化。单份文件不能证明历史初发值。两份文件必须同来源、采集时刻递增、调查月不倒退。`overlap` 对同平台、同月、同名且两期可见的份额逐格核对，`revisions` 为观察到的数值变化，`availability_changes` 为缺值状态变化，新增或移除型号另列。无重叠或 `comparable_cells` 为零时无法判定修订。页面改版后需重新核验覆盖度与原始行数。

仅当两份调查月相邻，`monthly_delta_pp` 才按同一平台两份原始快照的各自末月计算同名项的百分点差。缺值保留 null。它可能与新页面回列的 `delta_pp` 不同，请同时看重叠月份的修订。调查月相同或相隔多月时该字段为 null。
