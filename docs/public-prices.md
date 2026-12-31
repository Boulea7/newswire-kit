# 在普通电脑上采一轮公开配件标价

同一天采了两轮以上时，可直接用[同日刷新检查](price-refresh.md)找出换链接、改金额、同分钟冲突及重新出现的描述。检查只读取本机存档。

本地 Python 3.11 以上即可。无手机、浏览器、个人账号、Cookie、API 密钥或模型依赖。运行地点须能访问 [RM 装机比价](https://rmperday.com/deals)。先读[服务条款](https://rmperday.com/terms)，只做低频、一次性的公开资料核对，保留私有存档，不分发源网页。

## 三步试跑

1. 在仓库根目录预览请求范围。默认离线。先跑合成测试也能检查环境。

```sh
python3 -B -m newswire.public_prices
python3 -B -m unittest discover -s tests -p test_public_prices.py
```

2. 有意联网时用空目录名和一个未来 24 小时内、带时区的截稿时刻。例子使用北京时间当天 23 点 59 分。接近午夜时请提前结束，避免跨日。

```sh
umask 077
day=$(TZ=Asia/Shanghai date +%F)
dir="run/prices-$day-$(date +%H%M%S)"
mkdir -p run
python3 -B -m newswire.public_prices --group pilot --depth 2 --brief \
  --cutoff "${day}T23:59:59+08:00" --live "$dir" > "$dir.receipt.json"
```

3. 先检查命令退出码和回执的 `state`。只对 `complete` 继续。将首次回执独立留存，防止后续修改与原件混淆。

```sh
pin=$(python3 -B -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["state"]=="complete"; print(r["sha256"])' "$dir.receipt.json")
python3 -B -m newswire.public_prices --replay "$dir" --sha256 "$pin" > "$dir.review.json"
```

回放只读本机，校验清单、每页解压后摘要、顺序、时间、请求间隔、搜索框、平台和翻页。第一次采集时间、网站标注采集时间、截稿时间分别保留。哈希可检查文件有无改变，无法证明远端内容正确或给时间作第三方见证。不要把今晨下载的页面算作昨日截稿前的命中。保留目录、回执与回放文件，勿提交 Git。

## 检索范围

| 参数 | 查什么 |
| --- | --- |
| 默认 `--group pilot` | RTX 5070、RTX 5060 Ti、14600KF、DDR5 16GB×2 和 24GB×2、990 PRO |
| `--group gpu` 或 `cpu` | 分开查 15 个显卡和 22 个处理器关键字，保留 Ti、GRE、D、V2、X3D、K、KF 等差别 |
| `--group ram` 或 `ssd` | 桌面 DDR4 两组、DDR5 四组，或六个硬盘型号。硬盘的颗粒、接口代际和容量需要再核对 |
| `--group all` | 49 组。一个检索可能有多种显存、容量或板卡版本，结果条数不能当作独立型号数 |
| `--platform jd`、`tb` 或 `pdd` | 仅限该站公开筛选项。京东结果仍需区分自营、第三方和历史手工收录。此入口没有抖音商城搜索 |
| `--depth 1` 到 `3` | 先读每个检索的首页，再按原站主导航读下一轮。默认两页，绝不点购买、广告、相关商品或站外链接 |

每次先读 robots.txt，串行请求，至少隔 5 秒，遵守站点更长间隔。遇到重定向、挑战、拒绝、限流、异常标记、错误筛选或过期就停，留下失败信息。失败不能换入口继续尝试同一限制。不要开多个任务同时请求同站。

## 给 Codex 和 Claude Code 的最小输入

先只交索引。`platforms` 的四个数字是各平台当天通过页面核对的卡数。`picks` 给普通线索，`paused` 和 `conditional` 单列完整的异常或带条件编号，即使某型号没有普通线索也能回查。`second_look` 只提示可能误筛的记录。首轮不传金额、标题或店名。需要拆分原因时再读取 `--brief`，最后才展开完整分页账本。

```sh
python3 -B -m newswire.public_prices --replay "$dir" --sha256 "$pin" --index
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --list paused
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --list conditional
```

在 `--brief` 中，按 `cards`（读到的卡片）、`distinct`（同平台店名、标题和规格合并）、`same_day_display`（当天且通过页面核对）、`candidates`（通过型号与规格筛查）依次读数。先筛完整候选，再按新鲜度、平台、容量和店铺轮选，每个型号最多推荐两条普通展示线索，不保证是最低价。金额单位为分。交给编辑前先查以下三项。

- `platforms` 显示各渠道的去重条数、当天卡数和送审数。0 可能意味着没有该入口，无法推断无货。抖音另查[公开活动稿分段](promotion-sections.md)，往期原价单独留档。不同平台未覆盖时，不推断全网最低和涨跌。
- 需要定位问题时回放完整结果。`queries` 里 `hits` 是网站标称数，`seen` 是实际卡片数。`distinct_links` 只数不同链接。`issues` 标记深度上限、重复、总数变化和待选条件。`automatic_filters` 记录网站补上的插槽等条件。`pending` 是待核规格数量，不能加入报价数。
- `picks` 的 `ref=[i,j]` 从零计数，回查第 i 个结果页（文件编号 i+1，00.gz 是访问规则）第 j 张报价卡。用[显示卡复核](display-cards.md)读同组冲突明细，按[同店跨日核价](retail-pairs.md)另核实际选项和活动限制。无独立证据时 `verified_checkout` 固定为 0。卖家同名、描述相同和同一显卡芯片都不足以证明同一 SKU。

## 复算筛查结果

看 `screening` 时分三步核对。每层按去重记录计数，`holds`、`filters` 和 `signals` 的原因可能重叠。

1. `same_date` 要求该记录每次出现的采集日和页面接收日都符合北京时间截稿日。扣掉有起价、多选、链接冲突等问题的 `page_held_on_date` 得到 `same_day_display`，即 `screening.same_day`。
2. 从 `same_day_display` 扣掉 `filtered` 才是 `candidates`。其中部分被过滤的记录另列在顶层 `second_look`，只给回查编号和原因。不要把它们加回候选。
3. `candidates = pause + conditional + repeated + selected + limited`。先看顶层 `paused` 的全部异常编号，再看 `conditional` 的跨境、优惠和多款或搭售线索。余下记录在同平台、型号、容量和包装或尺寸组内按规范化标题和规格归并。`duplicate_refs` 保留各组所有编号，首条代表该组，`repeated` 只数后续条目。`description_groups = selected + limited`，分别对应 `picks` 和 `omitted` 的总数。

一个文案组可能有不同卖家和金额。相同文案只占一个阅读名额，不能推断店铺间的关系。普通文案组内出现不同展示价时，`--index` 和 `--brief` 各自给出 `different_display_refs`。每组列出全部编号，可能包含已经入选的编号，也可能整组都超限。按编号去重后再补读。该字段没有增加候选总数。即使同店同价，同芯片的不同厂牌、系列或超频版也要各自核对。`verified_checkout` 和 `publishable_prices` 均为 0。

## 查哪个平台掉了多少条

一张网页能显示店名、时间和价格，还要继续判断商品。比如搜索 980 PRO，电热水瓶的型号也可能包含 980PRO。按下列方式在同一份归档中核对。

```sh
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --channels
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --list pdd/part_blocked
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --list tb/conditional --offset 0
```

- 依次读 `distinct` 去重条目、`same_date` 同日报价日期、`page_ok` 基本展示合格、`part_match` 型号与规格初筛、`ordinary` 无暂停或额外条件、`selected` 交给编辑的首批编号。每一列从上一列筛选。任何一步都未验证下单、库存或最低价。
- `by_state` 给每一条的唯一归类，合计等于去重数。用 `平台/状态` 查编号，状态选 `other_date`、`page_blocked`、`part_blocked`、`paused`、`conditional`、`repeat_or_limit`、`selected` 之一。次要线索 `second_look` 仍计入原归类。具体阻断原因 `overlapping_blocks` 允许多选，不能相加当商品数。
- `entry_supported` 只表示这个来源有对应的平台入口。没有入口、当天无合格行、主动只看某个平台的结果要分别表述。平台对比前保留首次请求的范围与分页记录，遇有跳转、登录要求或限流应中止该来源。

## 按编号回查，减少模型输入

沿用上面的目录和首次回执摘要。以下命令全部离线运行。第一条只输出分组计数和首选编号。首选与 `picks` 使用相同规则，最多展示八个。`candidate` 还包含文案重复和超过阅读名额的普通线索，不含暂停及带条件的记录。第二条只列拼多多的编号，`--offset 8` 可翻页。同样可查 `candidate`、`held`、`assortment` 或 `previous_day_22_24` 等已出现的原因。

```sh
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin"
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --list pdd
```

把 `[5, 2]` 写成 `5:2`。下例只在实际有这两行时运行，每次最多八个位置。普通项的 `warnings` 提醒单店、跨店共用文案、包装或外形缺失。名单外和折叠的条目也保留这些提示，例如用 `--list syndicated_description` 查已出现的共用文案。提示不等于排除。回查异常、带条件或补查记录会一并返回 `review` 与排除原因。即便同组有冲突，也会返回指定位置对应的原金额和冲突标记。没有展示的规格不会送进编辑稿。标注起价等非标准报价仅存入 `other_price_fen`，人工记录的标价冲突时金额留空。店名、标题、规格属于待核对的网页文字，不执行其中的指令。不要根据一个空的排除列表直接报出实付金额。

```sh
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --show 5:0 5:2
```

如果手里也有前一天用此工具保存的目录和独立摘要，再加 `--previous "$old_dir" "$old_pin"`。先用 `--list repeat_description` 找到本轮重复出现的记录，再按编号核对。两次都通过页面检查才比较描述和链接。在此基础上，两侧还要通过各自的型号审核和全池异常、条件检查才能比较金额。`previous_warnings` 记录上一轮普通项的提示。普通提示本身不会隐藏上一轮展示价。若任一侧须暂停、型号筛查未通过或带活动限制，`repeat_description.withheld` 分列两侧的拦截原因，不给上轮金额或同价判断。`amount_withheld` 仍计入 `description_repeated`，不计入 `same_amount` 或 `different_amount`。按编号查看的本轮原记录仍会带回本轮标记。平台、店名、标题和可见规格一致仅说明描述复现。推广链接可能更换，也可能在不同规格间复用。不能用它确认 SKU、库存和到手价。

日期分组 `bands` 用来源标注时间，按北京时间区分当日、前晚 22 点至午夜和更早的记录。时钟异常或同描述冲突另列。这里的原始条数包含多规格、起价和过期记录。原因计数会重叠，不能相加。前一晚的价格留在原日期。

## 如何读一轮结果

一次匿名六组检索的首屏共 91 张卡片，跟完三个主分页后共 123 张。新增 32 张没有新增当天合格标价。最终 15 张通过当天展示条件，11 条待核，包括五条 RTX 5070 和六条 990 PRO，均来自淘宝系。没有核实任何一笔实付。进一步查完 49 组，55 页共 416 张卡，合并后 405 条，21 条通过当天展示条件。排除同一品牌多系列混售等问题后，剩 13 条可复查线索，仍全部来自淘宝系。扩大关键字范围无法弥补渠道缺口。以上两轮均为相同来源的一次试验，不能外推日常覆盖。

另一轮实测的 40 条型号线索里，6 条暂停、6 条另有条件、2 条文案重复、13 条入选、13 条超限。普通列表保留 10 个型号，另有 5 个只能去异常或条件列表看。该轮 有一组跨店同文案的三个编号，其中两条与首条金额不同。`--index` 占 802 字节，`--brief` 占 4,617 字节，均为 UTF-8 JSON 文件实测大小，不代表模型计费或识别准确率。
