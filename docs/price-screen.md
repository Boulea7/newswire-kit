# 先找可能报错价格的商品卡

先按[无手机采价](public-prices.md)保存公开展示页和采集时另存的清单摘要。此处只做离线检查。不要打开商家跳转、补登录或请求定位。

```sh
python3 -B -m newswire.price_screen "$FOLDER" --sha256 "$PIN"
python3 -B -m newswire.price_screen "$FOLDER" --sha256 "$PIN" --why pause
python3 -B -m newswire.price_screen "$FOLDER" --sha256 "$PIN" --why single_seller --offset 8
python3 -B -m unittest discover -s tests -p 'test_price_screen.py'
```

先看去重数量、当天卡片和细分候选的分母。四个平台的 `by_platform` 只统计候选。没有可比商品就报缺测。候选按平台、型号组、容量提示及 CPU 包装或 SSD 尺寸分组，商品名不足以证明同一 SKU。相同平台和商家的重复记录不能作为多个独立出处。

- `pause` 汇总需要先解释的异常。包括五位以上同一数字的整数价、同店至少三种名称挂同一金额、同组最高价达到最低价两倍、同一候选中包装或尺寸冲突。整组价差触发时逐条核看，不能只删最低的一条。
- 单一商家、不同商家共用描述、缺尺寸或包装、进口条件也须记录。每条可有多个原因，不能把次数相加当候选总数。
- `--why all` 每次最多返回 8 条，`--offset` 从 0 开始。用 `ref` 的页号和卡号回查原件。无异常仍须核实库存、门店、活动期、资格、改价及收货地区。输出的 `verified_checkout` 始终为 0。

要看方向，另用[同店跨日](retail-pairs.md)核对。只有不同天展示价时，只能报道展示价变化。
