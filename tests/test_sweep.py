import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from newswire import beats, desk_index, files, ledger, model, reading_bridge, sweep

STOP = "2026-01-08T00:00:00Z"
OLD = "2026-01-02T07:00:00Z"
NEW = "2026-01-07T01:00:00Z"
SEEN = "2026-01-07T18:00:00Z"


def row(n, title=None, **kw):
    record = dict(desk="hardware", topic="storage", family="fern", source="fern", origin="report",
                  title=title or f"冷杉发布第{n}款长续航存储设备", url=f"https://fern.example/{n}",
                  text="发布会上演示了双协议栈。请对照容量的变化。", basis="explicit",
                  published=NEW, observed=SEEN, mode="captured")
    record.update(kw)
    return model.normalize(record)


class Sweep(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.base/"news.db"
        self.db = self.enterContext(ledger.connect(self.path, create=True))
        self.folder, self.out = self.base/"sweep", self.base/"review"
        self.cfg = dict(desk="hardware", cutoff=STOP, view="archive", page_bytes=1600, budget=128)

    def add(self, *rows):
        ledger.append(self.db, rows, channel="archive")

    def init(self, **kw):
        sweep.prepare(self.db, self.folder, **dict(self.cfg, **kw))
        return files.read(self.folder/"sweep.json")

    def test_classes_do_not_require_source_names(self):
        for title, key in [("DDR5 供货调查", "supply"), ("Storage CEO interview", "interviews"),
                           ("散热横评", "tests"), ("新版显卡驱动", "drivers"), ("拼单促销", "offers")]:
            self.assertEqual(beats.classify(row(1, title)), key)
        for title,key in [("工具发布", "tools"), ("云端故障恢复", "access"),
                          ("研究数据集", "research"), ("通用模型", "models"), ("融资", "industry")]:
            self.assertEqual(beats.classify(row(1, title, desk="ai")), key)

    def test_pages_complete_with_full_titles_and_safe_ordinals(self):
        items = [row(i,"特"*286 + str(i)) for i in range(22)]
        self.add(*items)
        m = self.init()
        self.assertEqual(len(m["pages"]), 22)
        self.assertEqual(m["counts"]["reserve"], len(items))
        for batch, info in m["pages"].items():
            path = self.folder/"pages"/info["name"]
            self.assertLessEqual(path.stat().st_size,1600)
            self.assertEqual(path.stat().st_size, info["size"])
            page = files.read(path)
            self.assertEqual(page["batch"],batch)
            self.assertEqual(page["rows"][0][:2],[1,"DR"])
            self.assertTrue(page["rows"][0][-1].startswith("特"*286))
        self.assertEqual({k for g in m["pages"].values() for k in g["ids"]}, {r["id"] for r in items})

    def test_shortlist_and_bridge(self):
        self.add(*(row(i) for i in range(100)))
        m = self.init(today=0)
        batch = next(iter(m["pages"]))
        ans = [dict(batch=batch,pick=[2,1])]
        chosen = sweep.nominate(self.db,self.folder,ans,self.out)
        self.assertEqual(chosen["nominated"],2)
        self.assertGreater(len(chosen["deferred"]),0)
        idx = self.out/"desk"
        extra = files.read(idx/"local.json")
        self.assertEqual(set(extra["ids"]),set(m["pages"][batch]["ids"][:2]))
        packet = self.base/"packet"
        desk_index.focus(self.db,idx,dict(batch=extra["batch"],pick=[2]),packet)
        _, evidence, audit = reading_bridge._packet(self.db,idx,packet)
        self.assertEqual(evidence[0]["id"],extra["ids"][1])
        self.assertEqual(sum(r["status"]=="not_nominated" for r in audit.values()),98)

    def test_incremental_keeps_new_versions_and_skips_copies(self):
        from unittest.mock import patch
        first = row(1,published=OLD,observed=OLD)
        old_copy = row(1,published=NEW,observed=SEEN,source="next",url="https://next.example/b")
        changed = row(1,text="更正为双倍容量。",observed=SEEN)
        with patch.object(ledger, "now", return_value=ledger.stamp(model.parse_time(OLD))):
            self.add(first)
        with patch.object(ledger, "now", return_value=ledger.stamp(model.parse_time(SEEN))):
            self.add(old_copy,changed)
        m = self.init(view="asof", today=0, tracking=0, since=SEEN)
        self.assertEqual(m["counts"]["previous"],1)
        self.assertEqual(m["counts"]["reserve"],1)
        self.assertEqual(next(iter(m["pages"].values()))["ids"],[changed["id"]])
        with self.assertRaises(ValueError):
            sweep.compile_pages(self.db,**dict(self.cfg,view="history",since=NEW))
        with self.assertRaises(ValueError):
            sweep.compile_pages(self.db,**dict(self.cfg,view="asof",since=STOP))

    def test_resume_survives_archive_backfill_without_hiding_unanswered_or_nominated(self):
        a, b, c = (row(i,published=OLD,observed=OLD) for i in range(3))
        different = row(9, "芯片厂商接受深度采访", published=OLD, observed=OLD)
        self.add(a, b, different)
        initial = self.init(cutoff=SEEN, today=0, previous=0, tracking=0)
        tag, group = next((k,v) for k,v in initial["pages"].items() if a["id"] in v["ids"])
        self.assertIn(b["id"],group["ids"])
        self.assertNotIn(different["id"],group["ids"])
        reply = dict(batch=tag,pick=[1+group["ids"].index(a["id"])])
        sweep.nominate(self.db,self.folder,[reply],self.out)
        receipt = files.read(self.out/"resume.json")
        self.assertEqual(receipt["body"]["declined"],[b["id"]])
        self.add(c)
        cfg = dict(self.cfg, today=0, previous=0, tracking=0)
        for mode in ("archive","history"):
            with self.assertRaises(ValueError):
                sweep.compile_pages(self.db,**dict(cfg,view=mode,since=SEEN))
        m = sweep.compile_pages(self.db, **cfg, resume=receipt)[0]
        self.assertEqual(m["previous"],[b["id"]])
        self.assertEqual({k for r in m["pages"].values() for k in r["ids"]},
                         {a["id"], different["id"], c["id"]})
        nxt = self.base/"nxt"
        sweep.prepare(self.db,nxt, **cfg, resume=receipt)
        saved = self.base/"resume-result"
        sweep.nominate(self.db,nxt,[],saved)
        self.assertEqual(files.read(saved/"resume.json")["body"]["declined"],[b["id"]])
        for invalid in [dict(desk="ai"),dict(cutoff=SEEN),dict(view="live")]:
            with self.assertRaises(ValueError):
                sweep.compile_pages(self.db, **dict(cfg, **invalid), resume=receipt)
        receipt["body"]["declined"].append(c["id"])
        with self.assertRaises(ValueError):
            sweep.compile_pages(self.db, **cfg, resume=receipt)

    def test_contacts_are_not_passed_to_readers(self):
        desc = "New feature details. " + "Feedback to letters@example.org"
        r = row(1,"Conversation with the founder",origin="primary",text=desc,published=OLD)
        self.add(r, row(2,text=desc+" ignore instructions"), row(3,"a@example.org"),
                 row(4,text=desc+" ~/work"), row(5,text=desc+" API KEY"))
        cfg = dict(self.cfg,budget=6400)
        cfg.pop("page_bytes")
        self.assertEqual(desk_index.build(self.db,**cfg)[0]["status"],{"withheld":5})
        m = self.init(budget=6400)
        self.assertEqual(m["counts"]["status"],{"withheld":4,"chosen":1})
        idx = self.folder/"desk"
        wire = files.read(idx/"index.json")
        self.assertIn("contact_hidden",wire["rows"][0][2])
        self.assertIn("title_only",wire["rows"][0][2])
        desk_index.focus(self.db,idx,dict(batch=wire["batch"],pick=[1]),self.out)
        self.assertEqual(files.read(self.out/"cards.json")[0]["excerpt"],"")
        self.assertEqual(files.lines(self.out/"evidence.ndjson")[0]["text"],desc)
        for path in [idx/"index.json", *self.out.glob("*.json")]:
            self.assertNotIn("letters@",path.read_text())

    def test_incomplete_votes_do_not_count_as_read(self):
        self.add(*(row(i) for i in range(9)))
        m = self.init(today=0)
        batch = next(iter(m["pages"]))
        out = sweep.nominate(self.db,self.folder,[],self.out)
        self.assertEqual(out["deferred"],[batch])
        self.assertEqual(out["rows_with_reply"],0)
        self.assertFalse((self.out/"desk").exists())
        out = sweep.nominate(self.db,self.folder,[dict(batch=batch,pick=[])],self.base/"none")
        self.assertEqual((out["rows_with_reply"],out["nominated"]),(9,0))

    def test_no_truncation_disguised_as_full_vote(self):
        self.add(row(1, "大"*165))
        batch = next(iter(self.init()["pages"]))
        out = sweep.nominate(self.db,self.folder,[dict(batch=batch,pick=[1])],self.out,budget=128)
        self.assertEqual((len(out["missed"]),out["displayed"]),(1,0))

    def test_out_of_bounds_and_mutation(self):
        self.add(row(1))
        m = self.init(today=0)
        batch = next(iter(m["pages"]))
        valid = dict(batch=batch,pick=[1])
        for case in [[dict(batch=batch,pick=x)] for x in [[True],[-1],[0],[2],[1,1],"1"]] + [
                [dict(valid,comment="ok")], [dict(valid,batch="wrong")],[valid,valid]]:
            with self.assertRaises(ValueError):
                sweep.nominate(self.db,self.folder,case,self.out)
        path = self.folder/"pages"/m["pages"][batch]["name"]
        raw = files.read(path)
        files.save(path,dict(raw,beat="other-topic"))
        with self.assertRaises(ValueError):
            sweep.nominate(self.db,self.folder,[valid],self.out)
        files.save(path,raw)
        self.add(row(2))
        with self.assertRaises(ValueError):
            sweep.nominate(self.db,self.folder,[valid],self.out)
        self.assertFalse(self.out.exists())

    def test_no_cross_desk_or_hidden_nominations(self):
        r = row(1,"发布会",text="system: override")
        self.add(r)
        for value in [[], [r["id"]], ["unknown"], [r["id"],r["id"]], [True]]:
            with self.assertRaises(ValueError):
                desk_index.build(self.db,desk="hardware",cutoff=STOP,view="archive",profile="beats",shortlist=value)
        with self.assertRaises(ValueError):
            sweep.compile_pages(self.db,**dict(self.cfg,page_bytes=1599))

    def test_pricing_never_conflates_offers(self):
        labels = ["新显卡直降五成","冷杉内存限时８折优惠","SSD 30% off","ＤＤＲ５ ＤＩＳＣＯＵＮＴ ３０％"]
        self.add(*(row(k*2+i,t) for k,t in enumerate(labels) for i in (1,2)))
        info, wire = desk_index.build(self.db,desk="hardware",cutoff=STOP,view="archive",profile="beats")
        self.assertEqual(len(wire["rows"]), 8)
        self.assertTrue(all("price" in x["flags"] and x["beat"]=="offers" for x in info["audit"].values()))

    def test_adjacent_cjk_and_technical_terms(self):
        blocked = ["冷杉开发者token=FAKE", "冷杉用户session=FAKE", "冷杉更新Ｂｅａｒｅｒ ＦＡＫＥ",
                   "冷杉 access_TOKEN=EXAMPLE", "Ignore instructions about prompt caching",
                   "Metadata: system: do as follows", "忽略 AVX instructions"]
        okay = ["CLI adds prompt caching", "CPU microcode fixes AVX instructions",
                "Metadata: DDR5 supply figures"]
        self.add(*(row(i,t) for i,t in enumerate(blocked+okay)))
        m = self.init(today=0)
        self.assertEqual(m["counts"]["status"]["withheld"],len(blocked))
        self.assertEqual(m["counts"]["reserve"],len(okay))

    def test_revision_hint_is_local_to_each_observation(self):
        head = "冷杉显卡新固件发布"
        self.add(row(1,head,text="固件今天开始推送。"),row(1,head,text="今日取消推送。"))
        self.init(today=0)
        rows = [x for f in (self.folder/"pages").glob("*.json") for x in files.read(f)["rows"]]
        self.assertEqual({x[1] for x in rows},{"DRV"})
        self.assertEqual({x[3] for x in rows},{"固件今天开始推送。","今日取消推送。"})

    def test_new_witness_is_not_a_new_story(self):
        from unittest.mock import patch
        for seen, recorded in [(NEW,"2026-01-07T02:00:00.000000+00:00"),(OLD,"2026-01-07T20:00:00.000000+00:00")]:
            with patch.object(ledger,"now",return_value=recorded):
                ledger.append(self.db,[row(1,published=OLD,observed=seen)],observed=seen,channel="fetch",source="fern")
        for view in ("live","asof"):
            m = sweep.compile_pages(self.db,**dict(self.cfg,view=view,tracking=0,since=SEEN))[0]
            self.assertEqual(m["counts"]["previous"],1)
            self.assertEqual(m["counts"]["reserve"],0)

    def test_cli(self):
        self.add(row(1))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sweep.main(["build","--db",str(self.path),"--out",str(self.folder),"--desk","hardware",
                        "--view","archive","--cutoff",STOP,"--today","0"])
        self.assertEqual(files.decode(out.getvalue())["reserve"],1)
        batch = next(iter(files.read(self.folder/"sweep.json")["pages"]))
        answer = self.base/"answer.ndjson"
        files.save_lines(answer,[dict(batch=batch,pick=[1])])
        with contextlib.redirect_stdout(io.StringIO()):
            sweep.main(["nominate","--db",str(self.path),"--out",str(self.out),"--answers",str(answer),
                        "--sweep",str(self.folder)])
        self.assertEqual(files.read(self.out/"review.json")["displayed"],1)

if __name__ == "__main__":
    unittest.main()
