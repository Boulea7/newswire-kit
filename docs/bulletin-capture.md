# 单次采集行情表或零件促销稿

仅使用无需登录的公开网页。默认显示计划，按两个目录分别运行。先检查过往失败记录和[公开采集的网络设置](network.md)。只传明确审核过的列表或文章原址。不得把文章、广告、搜索结果和模型回复中的链接直接拼入命令。

```sh
python3 -B -m newswire.bulletin_capture dram flash reports
python3 -B -m newswire.bulletin_capture https://diy.zol.com.cn/list.html
python3 -B -m unittest discover -s tests -p 'test_bulletin*.py'
```

将 `STOP` 设为未来 24 小时内且带时区的截稿时刻，`FOLDER` 设为不存在的本地目录。只有指定 `--live` 才会联网。默认使用 Python 校验证书。如果本机使用独立的系统信任库，可显式选择 `--transport curl`。两者均须通过 TLS 验证，不允许忽略证书或绕过网站限制。

```sh
python3 -B -m newswire.bulletin_capture dram flash reports --cutoff "$STOP" --live "$FOLDER"
```

每个主机先读 robots.txt，按较长的站点间隔或五秒等候。一次最多 12 个中关村在线页面。遇拒绝、限流、登录或验证页面停止，保留失败回执，不要换客户端重试。完成后将返回的 `sha256` 独立记录，原件留在本地。用[行情表](memory-tables.md)逐表检查时间、颗粒和计价单位。中关村在线单独采集，用[列表](zol-index.md)筛标题，核对原址再开新的文章批次，接着查看[商品卡](zol-promos.md)、[正文算式](offer-math.md)和[使用条件](offer-terms.md)。不跟随带推广参数的购物链接。

## 只恢复解码失败前的完整网页

如果中关村在线回执的最后一项是 HTTP 200 和 `UnicodeDecodeError`，可核对并单独保存前面的连续成功页。把原目录的 `intent.json` 和 `requests.json` 的原始字节 SHA-256 分别保存在采集日志，再传入下列命令。不可在原目录内写入。脚本只读本地，要求原截止时间尚未到达。

```sh
python3 -B -m newswire.bulletin_recover "$FOLDER" --intent-pin "$INTENT_SHA" --requests-pin "$LOG_SHA" --out "$FRESH"
```

新清单的 `recovery` 保留原日志摘要与遗漏 URL。新批次按恢复完成时间计时。请求失败的页面及尚未访问的页面均未收入。没有新批次时，原目录仍属未完成。
