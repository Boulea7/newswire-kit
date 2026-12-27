"""Synthetic private data only. No referenced files exist."""
import csv
from datetime import datetime
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from newswire import sku_snapshot as sku

NOW = datetime(2026, 12, 22, 9, tzinfo=sku.LOCAL)
COLUMNS = [*sku.FIELDS, "不导出"]
BASE = {"记录编号":"private-id", "商品分组":"private-group", "品类":"处理器", "品牌":"虚构",
        "型号":"A1", "CPU包装":"盒装", "库存状态":"可选", "提交前确认金额_元":"19.90",
        "商品列表价_元":"23", "规格展示价_元":"19.9", "底栏读数_元":"19.90",
        "优惠条件":"满 20 元，减 3.10 元", "限购":"1", "店铺":"private-store",
        "规格原文":"A1 白色", "采集时间_北京时间":"2026-12-21 05:51:49",
        "来源":"private-source", "规格证据":"private-evidence/a.png", "不导出":"private-data"}


def csv_bytes(*updates):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS)
    writer.writeheader()
    for fields in updates:
        writer.writerow({**BASE, **fields})
    return buffer.getvalue().encode("utf-8-sig")


class Snapshot(unittest.TestCase):
    def test_exact_money_hashes_and_clocks(self):
        raw = csv_bytes({})
        data, summary = sku.prepare(raw, NOW)
        self.assertNotIn(b"private-", data)
        self.assertEqual(summary["input_sha256"], sha256(raw).hexdigest())
        self.assertEqual(summary["observations_sha256"], sha256(data).hexdigest())
        self.assertEqual(summary["imported_at"], NOW.isoformat())
        row, = json.loads(data)["observations"]
        self.assertEqual(row["collected_at"], "2026-12-21T05:51:49+08:00")
        self.assertEqual(row["historical_candidate_fen"], 1990)
        self.assertEqual(row["terms"], BASE["优惠条件"])
        self.assertFalse(any(summary[k] for k in ("live_eligible", "public_eligible", "proves_payment")))
        self.assertEqual(sku.fen("0.01"), 1)
        for text in ("0", "0.00", "-2", "1e3", "NaN", "∞", "9.999", "1,001", "２", "19元"):
            self.assertIsNone(sku.fen(text))

    def test_separators(self):
        for text in ("白色 / 1TB / 盒装", "16GB　／　黑色", "套装  /   1件"):
            data, summary = sku.prepare(csv_bytes({"规格原文":text}), NOW)
            self.assertEqual(summary["counts"], {"historical_candidate":1})
            self.assertEqual(json.loads(data)["observations"][0]["selection"], text)
        for text in ("/ 1TB", "白色 /", "白色 /tmp/x", "／tmp／x", "1TB / /private-note",
                     "1TB /private-note", "1TB / 盒装 /tmp/x"):
            data, summary = sku.prepare(csv_bytes({"规格原文":text}), NOW)
            self.assertEqual(summary["reasons"], {"redacted_selection":1})
            self.assertIsNone(json.loads(data)["observations"][0]["selection"])

    def test_ambiguous_combinations(self):
        data, summary = sku.prepare(csv_bytes(
            {}, {"记录编号":"r2", "规格证据":"b.jpg", "规格原文":"a1白色"},
            {"记录编号":"r3", "商品分组":"g2", "规格证据":"private-evidence/./A.png", "规格原文":"A2"},
            {"记录编号":"r4", "商品分组":"g3", "规格证据":"c.jpg", "规格原文":""}), NOW)
        self.assertEqual(summary["counts"], {"needs_review":4})
        self.assertEqual(summary["reasons"],
                         {"duplicate_selection":2, "shared_group":2, "shared_reference":2, "empty_selection":1})
        self.assertTrue(all(r["historical_candidate_fen"] is None for r in json.loads(data)["observations"]))

    def test_risk_flags(self):
        changes = [("库存状态", s) for s in ("未确认", "已抢光", "暂不可选", "可购", "")]
        changes += [("采集时间_北京时间", s) for s in
                    ("2026-02-29 05:51:49", "2026-12-21 05:51", "2026-12-21 5:51:49",
                     "2026-12-21 24:00:00", "2026-12-23 11:11:11", "")]
        changes += [(k,s) for k in ("提交前确认金额_元", "规格展示价_元", "底栏读数_元")
                    for s in ("", "19.91", "19.900")]
        changes += [("规格证据", p) for p in ("../private-note", "/private-note", "C:\\private-note", "")]
        changes += [("优惠条件", "收货人 private-note"), ("规格原文", "https://private-note"),
                    ("型号", "private-note 13800138000"), ("售罄选项标价_元", "19.9")]
        for key,value in changes:
            with self.subTest(key=key, value=value):
                data, summary = sku.prepare(csv_bytes({key:value}), NOW)
                self.assertEqual(summary["counts"], {"needs_review":1})
                self.assertNotIn(b"private-note", data)
                self.assertIsNone(json.loads(data)["observations"][0]["historical_candidate_fen"])

    def test_structure(self):
        raw = csv_bytes({})
        for bad in (raw[3:], raw + b"1,2\n", raw + b'"unfinished', raw + b"\xff", csv_bytes(),
                    raw.replace("店铺".encode(), "型号".encode()), csv_bytes({}, {}), csv_bytes({"记录编号":""})):
            with self.assertRaises((csv.Error, ValueError)):
                sku.prepare(bad, NOW)

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "private-file.csv"
            source.write_bytes(csv_bytes({}))
            out = Path(folder) / "batch"
            cmd = [sys.executable, "-B", "-m", "newswire.sku_snapshot", "import", str(source), "--out", str(out)]
            run = subprocess.run(cmd, capture_output=True, check=True)
            self.assertEqual(json.loads(run.stdout), json.loads((out/"summary.json").read_bytes()))
            self.assertNotIn(b"private-", run.stdout)
            self.assertEqual((out/"observations.json").stat().st_mode & 0o077, 0)
            self.assertEqual(out.stat().st_mode & 0o077, 0)
            error = subprocess.run(cmd, capture_output=True)
            self.assertNotEqual(error.returncode, 0)
            self.assertNotIn(folder.encode(), error.stderr)
            link = Path(folder) / "link.csv"
            link.symlink_to(source)
            with self.assertRaises(ValueError):
                sku.ingest(link, Path(folder) / "new")
