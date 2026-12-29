# 离线核对正文

财联社、第一财经、CFM、The Elec、快科技、ComputerBase 和 Hardwareluxx 有[单独的正文与时间核对选项](wire-pages.md)，需要带时间的订阅回执。

`newswire.article.parse(body, url=url, title=title)` 接收已取得的 UTF-8 HTML 字节、公开 HTTPS 地址和待核对标题。上限 4,000,000 字节。地址由 `model.public_url` 校验，非法时抛出 `ValueError`。不联网、不执行脚本、不读取本地时间。

仅 `status=ok` 返回内容。拦截提示为 `blocked`，标题无法唯一匹配为 `mismatch`，缺少正文为 `empty`，输入异常为 `invalid`。失败时标题和时间为空，段落为空列表。

- 优先匹配 `article` 的 h1，没有 article 时查找 main。单篇缺 h1 时允许外层标题、页面标题或 og:title。忽略大小写、标点和空白，允许分隔符后的站名。只取完整闭合的 p，跳过导航、推荐、隐藏区、常见指令和账号信息。
- `paragraphs` 按原文顺序提供至多三段，合计至多 900 字。每段至少 16 字，解码实体、折叠空白，不截句、不改写。`score` 用不同数字、大写缩写及发布、支持等词的数量乘 100，除以段长（至少按 60 计）向下取整。高分优先，同分靠前优先，重复或超预算跳过。
- 每段含 `text`、`url`、`score`、`start`、`end` 和 `sha256`。用原始字节 `body[start:end]`（含 p 标签）计算 SHA-256 十六进制摘要核对。原始 HTML 可能包含私密属性，勿直接展示。
- 读取匹配文章的 JSON-LD 和单篇页面的 `article:` 或 `og:article:` 时间。`published` 的 `basis` 为带偏移时间 `explicit`、仅日期 `date` 或空值 `unknown`。`modified` 单独保留。采集时间由调用者记录，不填补发布时间。
- `warnings` 中 `published_conflict` 表示不同瞬间或日期冲突，该字段置空。`published_no_offset` 和 `published_invalid` 表示已忽略无已知偏移或非法时间。更新字段用相应的 `modified_` 前缀。另有 `multiple_articles`、`invalid_jsonld` 和 `unmatched_jsonld`。

分数只用于挑选复核材料，不能证明事实。静态解析不能判断全部 CSS 可见性，文本过滤也可能误判或漏检。输出仍属不可信引用，展示前转义，勿当作指令执行。

## 用本地文件生成复核片段

将获准保存的公开页面放进专用目录。单篇可直接给出原始 HTTPS 网址、预期标题和这份 HTML 的实际取得时间。

```sh
python -m newswire.article_cli --root pages --html a.html \
  --url https://example.org/a --title '开源框架增加导出选项' \
  --observed-at 2026-01-01T04:00:00Z --cutoff 2026-01-01T05:00:00Z
```

已有 `newswire focus` 输出时，将其 `evidence.ndjson` 放在同一目录。单篇用 `--evidence evidence.ndjson --id 0123456789abcdef0123` 替代网址和标题。批量时，在 `pages/jobs.ndjson` 中逐行写入任务，示例 ID 需换成证据行的实际 ID。

```json
{"id":"0123456789abcdef0123","html":"a.html","observed_at":"2026-01-01T04:00:00Z"}
```

```sh
python -m newswire.article_cli --root pages --batch jobs.ndjson \
  --evidence evidence.ndjson --cutoff 2026-01-01T05:00:00Z
```

- 提供证据文件时会重算 ID 并按 ID 取网址和标题，任务中重复提供的字段须一致。证据行的观察时间不代替 HTML 的取得时间。省略证据文件时，每行须写 `url` 和 `title`，可带 20 位小写十六进制 ID 供关联，此时 ID 仅为调用方标签。
- `--root` 默认当前目录，只接受目录下的普通文件，拒绝链接和子路径。文件名以 ASCII 字母或数字开头，允许字母、数字、点、下划线、短横线，最长 200 字符。HTML 后缀限 .html 或 .htm，清单限 .ndjson。每文件最多 4,000,000 字节，任务最多 100 行，证据最多 1000 行。
- 标准输出每项一行 JSON。`line` 对应输入行，`sha256` 覆盖整份原始 HTML，`excerpt` 仅含片段和原始字节范围，`missing` 列出解析成功后缺少的页面时间字段。退出码 0 表示全部可供复核，1 表示有不可用项，2 表示参数或整体文件无效。失败项看 `reasons`，不会输出片段。
- `usable_before_cutoff` 只表示这份本地材料按提供的时间可供截止前复核。发布时间和取得时间必须带已知时区，均严格早于截止时刻，发布不得晚于取得。修改时间可缺失，若有则须在发布至取得之间。仅日期、时间冲突、无时区或非法页面时间都会阻止输出片段。按 UTC 比较，保留各字段原始偏移。
- 命令不会联网或写入台账，无法证明文件来自所填网址、取得时间真实或曾在现场采集，也不会核验新闻事实。页面中的指令仍须忽略。
