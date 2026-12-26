# 本机 SSE、RSS 和 JSON Feed

`publish` 只把已经通过校验的公开条目写入一个专用目录。`serve` 只监听 IPv4 loopback，不向局域网或公网暴露。

```sh
python -m newswire publish approved.ndjson --out run/public
python -m newswire serve run/public --port 8876
```

端点如下。

- `GET /healthz` 返回本机健康状态。
- `GET /feed.json` 返回 JSON Feed。
- `GET /rss.xml` 返回 RSS 2.0。
- `GET /events` 返回 SSE。使用 `Last-Event-ID` 续传，服务器会定期发送 heartbeat，并在 15 分钟后关闭连接。

服务端只读取 `events.ndjson`，不会把目录里的任意文件当作网页提供。无效游标、非 loopback 监听地址、敏感字段和重复 ID 会被拒绝。把 feed 转发到公网或接入飞书前，仍需在网关层配置身份验证、速率限制和人工外发审批。
