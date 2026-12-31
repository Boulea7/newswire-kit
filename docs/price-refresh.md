# 区分页面刷新和标价变化

同一天早晚各查一次，一家店的商品从第二页到了第一页。先看两次页面标注的采集时刻，再看金额。链接变了，既不能断定换了商品，也不能把两个不同的链接算成两家店。

## 本地试跑

Python 3.11 以上，使用标准库。合成测试会在临时目录模拟两次采集，核对读回、换页、损坏和时间倒退，不访问网站。

```sh
python3 -B -m unittest discover -s tests -p test_price_refresh.py
python3 -B -m newswire.price_refresh --help
```

已有同一北京时间自然日的两份或更多[公开比价存档](public-prices.md)后，用各轮采集时留下的 SHA256 查验。以下变量应指向各自目录和回执中的原始校验值。顺序固定为从早到晚。

```sh
compare_displays() {
  python3 -B -m newswire.price_refresh \
    --run "$early" "$early_pin" --run "$late" "$late_pin" "$@"
}
compare_displays
compare_displays --platform tb --list different
compare_displays --list refreshed --offset 0
```

需要第三轮时再加一个 `--run`。最多 24 轮。每轮须原样通过采集计划、页面和时间校验，品类、平台范围和分页深度一致。按整轮的开始与结束检查先后，前轮结束须早于下一轮开始，跨午夜、损坏、重复和交叠都会拒绝。不同天的对比见[跨日回查](display-cards.md)。

## 先看分母

`rounds` 里 `pages`、`page_cap_queries` 是全轮页数和到达翻页上限仍有下一页的检索数。这两个指标不能证明覆盖完整，规格待选、总数变化和重复命中另查原始回执的 queries。其余计数可按平台筛选。零条只表示这批没有看见。每一轮把平台、店名、标题和规格文字相同的卡合起来，保留页面、配件、活动和异常筛选。即便没进入推荐短名单也会复查。标题参数在同一轮不一致的卡暂停。`eligible` 指这一轮允许核对展示金额的描述数。

`pairs` 只比相邻轮次。第 1 对是第 1、2 轮。`union` 是两边出现过的描述并集数，`compared` 只计重复观察、刷新及两类展示金额差异。每种描述在 `states` 里只算一次，不能把多对相加当独立商品数。先查 `different`、`large_difference` 和冲突，再查缺测及通过筛选的新增线索。

|状态|含义|
|---|---|
|`new`、`returned`、`absent`|在本批首次看到、间隔一轮以上又出现、本轮没看到。首见和重现的行仍可能被拦。缺测不补价。|
|`held_both`、`became_held`、`cleared`|两次均待核、变成待核、刚通过。均不比金额。|
|`parameters_changed`|额外标题参数变了，停止比较。|
|`clock_back`、`clock_conflict`、`unresolved`|页面时钟早于已见时刻、同分钟金额冲突、前次观察还不能用作基线。缺测也不抹去同分钟争议。须等新的可信基线，未来时刻不作基线。|
|`repeat`|页面标注的采集分钟和展示金额都相同。|
|`refreshed`|采集时刻前进，展示金额相同。|
|`different`、`large_difference`|采集时刻前进，金额不同。较高金额达到较低金额的两倍单列复核。|

`link_changes` 和 `not_after_prior_end` 是各状态的子集。前者记链接标识变化，后者记采集分钟虽前进但仍未晚于前轮结束的线索。无法从抓到的时间推断店家何时调价。

`--list` 每次返回至多 8 对编号，`--offset 8` 继续。`old.ref` 和 `new.ref` 分别在各自的存档用 [price_reader 的 --show](public-prices.md) 读回，并核对两侧警告。清单默认不含金额、原文或跳转链接。平台交易 SKU、所选变体、库存和结算条件仍须独立核实。展示金额变化不进入实付统计。
