# 订阅已审核的快讯

在项目根目录执行以下命令。示例只含两条虚构快讯，导出只写本地文件。试用时请使用空目录，示例稿一旦进入档案，后续导出会保留它们。

```sh
python -m newswire publish examples/public.ndjson --out run/public
python -m newswire serve run/public --port 8876
```

在另一个终端查看订阅。最后一条命令会保持连接，可用 Ctrl+C 断开。

```sh
curl -fsS http://127.0.0.1:8876/healthz
curl -fsS http://127.0.0.1:8876/feed.json
curl -fsS http://127.0.0.1:8876/rss.xml
curl -N -H 'Last-Event-ID: demo-ai-001' http://127.0.0.1:8876/events
```

最后一条命令应先收到 `demo-hardware-001`，然后每 15 秒看到一次注释心跳。去掉请求头即可从头查看。保持连接，再向同一目录导出新稿，通常一秒内能看到新增事件。

## 编辑确认与存档

每行一个 JSON 对象。先确认标题、摘要、链接和 ID 都可以公开，再由编辑将 `approved` 设为布尔值 `true`。布尔值只记录编辑决定，服务不验证编辑身份。请限制输入文件和输出目录的写权限，别让抓取任务直接写入公开档案。

| 字段 | 约束 |
| --- | --- |
| `id` | 稳定且唯一的公开 ID。允许 1–128 个 ASCII 字母、数字或 `._:-` |
| `title`、`summary` | 单行纯文本，分别最多 512、4096 个字符 |
| `desk` | `ai` 或 `hardware` |
| `published` | 带时区的 ISO 8601 时间，如 `2026-01-01T09:00:00+08:00`。输出统一为 UTC |
| `url` | 最多 2048 个字符。使用 HTTPS、ASCII 域名和简洁路径。拒绝用户信息、显式端口、IP、片段及多数参数。只接受单个数字参数 `id`、`p`、`page`、`item` 或 `story` |
| `approved` | 缺失、数字 1 或字符串 `"true"` 都会跳过 |

只导出表中字段。HTTP 响应省略审批标记。程序会拒绝控制字符、部分常见凭据形式和异常链接，不访问外链，也无法识别所有密钥、内部域名、重定向或个人信息。编辑应检查每个公开字段。读者端用纯文本渲染标题和摘要。

每个目录只允许一个写入进程。事件按首次导出的顺序进入 `events.ndjson`，RSS 和 JSON Feed 按发布时间倒序排列。重复导出同一 ID 和内容不会重发。已批准的稿件校验失败或同一 ID 出现不同内容时，整批在写入前失败。更正稿使用新 ID。再次导出时取消批准无法撤回历史或读者已收到的副本。

请备份完整的 `events.ndjson`。每个文件独立原子替换，先写档案，再写 `rss.xml` 和 `feed.json`。若中途发生磁盘错误，先检查档案，修复存储后重跑同一批。也可调用 `newswire.publish.export([], directory)` 重建快照，`directory` 为 `pathlib.Path`。HTTP 服务从档案重新生成响应，不读取磁盘上的快照。档案缺失或校验失败时，健康检查和订阅请求返回 503，活跃流会关闭。请从可信备份恢复，避免手工拼接或截断。

## 浏览器与断线恢复

同源网页可使用浏览器自带的 `EventSource`。下例在当前页面生命周期内按 ID 去重。

```js
const seen = new Set();
const stream = new EventSource("/events");
stream.onmessage = ({ data, lastEventId }) => {
  if (seen.has(lastEventId)) return;
  const item = JSON.parse(data);
  console.log(item.desk, item.title, item.url);
  seen.add(lastEventId);
};
// 离开页面或停止订阅时调用 stream.close()
```

每条消息的 `id` 与稿件 ID 相同，`data` 是单行 JSON。浏览器自动重连时会带上 `Last-Event-ID`，服务从下一条续传。未提供游标或游标不存在时从头重放，非法格式返回 400。页面刷新会创建新的订阅。需要跨进程恢复的消费者应在处理成功后持久保存游标，并始终按 ID 去重。

## 小规模部署

服务仅绑定 IPv4 回环地址，默认端口 8876。它使用 Python 标准库，未实现认证、TLS 或跨域访问。以下 Caddy 配置仅示范转发三个订阅路径，域名为占位符。启用前应确认内容可公开、配置域名与访问策略，并在入口设置连接限制。保留 `/healthz` 供本机检查，不要把整个目录挂成静态站点。

```caddyfile
news.example.org {
    @public path /events /feed.json /rss.xml
    reverse_proxy @public 127.0.0.1:8876
    respond 404
}
```

Caddy 会即时转发 `text/event-stream`。若前面还有 CDN 或网关，请保留 `Last-Event-ID`，禁用事件流缓存和缓冲，确保空闲超时长于心跳周期。部署到自有站点时，请在 `newswire/publish.py` 修改示例 RSS 的 `_HOME` 和 `_TITLE`，并在 JSON Feed 中补上实际的 `home_page_url`、`feed_url`。

档案上限为 10,000 条或 8 MiB，达到上限后拒绝新增，不自动删除历史。请事先归档并规划新订阅地址。服务最多同时处理 16 个连接，其中最多 12 个事件流。流名额满时返回 503，总连接满时直接断开。单次阻塞写入超时为 5 秒，每条流约 15 分钟后主动关闭，建议重连间隔为 3 秒。遇到 503 时，客户端应退避后重新建立订阅。

格式与代理行为详见 [WHATWG Server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html)、[JSON Feed 1.1](https://www.jsonfeed.org/version/1.1/)、[RSS 2.0](https://www.rssboard.org/rss-specification) 和 [Caddy 流式转发](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#streaming)。
