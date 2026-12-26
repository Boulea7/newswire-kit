import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from newswire.changes import compare

ARGS = dict(url="https://example.org/log", before="2026-04-01T08:00:00+08:00",
            after="2026-04-01T03:00:00Z")


def page(body, title="示例日志"):
    return ("<!doctype html><html><head><title>示例</title></head><body>"
            "<nav><a>侧栏</a></nav><main><article><header><h1>" + title +
            "</h1></header>" + body + "</article></main></body></html>")


BASE = '<h2 id="a">2026.3.12<a class="hash-link">#</a></h2><p>甲</p>'


class ChangesTest(unittest.TestCase):
    def test_day_and_multiple_changes(self):
        old = page(BASE + "<h2>2026年3月11日</h2><p>乙</p>")
        new = page('<h2 id="a">2026-04-01</h2><ul><li>计划 5 月下线</li></ul>' +
                   BASE.replace("甲", "丙"))
        result = compare(old, new, **ARGS)
        self.assertIsNone(result["published"])
        self.assertEqual(result["before"], "2026-04-01T00:00:00+00:00")
        self.assertEqual([i["kind"] for i in result["changes"]], ["added", "edited", "removed"])
        self.assertEqual([i["heading_date"] for i in result["changes"]],
                         ["2026-04-01", "2026-03-12", "2026-03-11"])
        self.assertEqual(result["changes"][1]["old"], ["甲"])

    def test_duplicate_titles_reordered_and_noise(self):
        extra = BASE.replace("甲", "乙")
        old = page(BASE + extra + "<p>最后更新于 3 月 6 日</p>")
        new = page(extra + BASE.replace('id="a"', 'id="b"') +
                   "<aside><p>推荐</p></aside><script>bad()</script><p hidden>广告</p>")
        self.assertEqual(compare(old, new, **ARGS)["status"], "unchanged")
        new = new.replace("乙", "丁")
        self.assertEqual(compare(old, new, **ARGS)["changes"][0]["new"], ["丁"])

    def test_price_and_terms(self):
        old = page("<h2>按量</h2><p>仅限南区，按整次输入分档</p><table>"
                   "<tr><th>模式</th><th>元 / 百万 Token</th></tr>"
                   "<tr><td>缓存命中</td><td>1.5</td></tr></table><p>不含工具费</p>")
        change, = compare(old, old.replace("1.5", "0.5"), **ARGS)["changes"]
        self.assertEqual(change["new"], ["缓存命中 | 0.5"])
        self.assertEqual(change["context"], ["仅限南区，按整次输入分档", "模式 | 元 / 百万 Token", "不含工具费"])
        self.assertIsNone(change["heading_date"])

    def test_date_badge_and_labeled_date(self):
        for heading in ("<div>2026.01.02</div><div><h3>测试</h3></div>",
                        "<h2>时间: 2026-01-02</h2><h3>测试</h3>"):
            old = page(heading + "<p>确认 2026-01-12 生效</p>")
            change, = compare(old, old.replace("确认", "预计"), **ARGS)["changes"]
            self.assertEqual(change["heading_date"], "2026-01-02")

    def test_merged_table_context(self):
        old = page('<table><tr><td>模式</td><td>元</td></tr>'
                   '<tr><td rowspan="2">缓存命中</td><td>闲时 1</td></tr>'
                   '<tr><td>忙时 2</td></tr></table>')
        change, = compare(old, old.replace("忙时 2", "忙时 3"), **ARGS)["changes"]
        self.assertIn("[rowspan=2] 缓存命中 | 闲时 1", change["context"])

    def test_bad_captures(self):
        old = page(BASE)
        for new in ("", old[:-8], page("").replace("<main>", "<p>推广</p><main>"), page("<script>render()</script>"), page("<p>Loading...</p>"),
                    page(BASE + "<p>Bad gateway</p>"), page(BASE, "异常"), page("<h2>新</h2><p>新</p>"),
                    page(BASE + "<p>" + "多" * 11000 + "</p>")):
            result = compare(old, new, **ARGS)
            self.assertEqual(result["status"], "unknown")
            self.assertFalse(result["changes"])

    def test_metadata(self):
        old = page(BASE)
        for bad in (dict(before=ARGS["after"]), dict(url="file:///tmp/test"), dict(after="2026-04-02")):
            with self.assertRaises(ValueError):
                compare(old, old, **(ARGS | bad))
        self.assertEqual(compare(old, old, title="其他", **ARGS)["status"], "unknown")

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "capture.html"
            path.write_text(page(BASE), encoding="utf-8")
            args = [sys.executable, "-B", "-m", "newswire.changes", path, path]
            for k, v in ARGS.items():
                args.extend(["--" + k, v])
            result = subprocess.run(args, capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout)["status"], "unchanged")
            path.write_bytes(b"\xff")
            result = subprocess.run(args, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["status"], "unknown")
