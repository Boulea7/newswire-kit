"""Offline controls for independently dated CPU, RAM and drive tables."""
from datetime import datetime, timezone
from email.utils import format_datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire.pathway import LIST, parse_list, review, confirm_detail
from newswire.pathway_changes import compare, run

CPU = "插槽 · 4核8线程 · 3GHz · 睿频4GHz · 4MB · 60W · 散片 · 无核显"
SAMPLES = [
    ("amd-cpu", "AMD CPU 报价", 1, "AMD - AMD散片", "cpu", 3, CPU, ""),
    ("intel-cpu", "Intel CPU 报价", 2, "INTEL - INTEL原盒", "cpu", 4, CPU.replace("散片", "盒装"), ""),
    ("memory", "内存报价", 3, "示例内存", "memory", 4, "DDR5 · 16G · 5000 · 银", "DDR5"),
    ("disk", "硬盘报价", 4, "示例硬盘", "disk", 4, "SSD · 1T · PCIE · NVME", "M.2"),
]


def block(section, name, day, group, kind, code, spec, badge):
    extra = f'<span class="q-tag">{badge}</span>' if badge else ""
    attrs = f'data-copy="样品 {spec} 单价:¥850" data-copy-nospec="样品 单价:¥850"'
    return f"""<div class="q-section" id="q-section-{section}">
<div class="q-section-header"><span>{name}</span><span class="q-time">更新 2025-11-0{day} 10:20</span></div>
<div class="q-group-title">{group}</div>
<table class="q-table"><thead><tr><th>型号</th><th>单价</th><th>库存</th><th>详情</th></tr></thead>
<tbody><tr data-spec="{spec}">
<td class="td-model" {attrs}>样品{extra}<div class="td-spec" title="{spec}">{spec}</div></td>
<td class="td-price" {attrs}>¥850<span class="pt-tag" data-cat="{kind}" data-id="{code}"
 data-state="down" data-diff="-8" title="较上期 -8 元，点击查看价格历史"></span></td>
<td class="td-stock"><span class="q-stock low">少量</span></td>
<td class="td-detail"><a class="btn-copy" {attrs}>复制</a>
<a class="btn-detail" href="/index/pathway/{kind}Detail?id={code}">详情</a></td>
<td class="td-toggle">展开</td></tr></tbody></table>
<table class="q-table q-pad"><tbody><tr><td>&nbsp;</td></tr></tbody></table></div>"""


def detail(properties):
    desc = "".join(f'<div class="param-item"><span class="pl">{k}</span><span class="pv">{v}</span></div>'
                   for k, v in [*properties.items(), ("库存状态", "少量")])
    return ('<html><div class="product-title">样品</div><div class="price-label">单价</div>'
            '<div class="price-value">¥850</div>'+desc+"</html>").encode()


DATA = "<html>"+"".join(block(*s) for s in SAMPLES)+"</html>"
RAM = detail({"内存代数":"DDR5", "容量":"16G", "频率":"5000", "颜色":"银"})
CHIP = detail({"插槽":"插槽", "核心数":"4", "线程数":"8", "主频":"3GHz", "睿频":"4GHz",
               "缓存":"4MB", "功耗":"60W", "核显":"无", "包装":"盒装"})
DRIVE = detail({"类型":"SSD", "容量":"1T", "接口":"PCIE", "协议":"NVME"})


def fixture(path, url, body, hour):
    path.mkdir()
    now = datetime(2025, 11, 5, hour, tzinfo=timezone.utc)
    t = now.isoformat()
    key = sha256(body).hexdigest()
    row = dict(url=url, sha256=key, mime="text/html", status="ok", http=200,
               start=t, end=t, server_date=format_datetime(now, usegmt=True))
    raw = json.dumps([row]).encode()
    (path/"requests.json").write_bytes(raw)
    (path/"0.html").write_bytes(body)
    files = {"requests.json":sha256(raw).hexdigest(), "0.html":key}
    (path/"integrity.json").write_text(json.dumps(dict(files=files, available=t)))
    return path


