# ROG 中国显卡官网参考价

用 Python 3.11+ 在项目根目录离线复核已保存的规格页。工具仅读取指定目录，结果为标准输出 JSON。

```sh
python3 -B -m newswire.brand_store run/rog --cutoff 2025-01-01T08:30:00+08:00
python3 -B -m unittest discover -s tests -p 'test_brand_store.py'
```

将示例路径和带时区的截稿时间换成实际值。支持猛禽 RTX 5070 O12G、猛禽 RTX 5070 Ti O16G 和夜神 RTX 5080 O16G。新增型号需独立核实规格页地址、型号、核心、显存及官方购买链接中的商品号。

- `requests.json` 按串行请求顺序记录数组。每项含 `url/start/end/http/status`，成功页另含 `server_date`（HTTP GMT 时间）、`mime`（text/html）和 `sha256`。成功规格页依次存为 `0.html`、`1.html` 等。开头的 robots.txt 404 单列提示。
- `integrity.json` 的 `files` 映射各 HTML 和请求日志文件名到 SHA-256，`available` 是整批可用时间。时间使用带时区的 ISO 8601。日志和页面摘要仅用于一致性核对。整批须在截稿前可用，服务器时间按秒与请求区间核对。
- `observations` 每个型号最多一条。只认页头购买栏的 ASUS estore 价格，忽略脚本和显式隐藏节点，重复价格须一致。页面布局变化、可见门槛、冲突或异常请求记入 `failures`，退出码为 1。整批清单或时序失效时不输出任何报价。

`price_cny` 为 HTML 中的官方参考金额，保留两位小数。工具不加载 CSS 或执行脚本，`no_price_class` 记录页头的 noPrice 标记。实际显示、地区库存、会员要求及结算价均为未知。不同视口的重复字段只算一个来源，不能据此推断成交或市场行情。
