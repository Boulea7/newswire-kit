from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from newswire.collect import collect_one
from newswire.ledger import append,connect,window,records,latest
from newswire.model import normalize

T0="2026-01-02T00:00:00Z"
P="2026-01-02T10:00:00Z"
S="2026-01-02T11:00:00Z"
R="2026-01-02T11:05:00Z"
END="2026-01-03T00:00:00Z"
LATE="2026-01-03T01:00:00Z"
ROW=dict(desk="hardware",topic="storage",family="studio",source="lab",origin="primary",
         url="https://lab.example/dev",title="测试",text="1 TB",basis="explicit",published=P,
         observed=S,mode="captured")


class LedgerTest(TestCase):
    def setUp(self):
        td=TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path=Path(td.name)/"events.db"
        self.db=self.enterContext(connect(self.path,create=True))

    def pool(self,view="live"):
        return window(self.db,"hardware",END,hours=24,view=view)

    def push(self,*rows,channel="fetch",land=R):
        from newswire.ledger import stamp,parse_time
        with patch("newswire.ledger.now",return_value=stamp(parse_time(land))):
            return append(self.db,rows,channel=channel,observed=rows[0]["observed"],source="lab")

    def test_lookahead(self):
        self.push(ROW)
        first=self.pool()
        self.assertEqual(len(first),1)
        for land in (END,LATE):
            altered=dict(ROW,text="2 TB")
            for channel in ("archive","fetch"):
                self.push(altered,channel=channel,land=land)
        self.assertEqual(self.pool(),first)
        self.assertEqual(self.pool("asof"),first)
        self.assertEqual(len(self.pool("archive")),2)
        with self.assertRaises(ValueError):
            records(self.db,[normalize(altered)["id"]],view="asof",cutoff=END)
        self.assertEqual(records(self.db,[first[0]["id"]],cutoff=END),first)

    def test_archive_and_early_repeated(self):
        early=dict(ROW,observed=T0)
        receipt=self.push(early,ROW,ROW,channel="archive")
        self.assertEqual(receipt["unique"],1)
        self.assertEqual(receipt["observations"],2)
        self.assertFalse(self.pool())
        self.assertEqual(len(self.pool("asof")),1)
        self.assertEqual(self.pool("asof")[0]["observed"],"2026-01-02T11:00:00.000000+00:00")
        self.assertEqual(self.pool("history")[0]["observed"],"2026-01-02T00:00:00.000000+00:00")

    def test_backfill_and_future_clock(self):
        self.push(dict(ROW,mode="backfill"),channel="archive")
        self.push(ROW,land=P)
        self.assertEqual(self.pool("live"),[])
        self.assertEqual(self.pool("asof"),[])
        self.assertEqual(len(self.pool("history")),2)

    def test_revision_forces_full_response(self):
        source={k:ROW[k] for k in ("desk","topic","family","origin")}
        source.update(id="lab",url="https://lab.example/rss",kind="rss")
        def fetch(at,status=200):
            with patch("newswire.collect.now",return_value=at),patch(
                "newswire.collect.fetch",return_value=(b"data",{"status":status,"etag":"sample"})
            ) as f,patch("newswire.collect.parse_items",return_value=[dict(ROW,observed=at)]):
                result=collect_one(self.db,source,hosts=frozenset({"lab.example"}))
                return result,f.call_args.kwargs
        r,_=fetch(T0)
        self.assertEqual(r["future"],1)
        r,k=fetch("2026-01-02T01:00:00Z",304)
        self.assertEqual((r["status"],k["etag"]),("unchanged","sample"))
        r,k=fetch(S)
        self.assertIsNone(k["etag"])
        self.assertFalse(r["future"])
        with patch("newswire.collect.PARSER_REVISION",88):
            r,k=fetch(R,304)
            self.assertIsNone(k["etag"])
            self.assertEqual(r["status"],"bad_response")
        self.assertIsNone(latest(self.db,"lab")[1]["pending"])

