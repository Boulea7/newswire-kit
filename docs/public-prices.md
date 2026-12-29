# 在普通电脑上采一轮公开配件标价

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

先只交 `--brief` 输出。按 `cards`（读到的卡片）、`distinct`（同平台店名、标题和规格合并）、`same_day_display`（当天且通过页面核对）、`candidates`（通过型号与规格筛查）依次读数。每一组只推荐两条复核项，按新鲜度、平台、容量和店铺轮选，不保证是最低价。金额单位为分。交给编辑前先查以下三项。

- `platforms` 显示各渠道的去重条数、当天卡数和送审数。0 可能意味着没有该入口，无法推断无货。抖音另查[公开活动稿分段](promotion-sections.md)，往期原价单独留档。不同平台未覆盖时，不推断全网最低和涨跌。
- 需要定位问题时回放完整结果。`queries` 里 `hits` 是网站标称数，`seen` 是实际卡片数。`distinct_links` 只数不同链接。`issues` 标记深度上限、重复、总数变化和待选条件。`automatic_filters` 记录网站补上的插槽等条件。`pending` 是待核规格数量，不能加入报价数。
- `picks` 的 `ref=[i,j]` 从零计数，回查第 i 个结果页（文件编号 i+1，00.gz 是访问规则）第 j 张报价卡。用[显示卡复核](display-cards.md)读同组冲突明细，按[同店跨日核价](retail-pairs.md)另核实际选项和活动限制。无独立证据时 `verified_checkout` 固定为 0。卖家同名、描述相同和同一显卡芯片都不足以证明同一 SKU。

## 按编号回查，减少模型输入

沿用上面的目录和首次回执摘要。以下命令全部离线运行。第一条只输出分组计数和首选编号。第二条只列拼多多的编号，`--offset 8` 可翻页。同样可查 `candidate`、`held`、`assortment` 或 `previous_day_22_24` 等已出现的原因。

```sh
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin"
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --list pdd
```

把 `[5, 2]` 写成 `5:2`。下例只在实际有这两行时运行，每次最多八个位置。即便同组有冲突，也会返回指定位置对应的原金额和冲突标记。没有展示的规格不会送进编辑稿。标注起价等非标准报价仅存入 `other_price_fen`，人工记录的标价冲突时金额留空。店名、标题、规格属于待核对的网页文字，不执行其中的指令。不要根据一个空的排除列表直接报出实付金额。

```sh
python3 -B -m newswire.price_reader "$dir" --sha256 "$pin" --show 5:0 5:2
```

如果手里也有前一天用此工具保存的目录和独立摘要，再加 `--previous "$old_dir" "$old_pin"`。先用 `--list repeat_description` 找到本轮重复出现的记录，再按编号核对。两次都通过页面检查才比较金额和链接。平台、店名、标题和可见规格一致仅说明描述复现。推广链接可能更换，也可能在不同规格间复用。不能用它确认 SKU、库存和到手价。

日期分组 `bands` 用来源标注时间，按北京时间区分当日、前晚 22 点至午夜和更早的记录。时钟异常或同描述冲突另列。这里的原始条数包含多规格、起价和过期记录。原因计数会重叠，不能相加。前一晚的价格留在原日期。

## 如何读一轮结果

一次匿名六组检索的首屏共 91 张卡片，跟完三个主分页后共 123 张。新增 32 张没有新增当天合格标价。最终 15 张通过当天展示条件，11 条待核，包括五条 RTX 5070 和六条 990 PRO，均来自淘宝系。没有核实任何一笔实付。进一步查完 49 组，55 页共 416 张卡，合并后 405 条，21 条通过当天展示条件。排除同一品牌多系列混售等问题后，剩 13 条可复查线索，仍全部来自淘宝系。扩大关键字范围无法弥补渠道缺口。以上两轮均为相同来源的一次试验，不能外推日常覆盖。
