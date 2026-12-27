# 离线核对公司公告

适用于已获准保存的巨潮资讯、东方财富公告 JSON 和 PDF。命令只读本地文件，向标准输出写 JSON，不联网或写入账本。Python 3.11 以上，无第三方依赖。

## 用虚构材料试跑

下例用带 PDF 文件头的合成字节测试散列和关联，不能用来测试 PDF 渲染。

```sh
d=$(mktemp -d)
python -B - "$d" <<'PY'
import hashlib, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
body = b"%PDF-1.4\nsynthetic test bytes\n%%EOF"
digest = hashlib.sha256(body).hexdigest()
(root / (digest + ".pdf")).write_bytes(body)
base = dict(company="000001", notice_number="2025-001", http=200, pdf_sha256=digest)
cn = dict(base, source="cninfo", id="41", signed_on="2025-02-01",
          observed_at="2025-02-01T16:36:00+08:00", available_at="2025-02-01T16:40:00+08:00",
          response={"announcement": dict(announcementId="41", secCode="000001",
                                         announcementTime=1738425600000, storageTime=1738398600000)})
em = dict(base, source="eastmoney", id="AN81",
          observed_at="2025-02-01T16:41:00+08:00", available_at="2025-02-01T16:42:00+08:00",
          response={"data": {"list": [dict(art_code="AN81", codes=[dict(stock_code="000001")],
                                           notice_date="2025-02-02 00:00:00",
                                           display_time="2025-02-01 16:32:01:023")]}})
(root / "input.ndjson").write_text("".join(json.dumps(row) + "\n" for row in [cn, em]), encoding="utf8")
PY
python -B -m newswire.issuer_release "$d/input.ndjson" --pdf-dir "$d" \
  --cutoff 2025-02-01T16:42:00+08:00 > "$d/before.json"
python -B -m newswire.issuer_release "$d/input.ndjson" --pdf-dir "$d" \
  --cutoff 2025-02-01T16:43:00+08:00 > "$d/after.json"
python -B - "$d" <<'PY'
import json, pathlib, sys
for name, count in [("before", 1), ("after", 2)]:
    report = json.loads((pathlib.Path(sys.argv[1]) / (name + ".json")).read_text())
    chain, = report["chains"]
    assert chain["published_at"] is None and not chain["issues"]
    assert len(chain["observations"]) == count and len(report["failures"]) == 2 - count
    print(name, count, "observations in one chain")
PY
```

## 输入与重放

一行代表一个平台上一份公告的完整见证。原始回执、附件引用关系及授权记录单独留在本地。只保留所需公开列，勿传账号、请求头、带凭据的链接或个人资料。每个平台的附件必须分别核实，不能把一方的散列直接抄给另一方。

- `id` 是平台记录号。巨潮用 `announcementId`，接受 `announcement`、`announcements[]`、`classifiedAnnouncements[][]`。东方财富用 `art_code`，接受 `data.list[]` 或单份详情 `data`。同一响应必须唯一选中一项。多公司条目留待人工核对。
- `company` 是六位证券代码字符串。保留前导零，与原记录中的 `secCode`、`codes[0].stock_code` 或 `security[0].stock` 核对。可选 `notice_number` 来自公司正文，支持四位年份、连字符和一至八位数字。没有这类编号时省略。可选 `signed_on` 是文末署名日期。
- 按原始 PDF 字节计算小写 `pdf_sha256`，放入指定目录的 `<散列>.pdf`。重放检查文件头和散列，不解析正文、认证来源或验证签名。清单与附件的对应关系、公告编号、署名日及授权仍需人工核实。没有附件时记录失败，不能用标题补配。
- `http` 填整数。失败行如 `{"http":403}` 会留下原因，程序不重试。成功行必须提供带时区的 `observed_at` 和 `available_at`。前者取该行所有材料实际见证的最晚时刻，后者取整行所需材料全部可用的时刻。后补的正文、时间或附件须另记新行，不能回填旧行。仅在见证 ≤ 可用 < 截点时参与归并。发现越界会在 `failures` 记输入序号和原因，不会把其内容计入历史结果。
- 巨潮的 `announcementTime` 按北京时间取公告日期，`storageTime` 按毫秒纪元时间解析为入库时刻。东方财富的 `notice_date` 只取日期，`display_time` 按北京时间解析至秒或冒号分隔的毫秒。忽略其他时间字段。缺失平台时钟或平台时间晚于见证时在 `warnings` 提示。文件修改时间、署名日、公告日、入库、展示及采集时间均不能证明首发，`published_at` 始终为空。
- `chains` 按 PDF 散列分组，每个散列保留各次见证。相同平台及记录号、或同一公司同一公告编号出现不同文件时，保留各版本并提示 `multiple_pdfs_for_identifier`。同一文件关联到冲突的公司、编号或日期时，查看 `issues`。文件数不能直接当作独立事件数。

运行 `python -B -m unittest discover -s tests -p 'test_issuer_release.py'` 复验边界与冲突情况。
