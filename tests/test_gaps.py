"""Screening catches missed actions but reported terms still require source checks."""
import unittest
from types import SimpleNamespace
from newswire import gaps,ledger


def route(title, body="", desk="hardware", origin="report"):
    return gaps.reason(dict(title=title,desk=desk,origin=origin),[(0,body)])


class Fallback(unittest.TestCase):
    def test_device_launch_and_supply(self):
        for title in ("实验牌旗舰显卡在售，3199 元","Thunderboard 1020 graphics card launches at $125 with GeForce",
                      "M.2 SSD Z915 正式开售","量产 GPU 供货延期","メーカーのグラフィックスカード X850 が発売"):
            self.assertIn(route(title),{"availability","supply"},title)
        self.assertEqual(route("DDR5 memory returns to shelves at $199"),"availability")
        self.assertEqual(route("主板供电插槽发生熔化，厂商确认召回"),"failure")
        self.assertEqual(route("(PR) Vendor announces new SSD S600"),"press")
        self.assertIsNone(route("实验牌旗舰显卡在售，3199 元",origin="aggregator"))

    def test_catch_false_positives(self):
        for title in ("Nvidia API returns 401 invalid request","NVIDIA API returns 403 on every message",
                      "笔记本电脑开售：RTX 5080，10999 元","小型显卡支架上架，88 元",
                      "回忆国内处理器在 2021 年首发的情况","芯片在 2022 年上市的秘密",
                      "NVIDIA RTX 5070 launch discount coupon for $120"):
            self.assertIsNone(route(title),title)

    def test_terms_and_disruption(self):
        self.assertEqual(route("API 配额调整为按天计算",desk="ai"),"terms")
        self.assertEqual(route("新推理服务宕机后已恢复",desk="ai"),"disruption")
        self.assertEqual(route("Beta model rolls out",desk="ai",origin="primary"),"release")
        self.assertEqual(route("Chat 服务额度每周重置",desk="ai"),"terms")
        self.assertEqual(route("Model silently deletes test files",desk="ai",origin="community"),"incident_lead")
        self.assertEqual(route("Qwen 发布 2.1 候选版",desk="ai"),"release")
        self.assertEqual(route("New chip designed for edge deployment"),"manufacturing")
        self.assertIsNone(route("SSDless 分布式存储 1.23 发布"))
        self.assertIsNone(route("Reranker Recall@10 and retrieval regression tests",desk="ai"))
        self.assertEqual(route("Retrieval service outage",desk="ai"),"disruption")

    def test_same_story_subseconds_only(self):
        rows = {str(i):dict(origin="report",title="家用处理器上市，900 元",family="vendor",
                            url="https://test.invalid/report1",published="2026-02-03T01:00:00Z",
                            desk="hardware")for i in range(6)}
        rows["1"]["published"]="2026-02-03T01:00:00.979Z"
        rows["2"]["published"]="2026-02-03T01:00:01Z"
        rows["3"]["title"]="家用处理器上市，960 元"
        rows["4"]["url"]=rows["5"]["url"]="https://test.invalid/report2"
        mock=SimpleNamespace(visible=rows,base={"0"},rows=rows,audit={k:dict(lane="today")for k in rows},
                             _title=lambda k:[k,"today","report",rows[k]["title"]],
                             _passages=lambda k:[(0,"longer quote")]if k=="5"else [],batch="frozen")
        trial=gaps.build(mock)
        self.assertEqual(trial["counts"],dict(displayed=3,duplicate=2))
        self.assertEqual({r[1] for r in trial["rows"]},{"2","3","5"})
        self.assertEqual(len(mock.visible),6)

    def test_budget_and_counts(self):
        rows = {str(i):dict(origin="report",title=f"显卡 Y{400+i} 上市，2400 元",family=str(i%2),
                            published="2026-02-03T01:00:00Z",desk="hardware")for i in range(12)}
        audit = {k:dict(lane="today" if int(k)<10 else "previous")for k in rows}
        mock = SimpleNamespace(visible=rows,base={"0","1"},rows=rows,audit=audit,
                               _title=lambda k:[k,audit[k]["lane"],"report",rows[k]["title"]],
                               _passages=lambda k:[],batch="frozen")
        trial = gaps.build(mock,budget=240)
        self.assertEqual(trial["row_bytes"],len(ledger.compact(trial["rows"]).encode()))
        self.assertLessEqual(trial["row_bytes"],240)
        self.assertEqual(trial["counts"]["outside"],2)
        self.assertGreater(trial["counts"]["overflow"],0)
        self.assertEqual(sum(trial["counts"].values()),10)
        all_rows = gaps.build(mock,previous=True)["rows"]
        self.assertEqual({r[1]for r in all_rows},rows.keys()-mock.base)
