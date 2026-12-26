"""Local checkout receipts and their failure timeline."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from newswire import checkout, files

ROOT = Path(__file__).resolve().parents[1]
STOP = "2026-01-02T10:00:00+08:00"


def fixture():
    products = files.lines(ROOT / "examples/watchlist.ndjson")[:4]
    entries = []
    for w, r, p in zip(files.lines(ROOT / "examples/witnesses.ndjson"),
                       files.lines(ROOT / "examples/reviews.ndjson"), products):
        w.update(v=2, product=p, evidence="practice-"+w["evidence"])
        r.update(product=p, evidence=w["evidence"], condition_source="checkout", member="none")
        entries.append(dict(witness=w, review=r, failure=None,
                            parts=dict(goods_fen=r["confirmed_total_fen"], discount_fen=0)))
    return dict(schema="checkout-v1", practice=True, watchlist=products, entries=entries)


class CheckoutTest(unittest.TestCase):
    def test_tamper(self):
        for change in ("amount", "sku", "practice", "extra", "conditional"):
            data = fixture()
            first = data["entries"][0]
            if change == "amount":
                first["parts"]["goods_fen"] += 1
            if change == "sku":
                first["witness"]["product"] = data["watchlist"][1]
            if change == "practice":
                data["practice"] = False
            if change == "extra":
                first["parts"]["notes"] = "must not persist"
            if change == "conditional":
                first["review"]["member"] = "paid"
            with self.subTest(change=change), self.assertRaises(ValueError):
                checkout.report(data, STOP)

    def test_ordinary_then_unavailable(self):
        data = fixture()
        self.assertEqual(checkout.report(data, STOP)["status"]["included"], 4)
        p = data["watchlist"][0]
        when = "2026-01-02T09:59:00+08:00"
        row = dict(product=p, evidence="practice-challenge")
        data["entries"].append(dict(
            witness=dict(row, platform=p["platform"], via="manual", v=2, samples=[], observed_at=when),
            review=dict(row, watch=p["watch"], approved=False, checked_at=when),
            parts=None, failure="challenge"))
        current = checkout.report(data, STOP)
        self.assertEqual(current["status"]["included"], 3)
        self.assertEqual(current["failures_before_cutoff"], {"challenge": 1})
        self.assertEqual(current["groups"][0]["samples"][0]["failure"], "challenge")
        earlier = checkout.report(data, when)
        self.assertEqual(earlier["status"]["included"], 4)
        self.assertNotIn("failure", earlier["groups"][0]["samples"][0])

    @unittest.skipUnless(shutil.which("node"), "node required for browser contract")
    def test_browser_to_board(self):
        script = """
        const c=require("./counter/checkout/core.js");
        const b=c.start(require("node:fs").readFileSync("examples/watchlist.ndjson","utf8"));
        const t=Date.parse("2026-01-02T09:30:00+08:00");
        for(const p of b.state.items.slice(0,4)) {
          if (p.platform==="douyin" || p.platform==="pdd") {
            c.store(b,p,{failure:p.platform==="douyin"?"login":"sold_out"},t);
            continue;
          }
          const coupon=p.platform==="taobao";
          for (const ms of [t,t+1100])
            c.sample(b,p,{selection:p.selection,stock:"in_stock",shop:true,spec:true,
              top:"109.90",button:"109.90"},ms);
          c.store(b,p,{permission:true,verified:true,publicOffer:true,listing:"detail",
            shipping:"10",goods:coupon?"109.90":"99.90",discount:coupon?"10":"0",total:"109.90",
            terms:coupon?"conditional":"none",member:"none",coupon:"满100减10",subsidy:"none",
            start:"2026-01-02T09:00:00+08:00",end:"2026-01-03T12:00:00+08:00"},t+2000);
        }
        console.log(JSON.stringify(c.receipt(b)));
        """
        data = json.loads(subprocess.check_output(["node", "-e", script], cwd=ROOT))
        board = checkout.report(data, STOP)
        self.assertEqual(board["scope"], "practice_only")
        self.assertEqual(board["status"]["conditional"], 1)
        self.assertEqual(board["status"]["included"], 1)
        self.assertEqual(board["groups"][0]["minima_fen"], {"jd": 10990})
        self.assertEqual(board["failures_before_cutoff"], {"login": 1, "sold_out": 1})
