# 离线复算一条优惠说法

把同一时间、同一店铺、同一规格的公开说法手抄为一个 JSON。工具只验证所填数字和条件之间的关系，不联网，不确认活动真实性、领取资格、库存、成交或到手价。结果不进入零售榜。多店、多规格、多个时间点分别建档。若原文混列，保留未知字段并设 `complete=false`，不要自行挑一个版本凑数。

## 合成示例

在仓库根目录用 Python 3.11+ 运行。两套商品每套含两件。两套合计 20000 分，先用券减 500 分，再减余款的 10%，这一步封顶 1200 分。商品合计 18300 分，加运费 300 分后与宣称的整单金额一致。

```sh
work=$(mktemp -d)
cat > "$work/offer.json" <<'JSON'
{
  "shop":"demo-a", "sku":"blue-pair", "pack_fen":10000, "packs":2, "pieces":2,
  "limited":false, "complete":true, "stackable":true,
  "region":"demo", "shipping_fen":300, "tax_fen":0,
  "steps":[
    {"id":"a", "kind":"coupon", "shop":"demo-a", "sku":"blue-pair",
     "eligible":true, "threshold_fen":20000, "off_fen":500},
    {"id":"b", "kind":"percent", "shop":"demo-a", "sku":"blue-pair",
     "eligible":true, "threshold_fen":0, "off_bp":1000, "rounding":"floor", "cap_fen":1200}
  ],
  "claim":{"shop":"demo-a", "sku":"blue-pair", "basis":"order", "amount_fen":18600}
}
JSON
python -m newswire.promo_check --help
python -m newswire.promo_check "$work/offer.json" > "$work/report.json"
cat "$work/report.json"
python -m unittest discover -s tests -p test_promo_check.py
```

## 读结果

- `reconciled` 表示按录入条件可复算一致。把上例宣称金额改成 18000，会得到 `conflict`，差额为 +600 分。矛盾仅针对这组条件，可能还有漏记优惠。
- `unverifiable` 表示条件缺失、互不适用或规则不支持。比如删除运费后整单无法比较，改成另一店铺后即使算术差额为零也无法验证。看 `reasons` 查缺项。此时所有数字仅为假设演算，不能归给某店或某个 SKU。
- `trace` 记录依次抵扣和剩余商品金额。无法算下去时只保留已算步骤。可比时 `delta_fen = expected_fen - claimed_fen × multiplier`。按件或按套比较用商品合计对比宣称金额乘总件数或套数，不把均摊余数四舍五入。尾款另有差额时看 `balance_delta_fen`。
- 三种结果均以 0 退出。非法输入以 2 退出。程序调用可用 `newswire.promo_check.check(row)`，非法输入抛出 `ValueError`。

## 输入约定

每次一个 UTF-8 JSON 对象，最多 32 KiB，禁止重复键、额外字段及算式。金额均为整数分，范围 0 到 10¹²，套价须大于零。数量为 1 到 10000 的整数。店铺、规格、地区和步骤标识各限 1 到 96 个可打印字符。未知用缺字段或 null，明确免运、免税、无门槛时才填 0。只录入公开代号，不填账户、地址或券码。

- `shop` 包含平台和店铺身份，`sku` 包含完整选项和包装。基准、`claim`、每步要独立核对这两个标识。单套基价为 `pack_fen`，购买 `packs` 套，每套含 `pieces` 件。单件商品按一件一套填。
- `claim.amount_fen` 按 `basis` 指定口径。可选商品合计 `goods`、每套 `pack`、每件 `piece`、整单 `order`、订金或定金 `deposit`、尾款 `balance`。只有整单加一次运费和税费。整单仅含目标商品，跨店凑单的其他商品不在内。所有口径都需确认 `region`、`shipping_fen` 和 `tax_fen` 才给出可比结论。
- `complete=true` 表示各步骤、顺序和适用条件已录全。无优惠时填 `steps=[]`。明确不限时填 `limited=false`。限时填 true，并给出 `starts_at`、`observed_at`、`ends_at`，如 `2025-03-01T10:00:00+08:00`。窗口含起点不含终点。多项活动取共同有效时段。多步或预售叠加优惠需明确 `stackable=true`。
- `steps` 按抵扣顺序给出，最多 16 步。每步填唯一 `id`、`kind`、店铺、规格、资格 `eligible` 和门槛 `threshold_fen`。只有明确可用才填 true。普通门槛对照该步之前的商品合计。抵扣金额按该步整体填一次。若规则按原价、分件或其他顺序计算且无法转换，设 `complete=false`。

| kind | 计算规则 |
| --- | --- |
| member_price | 仅限首步，用会员单套价 pack_fen 替换原套价 |
| coupon、plus、allowance、reduction、trade_in | 券、PLUS、津贴、满减、换新补贴各减 off_fen。旧机估值和待返现金不直接抵扣 |
| percent | off_bp 是减免基点，九折填 1000。剩余商品合计乘基点除 10000，抵扣额按 rounding 取 floor 向下或 half_up 四舍五入，再限 cap_fen。明确无封顶填 uncapped=true 并省略 cap_fen |
| cross_shop | 用参加活动的 basket_fen 判断门槛，basket_off_fen 记录全篮优惠，仅减目标商品已知分摊 allocated_fen。没有分摊明细不猜比例 |

预售额外填 `"presale":{"paid_fen":1000,"credit_fen":1500,"balance_fen":16800}`。按上例商品优惠后 18300 分计算，实付定金 1000 分抵 1500 分，尾款 16800 分，商品合计 17800 分。普通订金等额抵扣时两项填相同金额。可省略独立抄录的尾款，提供时会核对。此模型只支持先优惠再抵定金、运税另计的情形。预售示例需同步更改宣称整单为 18100 分才会一致。
