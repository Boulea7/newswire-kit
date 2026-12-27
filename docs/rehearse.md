# 一条命令走完离线终审

使用 Python 3.11 以上版本，在仓库根目录或已安装 newswire-kit 的环境运行。将输出路径换成一个尚不存在的目录。

```sh
python3 -B -m newswire.rehearse --out ./trial-01
```

成功时终端只打印一行回执。打开 `trial-01/review.md`，先读两篇的限制，再按证据编号在 `originals.json` 找回长稿的第 3、4、8 段。样机尚未上市，台架测试也不能证明整机通过认证。数据、时间线、选题、人工核对和小模型回答均为模拟。程序不联网、不调用模型、不发布。

## 逐步复核

1. 查看 `synthetic.ndjson` 中的三条虚构记录。程序将它们导入 `news.sqlite3`，用 archive 视图重放截止时刻的[选题索引](desk-index.md)。对照 `index/index.json` 和 `mock-picks.json`，按编号取回两条记录。
2. 对照 `focus/evidence.ndjson` 和 `originals.json`。短稿全文一致，标记为 exact。长稿在账本里只有第一段，演练用 `mock-matches.json` 模拟独立核对，标记为 separate。真实长稿必须另行核对版本，详见[原稿绑定](reading-bridge.md)。
3. `jobs.json` 中的一批[选段任务](paragraph-jobs.md)包含两篇完整编号原文。`mock-answers.json` 仅返回批次、稿件编号与段号。程序核验后补入前两段，输出 `review.json` 和终审稿卡。演练另查两篇已知的末段限制，漏选会失败。真实回答即使段号合法，也需要人工检查漏选。

遇到已有目录或核验失败时退出码为 2。失败目录可能保留中间文件，重试请换新目录。不同运行的落库时刻可能不同，请勿跨目录混用批次。
