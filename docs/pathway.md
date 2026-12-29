# CPU、内存和硬盘通路报价

[金英科技通路表](https://www.jinyingpc.com/index/pathway)是商家向渠道展示的参考单价。AMD、Intel、内存、硬盘分别更新。读者关心装机成本时，先核对同一规格，再说明观察到的价格和限制。此入口没有解决零售优惠、发票、地区库存及实付问题。

## 在本机复核

下面的单元测试自带合成表格。第二行起使用自己归档的公开 HTML，需先按[回执说明](brand-store.md)保存请求、时间和校验值。遇到登录或限流就停止。输出与原始页面保留在本机。

```sh
python3 -B -m unittest discover -s tests -p test_pathway.py
python3 -B -m newswire.pathway run/table --cutoff 2026-12-28T22:00:00+08:00
python3 -B -m newswire.pathway run/table --detail run/pages --cutoff 2026-12-28T22:00:00+08:00
```

`run/table` 包含列表页。每个 `--detail` 目录仅放列表中的详情链接及其回执。列表和详情都要在截止前取得。只读已存文件，不执行页内脚本。输入错列、明细冲突、重复编号、无法识别的规格或回执不匹配会停止整批输出。使用进程退出码区分复核失败和有效结果。

- 先按 `section` 和 `update_label` 读栏目原始时间。网站没标时区。用 `receipt.observed_at` 说明何时看到这张表，把 `available_at` 用于截止判定。重复访问同一张旧表不能证明有新调价。
- `id` 含品类，同一个数字在 CPU、内存与硬盘中可能代表三件产品。单品先看 `model`、`specification`、`badge`、`package`，再比 `unit_cny`。单价对应当前一行，套装与单条、散片和原盒分别处理。
- `detail_checked` 表示这家商店列表与详情页的型号、关键规格、单价、库存文字已对照，详情另有 `detail_receipt`。两张页面来自同一家店。库存文字照录，订货不能算现货。税费、可购性、实付均未知。
- 商家标签 `marker` 和 `marker_cny` 仅复制上期比较提示。“暂无改价记录”与“近期价格无变动”分别记作缺值和 0。没有上期日期，`comparison_date`、`day_change_cny` 始终为空。只有先归档两天可比的同品快照，才能另算观察间隔内的变化。

例如，某款处理器的散片标价 820 元，盒装 850 元。当天可以说两种包装标价相差 30 元。表上散片显示较上期上涨 5 元，如果上期日期无法确认，口播应省去这项日涨跌。这里的数字是合成示例。

## 两次观察之间发生了什么

给两套原始快照和截止时刻。详情目录可省略或重复添加。即使两次只差几小时，输出也会保留实际观察时间。

```sh
python3 -B -m newswire.pathway_changes run/list-a run/list-b \
  --before-detail run/detail-a --after-detail run/detail-b \
  --cutoff 2025-11-05T19:00:00+00:00 > run/pairs.json
python3 -B -m unittest discover -s tests -p test_pathway.py -v
```

1. 第一批详情和列表必须先于第二次列表观察完成。商品编号、链接、型号、栏目、分组、规格、包装与标签全部一致才比较。重复规格、同编号换品、栏目时钟倒退、同一版价格库存矛盾和只见一次的行放进 `excluded`。无配对时退出 2。
2. 按 `sections` 看样本构成。把 `refreshed` 和 `pairs` 放在一起查看。重复看到旧表会增加相同的观察，不能证明期间价格保持不变。每行的 `delta_cny` 用第二次单价减第一次单价。上期箭头不参与计算。
3. 用 `stock_changed` 追踪标价没动但供货变了的产品。另看 `either_order_only` 和 `both_details`。举例时优先选两次都核过详情的行，给出库存原词、观察区间和同一家经销商的限制。税费、实际库存、结算与市场整体仍未知。
