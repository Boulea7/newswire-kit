import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from newswire.promo_check import MAX_BYTES, check


SCOPE = {"shop": "demo-a", "sku": "blue-pair"}


def example(amount=20000, basis="goods", **changes):
    row = dict(SCOPE, pack_fen=10000, packs=2, pieces=2, limited=False, region="demo",
               shipping_fen=300, tax_fen=100, steps=[], complete=True, stackable=True,
               claim=dict(SCOPE, basis=basis, amount_fen=amount))
    return row | changes


def step(kind="coupon", **kwargs):
    return dict(SCOPE, id=kind, kind=kind, eligible=True, threshold_fen=0) | kwargs


class PromoCheckTest(unittest.TestCase):
    def test_basis(self):
        for amount, basis in [(20000, "goods"), (20400, "order"), (10000, "pack"), (5000, "piece")]:
            with self.subTest(basis=basis):
                result = check(example(amount, basis))
                self.assertEqual(result["status"], "reconciled")
                self.assertEqual(result["scope"], "arithmetic_only")
                self.assertEqual(result["delta_fen"], 0)
        mismatch = check(example(5000, "piece", pack_fen=9999))
        self.assertEqual(mismatch["delta_fen"], -2)
        self.assertEqual(mismatch["status"], "conflict")
        self.assertEqual(mismatch["multiplier"], 4)

    def test_conditions(self):
        for key in ("shop", "sku", "region", "shipping_fen", "tax_fen", "pieces", "packs",
                    "complete", "limited", "steps", "pack_fen", "claim"):
            with self.subTest(key=key):
                row = example(1)
                del row[key]
                result = check(row)
                self.assertEqual(result["status"], "unverifiable")
                self.assertTrue(result["reasons"])
        self.assertIsNone(check(example(20000, "order", shipping_fen=None))["delta_fen"])
        self.assertEqual(check(example(20000, "order", shipping_fen=0, tax_fen=0))["status"],
                         "reconciled")

    def test_scope(self):
        for target in ("claim", "step"):
            for key in ("shop", "sku"):
                row = example(19000, steps=[step(off_fen=500)])
                (row["claim"] if target == "claim" else row["steps"][0])[key] = "different"
                result = check(row)
                self.assertEqual(result["status"], "unverifiable")
                self.assertEqual(result["delta_fen"], 500)
                self.assertIn(key, result["reasons"][0])

    def test_member_and_stack(self):
        steps = [step("member_price", pack_fen=9800), step("plus", off_fen=120),
                 step("allowance", off_fen=80), step(off_fen=400), step("trade_in", off_fen=500)]
        row = example(18500, steps=steps)
        self.assertEqual(check(row)["status"], "reconciled")
        self.assertEqual(check(row)["trace"][0]["off_fen"], 400)
        self.assertEqual(check(row | {"stackable": False})["status"], "unverifiable")
        self.assertEqual(check(row | {"steps": steps[::-1]})["status"], "unverifiable")
        steps[-1]["eligible"] = None
        self.assertEqual(check(row)["status"], "unverifiable")

    def test_percentage(self):
        rate = step("percent", off_bp=1000, rounding="half_up", uncapped=True)
        row = example(9004, packs=1, steps=[step(off_fen=500), rate], pack_fen=10505)
        self.assertEqual(check(row)["status"], "reconciled")
        rate["rounding"] = "floor"
        self.assertEqual(check(row)["delta_fen"], 1)
        del rate["uncapped"]
        self.assertEqual(check(row)["status"], "unverifiable")
        rate["cap_fen"] = 800
        self.assertEqual(check(row)["goods_fen"], 9205)
        rate["threshold_fen"] = 10006
        self.assertEqual(check(row)["status"], "unverifiable")
        self.assertIsNone(check(row)["expected_fen"])

    def test_cross_shop(self):
        rule = step("cross_shop", basket_fen=30000, basket_off_fen=3000, threshold_fen=30000)
        row = example(18000, steps=[rule])
        self.assertEqual(check(row)["status"], "unverifiable")
        rule["allocated_fen"] = 2000
        self.assertEqual(check(row)["status"], "reconciled")
        rule["allocated_fen"] = 3001
        self.assertEqual(check(row)["status"], "unverifiable")
        rule.update(allocated_fen=2000, basket_fen=29999)
        self.assertEqual(check(row)["status"], "unverifiable")

    def test_presale(self):
        terms = dict(paid_fen=1000, credit_fen=1800, balance_fen=18200)
        for amount, basis in [(19200, "goods"), (19600, "order"), (18200, "balance"), (1000, "deposit")]:
            self.assertEqual(check(example(amount, basis, presale=terms))["status"], "reconciled")
        self.assertEqual(check(example(18200, presale=terms))["delta_fen"], 1000)
        terms.update(credit_fen=1000)
        result = check(example(presale=terms))
        self.assertEqual(result["balance_delta_fen"], 800)
        self.assertEqual(result["status"], "conflict")
        del terms["credit_fen"]
        self.assertEqual(check(example(presale=terms))["status"], "unverifiable")
        self.assertEqual(check(example(1000, "deposit"))["status"], "unverifiable")

    def test_window(self):
        row = example(limited=True, starts_at="2025-01-01T08:00:00+08:00", ends_at="2025-01-01T01:00:00Z")
        self.assertEqual(check(row)["status"], "unverifiable")
        row.update(observed_at="2025-01-01T00:00:00Z")
        self.assertEqual(check(row)["status"], "reconciled")
        row.update(observed_at=row["ends_at"])
        self.assertEqual(check(row)["status"], "unverifiable")
        with self.assertRaises(ValueError):
            check(row | {"observed_at": "2025-01-01T09:00:00"})

    def test_invalid(self):
        for invalid in (False, 0.1, -1, 10**12 + 1, "10*20", [], {}):
            with self.assertRaises(ValueError):
                check(example(pack_fen=invalid))
        for row in [example(formula="x"), example(packs=0), example(steps=[step()] * 17),
                    example(steps=[step()] * 2), example(steps=[step("unknown")]),
                    example(steps=[step("percent", off_bp=10001)]),
                    example(steps=[step("percent", cap_fen=0, uncapped=True)])]:
            with self.assertRaises(ValueError):
                check(row)
        self.assertEqual(check(example(steps=[step(off_fen=20001)]))["status"], "unverifiable")

    def test_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.json"
            for data in (json.dumps(example()), '{"packs":1,"packs":1}', " " * (MAX_BYTES + 1), "[]"):
                path.write_text(data, encoding="utf-8")
                run = subprocess.run([sys.executable, "-m", "newswire.promo_check", str(path)],
                                     text=True, capture_output=True)
                if data.startswith('{"shop"'):
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(json.loads(run.stdout)["status"], "reconciled")
                else:
                    self.assertEqual(run.returncode, 2)
                    self.assertNotIn("Traceback", run.stderr)
