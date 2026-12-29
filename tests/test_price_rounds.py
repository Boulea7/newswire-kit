from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import files
from newswire.price_rounds import main, plan, priority

EXAMPLES = Path(__file__).resolve().parents[1]/"examples"
START = "2026-01-03T08:00:00+08:00"
STOP = "2026-01-03T12:00:00+08:00"


def read(name):
    return files.lines(EXAMPLES/(name + ".ndjson"))


def inspected(items, prices, day="02"):
    witnesses, reviews = [], []
    for item, amount in zip(items, prices, strict=True):
        sample = deepcopy(read("witnesses")[0])
        review = deepcopy(read("reviews")[0])
        when = "2026-01-" + day + "T09:"
        code = "demo-" + day + "-" + item["watch"]
        sample.update(v=2, evidence=code, platform=item["platform"], product=deepcopy(item),
                      observed_at=when+"10:01+08:00")
        for k, r in enumerate(sample["samples"]):
            r.update(at=when+f"10:0{k}+08:00", selection=item["selection"],
                     top_fen=amount, button_fen=amount)
        review.update(evidence=code, watch=item["watch"], checked_at=when+"16:00+08:00",
                      product=deepcopy(item), confirmed_selection=item["selection"],
                      confirmed_total_fen=amount, list_fen=amount)
        witnesses.append(sample)
        reviews.append(review)
    return witnesses, reviews


class PriceRounds(unittest.TestCase):
    def setUp(self):
        self.w = read("watchlist")[:4]
        self.old, self.reviews = inspected(self.w, [13000,10000,10300,11000])

    def initial(self, **kw):
        return plan(self.w, self.old, self.reviews, boundary=START, **kw)

    def later(self, amounts):
        a, b = inspected(self.w[1:1+len(amounts)], amounts, "03")
        return self.initial(current=a, current_reviews=b, as_of=STOP)

    def test_first_round_and_no_price_to_editor(self):
        report, queue = self.initial()
        self.assertEqual(queue, self.w[1:3])
        self.assertEqual(report["deferred"], ["demo-1","demo-4"])
        self.assertTrue(report["practice"])
        self.assertNotIn("price_fen", str(report))
        self.assertNotIn("10000", str(report["groups"][0]["first"]))
        self.assertNotIn("shop", str(report))
        self.w.reverse()
        self.assertEqual(self.initial(), (report, queue))

    def test_expand_if_previous_winner_may_have_raised_price(self):
        r, q = self.later([10300,10400])
        self.assertEqual(q,[self.w[0],self.w[3]])
        self.assertEqual(r["groups"][0]["reasons"], ["possible_rise"])
        self.assertEqual(r["counts"]["current"], 2)
        self.assertEqual(r["counts"]["deferred"], 0)

    def test_gap_recheck(self):
        r, q = self.later([9000])
        self.assertEqual(r["groups"][0]["reasons"], ["initial_unresolved"])
        self.assertCountEqual(q, [self.w[k] for k in (0,2,3)])
        r, q = self.later([10000,11000])
        self.assertFalse(q)
        self.assertEqual(r["counts"]["deferred"],2)
        self.assertEqual(r["counts"]["current"],2)

    def test_pending_never_displaces_unrelated_key(self):
        a,b=inspected(self.w[1:3], [10300,10400], "03")
        r, q=self.initial(current=a, current_reviews=b[:1], as_of=STOP)
        self.assertEqual(r["counts"]["current"], 1)
        self.assertIn(self.w[2],q)
        for k,v in (("approved",False), ("origin","backfill"), ("member","vip")):
            altered=deepcopy(b)
            altered[1][k]=v
            self.assertEqual(self.initial(current=a,current_reviews=altered,as_of=STOP)[1], q)
        a[1]["samples"][1]["button_fen"]+=1
        self.assertEqual(self.initial(current=a,current_reviews=b,as_of=STOP)[1],q)

    def test_rotation_and_clock(self):
        for d in ("02","03","04"):
            r,q=plan(self.w,self.old,self.reviews,boundary=f"2026-01-{d}T18:00:00+08:00")
            self.assertEqual(len(q), 4 if d=="02" else 2)
        self.assertEqual(self.initial(), plan(self.w,self.old,self.reviews,boundary="2026-01-03T00:00:00Z"))
        for cutoff in (START,"2026-01-04T08:00:01+08:00", "2026-01-03T11:00:00"):
            with self.assertRaises(ValueError):
                self.initial(current=[],current_reviews=[],as_of=cutoff)

    def test_five_percent_inclusive_and_all_shops(self):
        self.w.append(read("watchlist")[4])
        self.old,self.reviews=inspected(self.w,[10500,10000,10100,10501,99900])
        r,q=self.initial()
        self.assertEqual(r["deferred"],["demo-4"])
        self.assertEqual([r["groups"][0]["first"][k] for k in ("demo-1","demo-5")],["near","near"])
        self.assertEqual(len(self.initial(near_bp=0)[1]),2)

    def test_spec_separation_and_domestic_single_unit(self):
        self.w[1]["region"]="CN-01"
        self.w[2]["variant"]="其他"
        self.w[3]["edition"]="overseas"
        self.w.append(dict(read("watchlist")[4],pack=2))
        self.old,self.reviews=inspected(self.w,[10500,10000,10100,10501,99900])
        r,q=self.initial()
        self.assertEqual((len(q),len(r["groups"]),len(r["exclusions"])), (3,3,2))

    def test_strict_boundary_and_unbound(self):
        self.reviews[0]["checked_at"]=START
        with self.assertRaises(ValueError):self.initial()
        self.setUp()
        self.old[0]["product"]["shop"]="其他店铺"
        with self.assertRaises(ValueError):self.initial()
        with self.assertRaises(ValueError):self.initial(current=[],as_of=STOP)
        with self.assertRaises(ValueError):plan(self.w,self.old,self.reviews,boundary="2026-01-06T12:00:00+08:00")
        with self.assertRaises(ValueError):plan(self.w,read("witnesses")[:1],[],boundary=START)

    def test_evidence_conflicts(self):
        a,b=inspected(self.w[:1], [13000], "03")
        b[0]["evidence"]=a[0]["evidence"]=self.old[1]["evidence"]
        with self.assertRaises(ValueError):self.initial(current=a,current_reviews=b,as_of=STOP)
        for n in (True,-1,10001,0.5):
            with self.assertRaises(ValueError):self.initial(near_bp=n)
        with self.assertRaises(ValueError):priority({"x":dict(status="included",price_fen=True)},False,0)

    def test_no_data_is_full_review(self):
        report,queue=plan(self.w,[],[],boundary=START)
        self.assertEqual(report["counts"]["first"],4)
        self.assertEqual(queue,self.w)

    def test_cli_output_is_private_and_fresh(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"new"
            args=["--watchlist",str(EXAMPLES/"watchlist.ndjson"),"--previous",str(EXAMPLES/"witnesses.ndjson"),
                  "--previous-reviews",str(EXAMPLES/"reviews.ndjson"),"--boundary",START,"--out",str(p)]
            stdout=io.StringIO()
            with redirect_stdout(stdout):main(args)
            self.assertEqual(len(files.lines(p/"watchlist.ndjson")),6)
            self.assertEqual(files.decode(stdout.getvalue())["counts"]["deferred"],1)
            self.assertEqual(files.read(p/"plan.json")["deferred"],["demo-1"])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):main(args)


if __name__ == "__main__":
    unittest.main()
