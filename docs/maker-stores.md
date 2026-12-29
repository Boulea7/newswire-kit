# 从厂商网页找店铺入口

在项目根目录用 Python 3.11+ 离线运行。可传一个或多个存档目录，截稿时间必须带时区。

```sh
python3 -B -m newswire.maker_stores run/shops run/news --cutoff 2026-12-30T08:00:00+08:00
python3 -B -m unittest discover -s tests -p 'test_maker_stores.py'
```

先按[公开网页采集](supply-capture.md)保存一批。工具按 `intent.json` 的目标顺序从 0 开始找文件，检查 `integrity.json`、原始摘要、整批可用时间和请求起止。新采集的三个页面依次为铭瑄、佰维列表和佰维新闻页。

仅手工旧导出可以只有 `requests.json` 和网页，缺少批次标记时无法证明确切可用时刻，只供找入口。旧导出使用下列固定文件名。其他页面不参与核验。

- [铭瑄电商合作伙伴](https://www.maxsun.com.cn/shop/dianpu/) 对应 `0.html`，按 GB18030 解码。取商城图片关联的 `Maphezuo` 矩形热区，记录四个坐标。只收京东数字店号、天猫 maxsunsm 和拼多多商城链接。去掉已知追踪参数，拼多多保留 `mall_id`。
- [佰维新闻列表](https://www.biwin.com.cn/article) 或[指定新闻页](https://www.biwin.com.cn/article/530) 对应 `2.html`，按 UTF-8 解码。只取页脚「友情链接」下「HP惠普」指向的已核对京东地址。两页共用页脚，重复出现只算一个入口，不能据此称为佰维店铺。

每个目录的 `requests.json` 是请求数组。目标记录须有准确的 `url`、带时区的 `start` 和 `end`、整数 `http` 200、`status` 为 ok、`mime` 为 text/html、HTTP GMT 格式的 `server_date` 及原始字节的 `sha256`。按请求结束时间判断是否赶上截稿，服务器时间按秒核对。每个文件只接受一条目标记录。摘要仅校验本地一致性，无法证明存档来源或整批何时可用。

标准输出为单行 JSON。先看 `failures`，有失败时退出码为 1。单页失败会保留其他通过的页面，日志歧义则整次拒绝。`seeds` 按店铺网址合并，每条引用为「来源序号、坐标或锚文本」。从 1 开始查 `sources`，其中 `batch` 按命令行目录从 1 编号，可回查文件、原网址、抓取时间和两份摘要。

`publishable` 恒为 false。工具不访问店铺、不执行脚本。图片热区没有可读店名。店铺经营主体、自营身份、具体商品、库存与价格都需另取证。
