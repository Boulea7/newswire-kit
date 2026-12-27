# 小模型提炼

大批标题可先走[备用页初筛](sweep-worker.md)。下文用于提取短证据。数字保留原句，区分大小写、币种、量级、速率和计费分母。无法确认单位时回读原文。不能用英文单词的开头推断瓦数或字节，例如 `12 weeks` 表示 12 周。

默认离线，只接收筛选后的卡片。以下示例可直接在项目根目录运行。

```python
from newswire.worker import jobs, extract, verify

cards = [{"id": "00000000000000000001", "title": "显卡升级",
          "excerpt": "显卡于1月2日增加16 GB内存。"}]
job, = jobs(cards)
print(extract(job))
answer = [{"id": cards[0]["id"], "quote": cards[0]["excerpt"], "object": "显卡"}]
print(verify(job, answer))
```

实际输入用 `select(... )["cards"]`。每批至多 12 条，默认 6400 字节，按整个 job 的紧凑 UTF-8 JSON 计算，含提示词和转义。单条超限报错。字节数不能精确预测计费 token。

- 离线 Agent 或兼容聊天模型读取 `job["messages"]`。用户消息仅含多行 `[id,title,excerpt]`，不含链接、发布时钟、全文及来源元数据。原文依然可能含敏感信息，交给外部模型前逐批预览。禁用工具和文件访问。
- 只接受 `{"items":[...]}`。保留本地原始 job，将回复的 items 列表交给 `verify`。逐行核对顺序和 ID，quote 原样选择完整标题或摘录，object 从中连续复制 2 至 40 字，无合适对象填空串。漏项、增项、改写、额外指令和篡改本地字段都会导致整批失败。可手动改用 `extract(job)`。
- 本地从 quote 匹配 figures 和 times，原样保留，不推断时区或发布日期。risk 和 review 也由本地生成。疑似指令整条清空并标记 quarantined，需回源查看。其他提示覆盖传闻、仅有标题、数值和日期上下文、原始出处。匹配规则可能漏报或误报，摘录内出现某词也不能证明它就是报道对象。所有字段均作为不可信资料，编辑仍需回查原文、独立性和冲突，不能据此自动发布。

## 可选 DeepSeek

仅在另行确认本批可外发且接受计费后，才由调用方传入 `consent=True`。需显式提供环境变量 `DEEPSEEK_MODEL` 和 `DEEPSEEK_API_KEY`，不读取配置文件。模型名按[官方说明](https://api-docs.deepseek.com/)选取。固定 HTTPS 主机 api.deepseek.com，一次 [Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) 请求，关闭思考，不启用工具，不跟随重定向，不重试。每批 job 上限 6400 字节，模型参数另计，每条分配 256 个输出 token，全批共用。套接字超时 30 秒，响应上限 64 KiB。截断、空回复或校验失败均报错。

测试只用合成卡片和模拟连接。未读取真实凭据，未实测网络、模型可用性、输出质量、延迟或费用。
