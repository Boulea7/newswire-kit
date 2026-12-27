# 粉象比价公开快照

仅用标准库读取离线副本。每个输入目录放同一批次的成对文件，每个 URL 一份。每对包含 gzip 压缩的 UTF-8 HTML 和同名 JSON，后者记录公开页 url、HTTP status、解压后的 bytes 与 sha256、带时区的 start、received 和 available。输出放到输入目录之外。解析器不联网，不跟进跳转或记录操作按钮、账户字段和脚本。快照与报告保留在仓库外。

```sh
python -m unittest discover -s tests -p test_public_offers.py
python -m newswire.public_offers snapshots > report.json
```

- 每页独立检查状态、摘要、大小和时间顺序。observed_at 是请求开始，received_at 是接收完成，available_at 是存档可用时间。data_at 来自页面的北京时间。任意输入失败时整批以非零状态退出。
- products 中保留型号 model、主规格 primary_variant 和各规格 variants。offers 每行对应一条展示记录。以完整型号、variant 与店型 shop_label 区分，保留重复行，不推算商户数。单条容量不能证明原厂单条，套条也不能证明未拆。合并颜色、默认包装、未知平台和促销条件见 risks。京东自营店、官方店与第三方店铺分别保留。缺少某平台报价不能推断该平台无货。
- price_fen 为平台公开券后展示价，单位分。库存、成色、具体店铺和到手总价未知。仅统计 offers 表，包括折叠规格。展示行数 shown 可能小于页面报告的 total。min_fen 只覆盖本页展示行，primary_min_fen 只覆盖主规格。
- 更新日按页面时钟回溯 0 至 7 个自然日，支持跨年。粉象当前价通常采用最近 3 天刷新价，更低价停更未超过 7 天时可能保留上次确认价。age_days 按接收日计算，满 3 个自然日保守提示，超过 7 天标为过期，行时间精度仅到日。
- categories 保存分类证据。comparison 按公开商品链接匹配，分类当前最低列与 data-price 必须相符。单规格价格不同标为 conflict。多规格仅提示与主规格相符或规格不确定，不跨规格计算差额。分类和详情更新时钟可能不同。

按[引用说明](https://compare.fenxianglife.com/about/embed.html)和[数据说明](https://compare.fenxianglife.com/about/data.html)使用。AI 或个人少量引用时使用 attribution 中的“据粉象比价监测，截至某日”并附对应商品页链接，保留时效和口径。禁止批量数据商用。
