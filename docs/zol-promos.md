# 离线复核 ZOL 历史促销

在项目根目录用 Python 3.11+ 和标准库运行。参数可传多个本地封存目录。命令只向标准输出写一个 JSON 数组，不访问网页、不解析短链跳转、不执行页面脚本。

```sh
python3 -B -m unittest discover -s tests -p test_zol_promos.py
python3 -B -m newswire.zol_promos --help
python3 -B -m newswire.zol_promos run/archive-a run/archive-b
```

每个目录限 1 至 100 页。只接受以下封存格式。

- `integrity.json` 的 `files` 列出其余全部文件名与原始字节 SHA-256，`available` 记录封存时间。目录不能夹带输出文件或符号链接。
- `intent.json` 有 `started_at` 与按顺序排列的 `targets`。仅接受 diy、pc、news 三个 ZOL 子站的 HTTPS 数字文章路径（含 _all）、list.html 和 more 下的数字列表页。
- 每个目标对应从 0 开始的序号 HTML 文件，严格按 GBK 解码。每个主机另存 `主机名.robots.txt`。
- `requests.json` 数组为每个目标及 robots 文件各保留一条 `url`、`status`（ok）、`http`（200）、`mime`（text/html 或 text/plain）、`sha256`、`start`、`end`。时间用带时区的 ISO 8601。验证抓取时间在开始与封存之间。每个普通文件上限 2 MB，清单上限 128 KB。

封存或文章结构校验失败时命令退出 2，整批不输出。哈希只能核对内部一致性，无法证明来源真实性、采集授权或优惠有效期。测试中的 `archive` 提供最小合成样例。

## 读结果

按目录和目标原序返回。用 `source`、`file`、`sha256` 定位原件。`published_local` 保留网页显示时间，`received` 和 `available` 分别为请求结束与封存时间。每条都固定为 `historical_media_only`，`verified_retail` 始终为 false，不能纳入当天报价或价差统计。

- `listing` 只留来源，忽略导航、推荐及列表内的商品。
- `purchase_card` 只认正文主区内结构完整、经销商及链接一致的购买卡。`cards[].card_label` 保留卡面原值，不计算券后价。京东与天猫不透明跳转的 `product_id` 为 null。
- `tmall` 需要正文主区中同一张卡的天猫类型、经销商和允许的淘宝短链同时匹配。仅出现短链无法确认平台或 SKU，不展开、不猜测、不输出跟踪参数。
- `body_only` 没有购买卡。`body_links` 单列正文段落中可识别的拼多多、抖音或京东链接，按平台和字符串 ID 去重。正文提及平台不等于有商品。疑似商品链接但主机、路径或参数异常时只记 `rejected_links` 次数，不修复域名。
- `platform_conflict` 隔离跨平台线索。标题写拼多多、卡片写京东时仍保留京东卡供查错，不能给拼多多配价。

`system`、`multiple_products`、`condition_terms` 供人工筛查。整机不能拆成配件价格，多商品不共用一个报价。条件词可能有遗漏或出现在否定句中，须回读原段确认活动期、满减门槛、会员及支付限制。无命中也不能推定无条件。
