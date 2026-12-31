# 按帖号核对第三方引用

跟踪站给出不同的重置时间或适用范围时，先按 X 帖号找出它们引用的同一条消息。这里只读本地快照。原帖内容和作者身份需要另查[授权导出的公开时间线](xfeed.md)。

## 离线演示

在项目根目录用 Python 3.11+ 运行。示例复用测试里的虚构数据，在临时目录生成四份快照和清单，退出时自动清理。

```sh
python3 -B - <<'PY'
from pathlib import Path
from runpy import run_path
from subprocess import run
from sys import executable
from tempfile import TemporaryDirectory

demo = run_path("tests/test_post_chain.py")
with TemporaryDirectory() as folder:
    manifest, pin = demo["fixture"](Path(folder))
    cmd = [executable, "-B", "-m", "newswire.post_chain", str(manifest),
           "--pin", pin, "--cutoff", "2026-01-01T04:30:00Z"]
    run([*cmd, "--index"], check=True)
    run([*cmd, "--show", "100001"], check=True)
PY
```

索引按帖号、站点数、引用条数、提示列出结果。示例帖在 `by_cutoff` 有 3 站 3 条，恰好在截稿时入库的 Atom 引用单列在 `late`。两边分别判断冲突。详情中用 `source_url`、`snapshot` 和 `locator` 找回原段，按 `post_url` 核对引用。省略两个选项可看完整报告。

## 换用已保存的快照

清单是 JSON 数组，含 1 到 32 条回执。每条只填同目录文件名 `file`、原始字节的 `sha256`、来源 `url`、观察时间 `observed` 和入库时间 `recorded`。时间须带时区，观察不得晚于入库。只计入 `recorded < cutoff` 的引用。用事先保存的清单 SHA-256 作 `--pin`。摘要可检出文件变化，无法证明来源真实。

支持 codex-reset.app 事件页、digintoai.com 英文重置列表和 whenreset.app 的 latest.json 与 Codex Atom 订阅。同站两种格式只计一个站点。页面结构或措辞变化可能漏项，检查 `issues` 和原段。

- `source_claims` 记录第三方标注的原帖发布时间。示例中跟踪页的发布时间更早，触发 `tracker_predates_source_claim`。收报时间为 00:43 UTC，预计完成时间为 00:45 UTC，实际完成时间仍未知。无年份的预计时间仅在收报前后 24 小时内推定，识别出时区冲突时留空。
- 若一站标注“全部用户、重置”，另一站仅称“已排期、时间和适用套餐未说明”，会同时出现 `scope_disagreement` 和 `status_disagreement`。多站引用同一帖不能证明已经执行。工具始终保留 `verified_original=false`，`completion` 和 `personal_quota` 均为空。
