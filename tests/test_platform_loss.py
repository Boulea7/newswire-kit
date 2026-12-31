import io
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import TestCase

from newswire import files
from newswire.platform_loss import main, replay

SAMPLE = Path(__file__).resolve().parents[1]/"examples"/"platform-labels.ndjson"


class TestPanel(TestCase):
    def setUp(self):
        self.rows = files.lines(SAMPLE)

    def test_opposite_despite_final_price(self):
        v = replay(self.rows)
        x = v["history"][0]["groups"]["gpu"]["results"]["base"]
        self.assertEqual((x["level"], x["exact"], x["wrong"], x["reversed"]), (1, 0, 1, 1))
        self.assertFalse(v["independent_capture"])
        self.assertFalse(v["fresh_prices"])
        self.assertNotIn("chip-a", str(v))
        self.assertNotIn("low_fen", str(v))
        self.assertEqual(v["summary"]["combined"]["all"]["columns"], 14)

    def test_holdout_price_does_not_guide_priority(self):
        for trial in (self.rows, deepcopy(self.rows)):
            if trial is not self.rows:
                trial[-2]["columns_fen"].update(pdd=18000, douyin=6700)
                trial[-2]["low_fen"] = 6700
            v = replay(trial)
            self.assertEqual(v["history"][-1]["groups"]["gpu"]["prior_choice"], "douyin")
            self.assertEqual(v["history"][-1]["groups"]["ssd"]["prior_choice"], "pdd")
            self.assertEqual(v["rolling"]["gpu"]["ties"], 1)
            self.assertEqual(v["rolling"]["gpu"]["selected"]["columns"],
                             v["rolling"]["gpu"]["fixed"]["pdd"]["columns"])
        self.assertEqual(replay(self.rows)["rolling"]["gpu"]["selected"]["wrong"], 1)

    def test_order_invariant(self):
        expected = replay(self.rows)
        for n in range(100):
            Random(n).shuffle(self.rows)
            self.assertEqual(expected, replay(self.rows))

    def test_partial_labels_not_cheaper(self):
        self.rows[2]["columns_fen"]["pdd"] = None
        v = replay(self.rows)
        self.assertEqual(v["summary"]["gpu"]["base"]["unknown"], 2)
        self.assertEqual(v["next_priority"]["gpu"], "tie")
        self.assertEqual(v["summary"]["gpu"]["base"]["exact"], 0)

    def test_zero_is_sold_out_not_free(self):
        self.rows[0].update(columns_fen=dict(jd=0, taobao=0, pdd=13000, douyin=10000))
        v = replay(self.rows)
        self.assertEqual(v["summary"]["gpu"]["base"]["missing"], 1)
        self.assertEqual(v["summary"]["gpu"]["base"]["unknown"], 0)

    def test_no_silent_changes(self):
        for entry in [dict(day="2025-05-25"), dict(reference="demo-31"), dict(reference="unrelated"),
                      dict(bucket="changed"), dict(low_fen=0), dict(low_fen=9999), dict(category="ssd"),
                      dict(category=[]), dict(columns_fen={}), dict(day="20250530"), dict(private="data")]:
            rows = deepcopy(self.rows)
            rows[0].update(entry)
            with self.assertRaises(ValueError):
                replay(rows)
        for rows in (self.rows[:-1], self.rows + self.rows[:1], self.rows[:4]):
            with self.assertRaises(ValueError):
                replay(rows)

    def test_ambiguous_prices_rejected(self):
        for price in (12.5, -1, "123", False, 10**10):
            self.rows[0]["columns_fen"]["taobao"] = price
            with self.assertRaises(ValueError):
                replay(self.rows)

    def test_cli_pin_refusal_and_existing_output(self):
        with TemporaryDirectory() as d, redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as stdout:
            out = Path(d)/"report.json"
            pin = sha256(SAMPLE.read_bytes()).hexdigest()
            args = ["--labels", str(SAMPLE), "--out", str(out), "--pin"]
            with self.assertRaises(SystemExit):
                main(args+["0"*64])
            self.assertFalse(out.exists())
            self.assertEqual(main(args+[pin]), 0)
            self.assertFalse(files.decode(stdout.getvalue())["independent_capture"])
            self.assertEqual(files.read(out)["input_sha256"], pin)
            with self.assertRaises(SystemExit):
                main(args+[pin])
