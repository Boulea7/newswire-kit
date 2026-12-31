import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from newswire.paragraph_index import index, main, reopen


def article(*body):
    return {"title": "样例厂向两家客户交付测试板", "paragraphs": list(body)}


class ParagraphIndexTest(unittest.TestCase):
    def test_short_and_exact(self):
        for count in (1, 2, 3):
            body = [" 正文。 ", "第二段。", "第三段。"][:count]
            doc, = index(article(*body))["documents"]
            self.assertEqual([p["text"] for p in doc["paragraphs"]], body)
            self.assertEqual(doc["missing_context"], [])

    def test_prices_cells_and_exception_beyond_target(self):
        body = ["本店公布价格。", "按件结算。", "会员价", "１５.００", "25.00",
                "仅限新客，不能叠加。", "海外用户不在此列。", "有关背景说明。"]
        doc, = index(article(*body))["documents"]
        self.assertEqual(doc["missing_context"], [8])
        self.assertEqual(doc["paragraphs"][3]["text"], "１５.００")

    def test_correction_and_counterexample(self):
        doc, = index(article("样例厂宣布发货。", "该项目去年立项。", "这一消息引发讨论。",
                             "旧版称出货三成。", "更正为首批出样三成。", "实测反例恰好相反。"))["documents"]
        self.assertEqual(doc["missing_context"], [3])

    def test_units_conditions_and_method(self):
        doc, = index(article("甲厂交付。", "公司介绍。", "当地举行庆典。", "合计 32 GB。",
                             "通过分片降低负载。", "若失败则取消。"))["documents"]
        self.assertEqual(doc["missing_context"], [3])

    def test_omissions_expand_and_bind(self):
        source = article("甲采取行动。", "首批交付。", "实测提升 20%。", "交付 8 台。", "现场有观众。")
        packet = index(source)
        doc, = packet["documents"]
        self.assertIn("unit", doc["omitted_cues"]["4"])
        args = (packet["source_sha256"], doc["id"])
        opened, = reopen(source, *args, [5, 4])["documents"]
        self.assertEqual([p["n"] for p in opened["paragraphs"]], [4, 5])
        self.assertEqual(opened["missing_context"], [1, 2, 3])
        for invalid in ([], [True], [0], [6], [1, 1]):
            with self.assertRaises(ValueError):
                reopen(source, *args, invalid)
        with self.assertRaises(ValueError):
            reopen(source, args[0], "bad", [4])
        with self.assertRaises(ValueError):
            reopen(dict(source, late=True), *args, [4])

    def test_validate_even_unselected(self):
        good = article("测试正文。")
        for bad in (dict(good, http_status=403), good, dict(good, body_sha256="bad"),
                    article("甲", "乙", "丙", "丁", "https://example.org")):
            with self.assertRaises(ValueError):
                index([good, bad])

    def test_cli(self):
        with TemporaryDirectory(dir=".") as folder:
            path = Path(folder) / "input.json"
            path.write_text(json.dumps(article("测试正文。")), encoding="utf-8")
            with redirect_stdout(StringIO()) as out:
                main([str(path)])
            result = json.loads(out.getvalue())
            with redirect_stdout(StringIO()) as out:
                main([str(path), "--expect", result["source_sha256"], "--id",
                      result["documents"][0]["id"], "--pick", "1"])
            self.assertEqual(json.loads(out.getvalue())["documents"][0]["paragraphs"][0]["text"], "测试正文。")


if __name__ == "__main__":
    unittest.main()