class TestPathway(unittest.TestCase):
    def test_separate_clocks_namespaces_and_no_day_change(self):
        table = parse_list(DATA.encode())
        self.assertEqual([r["id"] for r in table["rows"]], ["cpu/3", "cpu/4", "memory/4", "disk/4"])
        self.assertEqual(len(set(r["update_label"] for r in table["rows"])), 4)
        self.assertEqual([r["package"] for r in table["rows"]], ["散片", "原盒", None, None])
        for r in table["rows"]:
            self.assertEqual(r["marker_cny"], -8)
            for key in ("checkout_cny", "day_change_cny", "comparison_date", "tax_included", "available_to_order"):
                self.assertIsNone(r[key])

    def test_mutations_fail_closed(self):
        for before, after in [("2025-11-01", "2025-02-30"), ("<th>单价", "<th>含税单价"),
                              ('>¥850<', '>¥8500<'), ('>少量<', '>待确认<'), ("&nbsp;", "¥800"),
                              ('state="down"', 'state="up"'), ('diff="-8"', 'diff="-4"'),
                              ('data-id="3"', 'data-id="99"'), ('cpuDetail?id=3', 'diskDetail?id=3'),
                              ('>DDR5</span>', '>DDR4</span>'), ('AMD散片', 'AMD原盒'),
                              ('data-cat="cpu"', 'data-cat="memory"'), ('</html>', ''),
                              ('2025-11-04', '2025-11-00'), (block(*SAMPLES[1]), ""),
                              (block(*SAMPLES[2]), block(*SAMPLES[2])*2)]:
            with self.subTest(change=before[:30]), self.assertRaises(ValueError):
                parse_list(DATA.replace(before, after, 1).encode())

    def test_flat_and_no_history_differ(self):
        start = 'data-state="down" data-diff="-8" title="较上期 -8 元，点击查看价格历史"'
        for state, expected in [('data-state="none" title="暂无改价记录"', None),
                                ('data-state="flat" data-diff="0" title="近期价格无变动"', 0)]:
            row = parse_list(DATA.replace(start, state).encode())["rows"][0]
            self.assertEqual(row["marker_cny"], expected)
            self.assertIsNone(row["day_change_cny"])

    def test_detail_fields(self):
        cpu, ram, drive = parse_list(DATA.encode())["rows"][1:]
        for entry, page, field in [(cpu, CHIP, "盒装"), (ram, RAM, "5000"), (drive, DRIVE, "NVME")]:
            confirm_detail(entry, page)
            for key in ("样品", "850", "单价", "少量", field):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    confirm_detail(entry, page.replace(key.encode(), b'wrong'))

    def test_receipts(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            table = fixture(p/"list", LIST, DATA.encode(), 1)
            link = LIST+"/memoryDetail?id=4"
            page = fixture(p/"detail", link, RAM, 2)
            stop = "2025-11-05T03:00:00Z"
            report = review(table, stop, [page])
            self.assertEqual(report["matched_details"], 1)
            self.assertTrue(report["rows"][2]["detail_checked"])
            self.assertFalse(report["rows"][1]["detail_checked"])
            with self.assertRaises(ValueError):
                review(table, "2025-11-05T01:30:00Z", [page])
            with self.assertRaises(ValueError):
                review(table, stop, [page, page])
            (page/"0.html").write_bytes(RAM+b" ")
            with self.assertRaises(ValueError):
                review(table, stop, [page])


class TestPathwayChanges(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stop = "2025-11-05T19:00:00+00:00"
        self.old = fixture(self.root/"o", LIST, DATA.encode(), 4)
        self.updated = DATA.replace("¥850", "¥840").replace("10:20", "10:26").replace("少量", "订货")
        self.new = fixture(self.root/"n", LIST, self.updated.encode(), 10)

    def test_period_marker_is_not_delta(self):
        report = run(self.old, self.new, self.stop)
        self.assertEqual(len(report["pairs"]), 4)
        self.assertFalse(report["day_change_established"])
        for p in report["pairs"]:
            self.assertTrue(p["stock_changed"] and p["either_order_only"])
            self.assertFalse(p["both_details"])
            self.assertEqual(p["delta_cny"], -10)
        self.assertEqual(report["sections"]["disk"]["lower"], 1)

    def test_both_details_and_stop(self):
        ref = LIST+"/memoryDetail?id=4"
        a = fixture(self.root/"a", ref, RAM, 5)
        b = fixture(self.root/"b", ref, RAM.replace(b"850", b"840").replace(
            "少量".encode(), "订货".encode()), 12)
        report = run(self.old, self.new, self.stop, [a], [b])
        self.assertEqual([r["id"] for r in report["pairs"] if r["both_details"]], ["memory/4"])
        with self.assertRaises(ValueError):
            run(self.old, self.new, "2025-11-05T12:00:00Z", [a], [b])
        with self.assertRaises(ValueError):
            run(self.old, self.new, self.stop, [a], [a])

    def test_no_fuzzy_match(self):
        for change, why in [
            (self.updated.replace("10:26", "10:20"), "conflicting_same_edition"),
            (self.updated.replace("10:26", "10:19"), "backdated_label"),
            (self.updated.replace("样品", "样品二"), "changed_spec"),
        ]:
            alt = fixture(self.root/why, LIST, change.encode(), 11)
            r = run(self.old, alt, self.stop)
            self.assertEqual(r["pairs"], [])
            self.assertEqual({q["reason"] for q in r["excluded"]}, {why})

    def test_duplicate_and_renumber(self):
        a, b = [review(p, self.stop) for p in (self.old, self.new)]
        b["rows"].append(dict(b["rows"][0], id="cpu/9", url=LIST+"/cpuDetail?id=9"))
        c = compare(a, b)
        self.assertEqual(len(c["pairs"]), 3)
        self.assertEqual({q["reason"] for q in c["excluded"]}, {"duplicate_spec", "new_id"})
        b["rows"].pop(0)
        self.assertEqual({q["reason"] for q in compare(a,b)["excluded"]}, {"left_list","new_id"})

    def test_no_order_reversal(self):
        with self.assertRaises(ValueError):
            run(self.new, self.old, self.stop)
        with self.assertRaises(ValueError):
            run(self.new, self.new, self.stop)
        self.assertEqual(sum(v["stock_changed"] for v in run(
            self.old, self.new, self.stop)["sections"].values()), 4)


if __name__ == "__main__":
    unittest.main()
