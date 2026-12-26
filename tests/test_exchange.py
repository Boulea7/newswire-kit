import csv
import json
import tempfile
import unittest
from pathlib import Path

from newswire.exchange import convert
from newswire.witness import reconcile

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.columns = json.loads((EXAMPLES / "columns.json").read_text(encoding="utf-8"))
        self.catalog = list(map(json.loads, (EXAMPLES / "watchlist.ndjson").read_text(
            encoding="utf-8").splitlines()))
        with (EXAMPLES / "export.csv").open(encoding="utf-8", newline="") as source:
            rows = list(csv.reader(source))
        self.header, self.first, self.last = rows[0], rows[1], rows[3]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "input.csv"

    def run_rows(self, *rows):
        with self.path.open("w", encoding="utf-8-sig", newline="") as out:
            csv.writer(out).writerows([self.header, *rows])
        return convert(self.path, self.columns, self.catalog)

    def test_interleaved_example_and_reconciliation(self):
        data = convert(EXAMPLES / "export.csv", self.columns, self.catalog)
        self.assertEqual(data["counts"], dict(rows=5, witnesses=2, pending=2, leads=1, issues=1))
        self.assertEqual(data["issues"], [dict(line=5, reason="single_read")])
        ids = [w["evidence"] for w in data["witnesses"]]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(data["pending"], [
            dict(evidence=e, watch=f"demo-{i}", approved=False) for i, e in enumerate(ids, 1)])
        result = reconcile(data["witnesses"], data["pending"], self.catalog,
                           cutoff="2026-01-02T00:00:00Z")
        self.assertEqual(result["eligible"], [])
        self.assertEqual([r["reason"] for r in result["rejected"]], ["pending_review"] * 2)

    def test_bom_quoted_reordered_and_offset(self):
        self.catalog[0]["selection"] = self.first[6] = self.last[6] = "已选, 标准装 16GB"
        self.last[7] = "2026-01-01T02:00:00.800Z"
        self.last[9] = "99.5"
        self.header.reverse()
        result = self.run_rows(self.first[::-1], self.last[::-1])
        w, = result["witnesses"]
        self.assertEqual(w["via"], "file")
        self.assertEqual(w["observed_at"], self.last[7])
        self.assertEqual([s["at"] for s in w["samples"]], [self.first[7], self.last[7]])
        self.assertEqual([s["top_fen"] for s in w["samples"]], [9950, 9950])
        self.assertEqual([s["button_fen"] for s in w["samples"]], [9950, 9950])

    def test_invalid_values_do_not_leak_or_become_leads(self):
        cases = {1: ["tmall"], 2: ["app"], 3: ["CN-32"], 4: ["P12"], 5: ["S11", ""],
                 6: ["", "已选：标准装 16gb", "private@example.invalid"],
                 7: ["2026-01-01T10:00:01", "2026-01-01T02:00:00Z",
                     "2026-01-01T02:00:00.799Z", "2026-01-01T02:00:30.001Z",
                     "2026-01-01T01:59:59Z", "2026-01-01T02:00:01-00:00"],
                 8: ["", "有货"], 9: ["99.500", "1e2", "99-100", "起99", "-1", "0", "", "￥99"],
                 10: ["9950.0", "1,000", "+100", "=100", "100000001", "", "０１"]}
        for i, values in cases.items():
            for value in values:
                with self.subTest(column=i, value=value):
                    last = self.last.copy()
                    last[i] = value
                    data = self.run_rows(self.first, last)
                    self.assertEqual(data["counts"], dict(rows=2, witnesses=0, pending=0,
                                                         leads=0, issues=1))
                    self.assertNotIn("private", json.dumps(data))

    def test_bad_groups(self):
        self.assertEqual(self.run_rows(self.first, self.last, self.first)["witnesses"], [])
        duplicate = self.last.copy()
        duplicate[0] = "another"
        self.assertEqual(self.run_rows(self.first, self.last, duplicate)["witnesses"], [])

    def test_preserve_disagreement_for_audit(self):
        self.last[8:] = ["sold_out", "98", "9050"]
        data = self.run_rows(self.first, self.last)
        w, = data["witnesses"]
        self.assertEqual(w["samples"][1], dict(at=self.last[7], stock="sold_out",
                                             selection=self.last[6], top_fen=9800,
                                             button_fen=9050))
        self.assertEqual([i["reason"] for i in data["issues"]],
                         ["stock_not_confirmed", "price_conflict"])
        self.assertIs(data["pending"][0]["approved"], False)
        data["pending"][0]["approved"] = True
        result = reconcile(data["witnesses"], data["pending"], self.catalog,
                           cutoff="2026-01-02T00:00:00Z")
        self.assertEqual(result["rejected"][0]["reason"], "stock_not_confirmed")

    def test_mapping_and_header_guards(self):
        for label in ("账号", "Cookie", "用户地址", "邮箱", "手机号", "订单号", "access_token",
                      "平台", "=NOW()", {"transform": "code"}):
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.header[0] = self.columns["pair"] = label
                self.run_rows(self.first, self.last)
        self.header[0] = self.columns["pair"] = "采样组"
        for label in ("金额", "金额（分）", "金额（美元）", "金额（分）（元）", "金额 USD（元）"):
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.header[9] = self.columns["top_yuan"] = label
                self.run_rows(self.first, self.last)

    def test_selection_filter(self):
        for label in ("手机 iPhone 样例 128GB", "Mobile Keyboard 样例"):
            self.catalog[0]["selection"] = self.first[6] = self.last[6] = label
            self.assertEqual(self.run_rows(self.first, self.last)["counts"]["witnesses"], 1)
        for label in ("联系电话：示例", "cookie=example", "＝SUM(A1)"):
            self.catalog[0]["selection"] = self.first[6] = self.last[6] = label
            data = self.run_rows(self.first, self.last)
            self.assertEqual(data["witnesses"], [])
            self.assertNotIn(label, json.dumps(data, ensure_ascii=False))

    def test_invalid_file(self):
        with self.assertRaises(ValueError):
            self.run_rows(self.first[:-1])
        self.header.append("额外字段")
        with self.assertRaises(ValueError):
            self.run_rows(self.first + ["secret"])
        self.path.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            convert(self.path, self.columns, self.catalog)

    def test_reassigning_an_export_even_when_selection_matches(self):
        a = self.catalog[0]
        b = dict(a,watch="demo-clone",shop="B",item_id="P88",sku_id="S88")
        ws = self.run_rows(self.first,self.last)["witnesses"]
        row = dict(evidence=ws[0]["evidence"], watch=a["watch"], product=a.copy(),
                   approved=True, origin="captured", checked_at="2026-01-01T03:00:00Z",
                   permission="export_authorized", confirmed_selection=a["selection"],
                   confirmed_stock="in_stock", confirmed_total_fen=9950, list_fen=None,
                   member="none", subsidy="none", coupon="none", personal=False,
                   condition_source="detail", starts_at=None, ends_at=None, shipping_fen=0)

        def check(review):
            return reconcile(ws, [review], self.catalog + [b], cutoff="2026-01-01T04:00:00Z")

        self.assertEqual(check(row)["counts"]["eligible"],1)
        wrong = dict(row,watch=b["watch"],product=b)
        self.assertEqual(check(wrong)["rejected"][0]["reason"], "watch_mismatch")
        a["item_id"] = "P99"
        self.assertEqual(check(dict(row,product=a.copy()))["rejected"][0]["reason"],"watch_mismatch")
        del ws[0]["product"]
        ws[0]["v"] = 1
        self.assertEqual(check(row)["rejected"][0]["reason"],"invalid_capture")

