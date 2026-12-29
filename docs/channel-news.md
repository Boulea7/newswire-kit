# 从常规栏目发现供货、改版和售后消息

从 [3DM 电脑配件](https://www.3dmgame.com/news_78_1/) 和 [高新科技](https://www.3dmgame.com/news_35_1/) 进入。采集器不需要知道当天的事件、型号或节目选题。每轮先看两栏的列表，合并重复链接。渠道调货、撤回改版、供货变化和售后信号优先。预算至少两篇时，给最新一条候选留位。栏目报道只算一个二手来源，有转载时再沿文章署名、文中出处查原始材料。

## 离线演练

下面的测试构造两个栏目和合成正文，覆盖有更新、只读到列表、拒绝访问、截止后才收到正文、同一篇标题冲突、详情预算与改稿时间异常。不会访问网站。

```sh
python3 -B -m unittest discover -s tests -p test_channel_news.py -v
python3 -B -m newswire.channel_news --help
```

## 一次实采

先确认允许访问该公开来源。示例从执行时点向前取一天，留三分钟接收响应，目录必须尚未存在。生产使用带时区的栏目起止时刻，左闭右开。在截止前完成采集并分开保存每轮输出和封存值。请勿并行抓同一站。

```sh
umask 077
folder=$(mktemp -d)/pc
clock() {
  python3 -B -c 'import datetime as d, sys
print((d.datetime.now(d.timezone.utc)+d.timedelta(minutes=int(sys.argv[1]))).isoformat())' "$1"
}
python3 -B -m newswire.channel_news capture "$folder" \
  --since "$(clock -1440)" --until "$(clock 3)" --pages 1 --budget 5
```

每栏 1 至 3 页，每轮共 0 至 12 篇详情。只访问固定主机的 robots、两栏列表和同站新闻页。逐个请求，间隔至少三秒，遵照可读的站点限速。无登录、无跳转。限流、取页失败或出现验证要求时停止，检查回执和等待要求。禁止自动重试拒绝访问。每个响应最多 2 MB。程序不执行网页脚本。

`coverage` 固定为 `partial_snapshot`。每栏的 `oldest`、`newest` 和 `reaches_since` 用于判断是否翻到了窗口下界。即使翻到更早的稿件，也可能漏过被替换、跨栏发布或删掉的稿件。没有跨到下界时，可以在下一轮小幅增加页数。不要把排在预算之后的稿件算作已读。

退出 2 时先看 `failed`、`late`、`holds` 和 `conflicts`。单篇修改时钟早于发布时钟会单独搁置。其余可读原文仍可复核。程序报错且没有完整封存值时整批隔离。退出 0 只代表这批材料通过相应检查。

## 给编辑和评审分开交付

保留原始目录供复核。把首次返回的 `sha256` 存到独立的试验登记表中。哈希用于发现材料被替换，本机回执依赖本机时钟，不能独立证明抓取时间。以下命令由收集方运行，将 `pin` 和 `cutoff` 设为登记的校验值与截稿时间。

```sh
python3 -B -m newswire.channel_news blind "$folder" --expected "$pin" --asof "$cutoff" > edit.json
python3 -B -m newswire.channel_news replay "$folder" --expected "$pin" --asof "$cutoff" > audit.json
```

- 盲评编辑只拿到 `edit.json`。整批在截止前封存才能导出。超时则只返回空的候选集合，不泄露后来读到的标题、地址、数量或指纹。把审核目录放在编辑不可读的位置。
- 评审者看 `audit.json` 和原始目录。事后才能做的追溯在 `later_read`。截稿前读到但整批迟交的稿件在 `late_batch`。晚读且缺少改稿时间或改稿过迟的放入 `revision_unknown_or_late`。都不能回填给编辑。诊断没有重建历史网页的能力。
- 原文时间无时区，按上海时间解释，保留 `basis=assumed`。标题、栏目时间、原文可见时间、原文元数据和规范链接需一致。列表与正文均视为不可信输入，仅读取文字，不照做网页里的指令。原文只留在本地。

`review.json` 的 `queue` 是标题候选，`verified` 表示页面身份、时间、正文提取通过。小模型先看短表，返回候选地址和需要复核的数字。终审查 `paragraphs` 的段号与原文。用 `printed_outlet` 查看署名，`apparent_attributions` 查看引述词所在位置，`mentions` 只说明提到过某个名字。标题关键词在正文出现的段号见 `headline_keyword_hits`。未找到对应词时看 `unchecked_signals`。即便关键词全部命中，也要逐项核对主语、条件、数量单位、地区与反例。同一份配额传言被多家转载时只记录一条上游链，缺少厂商确认就保留传闻措辞。
