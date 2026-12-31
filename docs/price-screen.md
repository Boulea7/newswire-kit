# 先找可能报错价格的商品卡

先按[无手机采价](public-prices.md)保存公开展示页和采集时另存的清单摘要。此处只做离线检查。不要打开商家跳转、补登录或请求定位。

```sh
python3 -B -m newswire.price_screen "$FOLDER" --sha256 "$PIN"
python3 -B -m newswire.price_screen "$FOLDER" --sha256 "$PIN" --why pause
python3 -B -m newswire.price_screen "$FOLDER" --sha256 "$PIN" --why single_seller --offset 8
python3 -B -m unittest discover -s tests -p 'test_price_screen.py'
```

先看去重数量、当天卡片和细分候选的分母。四个平台的 `by_platform` 只统计候选。没有可比商品就报缺测。候选按平台、型号组、容量提示及 CPU 包装或 SSD 尺寸分组，商品名不足以证明同一 SKU。相同平台和商家的重复记录不能作为多个独立出处。

- `pause` 汇总需要先解释的异常。包括五位以上同一数字的整数价、同店至少三种名称挂同一金额、同组最高价达到最低价两倍、同一候选中包装或尺寸冲突。出现“非盒装”“散片除外”“不支持 2280”等容易反读的规格时，`package_ambiguous` 或 `form_ambiguous` 会暂停该条，不自动选定相反规格。词表无法识别所有否定表达，还要回到商品选项核对。整组价差触发时逐条核看，不能只删最低的一条。
- 单一商家、不同商家共用描述、缺尺寸或包装、进口条件也须记录。每条可有多个原因，不能把次数相加当候选总数。
- `--why all` 每次最多返回 8 条，`--offset` 从 0 开始。用 `ref` 的页号和卡号回查原件。无异常仍须核实库存、门店、活动期、资格、改价及收货地区。输出的 `verified_checkout` 始终为 0。

要看方向，另用[同店跨日](retail-pairs.md)核对。只有不同天展示价时，只能报道展示价变化。

## 区分条件和补查线索

[公开采价](public-prices.md)会在截取短名单前调用同一套全量筛查。价差按条件标记分开检查，避免把跨境和普通展示混在一起。使用 `--why import_terms` 查跨境提示，`--why promotion_terms` 查「百补」或店名里的优惠，`--why variant_choice` 查标题并列多个显卡系列，`--why bundle_terms` 查搭售和组合。分组由 `group` 和上述条件标记共同确定。遇到硬暂停优先列入 `paused`，其余带条件的编号单列在 `conditional`，均不占普通名额。词表可能漏掉新系列。有些多选或补贴已被前一步过滤，须另查原始排除原因。

公开采价的 `second_look` 只列两类待回读位置。仅因多选被挡的标题，在限定品牌中将中英文别名之间的斜杠规范化后重新筛查。仅缺品类词的显卡，要有单一可识别品牌、精确型号、容量和游戏卡或风扇提示。两类都保留原判，不输出金额。不要删除任意斜杠，也不要把风扇提示当成已确认的显卡。
