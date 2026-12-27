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

    @unittest.skipUnless(shutil.which("node"), "node required for receipt contract")
    def test_synthetic_personal_receipt(self):
        import sys
        import tempfile

        script = """
        const c=require("./counter/checkout/core.js");
        const source=require("node:fs").readFileSync("examples/watchlist.ndjson","utf8");
        const b=c.start(source.replaceAll("CN-31","CN-310101").replaceAll("星河 X（虚构）","合成测试机").replaceAll("demo-","sample-"));
        const [p,q]=b.state.items;
        const t=Date.parse("2026-01-02T09:30:00+08:00");
        for(const ms of [t,t+1000]) c.sample(b,p,{
          actual_region:"CN-310101",actual_sku:"S10",actual_item_id:"P11",actual_shop:"样例店1",
          selection:"已选：标准装 16GB",stock:"in_stock",shop:true,spec:true,top:"1200",button:"1200"},ms);
        c.store(b,p,{permission:true,verified:true,publicOffer:true,listing:"detail",
          seller_key:"shopA",delivery:true,specVerified:true,final_sku:"S10",purchase:"single",
          shipping:"0",goods:"1200",discount:"0",total:"1200",terms:"none"},t+2000);
        c.store(b,q,{failure:"identity_missing"},t+3000);
        console.log(JSON.stringify(c.receipt(b)));
        """
        raw = subprocess.check_output(["node", "-e", script], cwd=ROOT)
        with tempfile.TemporaryDirectory() as folder:
            src, dst = Path(folder)/"receipt.json", Path(folder)/"report.json"
            src.write_bytes(raw)
            subprocess.check_output([sys.executable, "-m", "newswire.checkout", str(src),
                                     "--start-at", "2026-01-02T00:00:00+08:00",
                                     "--cutoff", STOP, "--out", str(dst)], cwd=ROOT)
            result = json.loads(dst.read_text(encoding="utf-8"))
            self.assertEqual(result["scope"], "local_watchlist_only")
            self.assertEqual(result["status"]["included"], 1)
            self.assertEqual(result["failures_before_cutoff"], {"identity_missing": 1})
        result = checkout.report(json.loads(raw), STOP, start_at="2026-01-02T09:30:00.500+08:00")
        self.assertEqual(result["status"]["crosses_window_start"], 1)
        for index in (0, 1):
            for key in ("actual_sku", "actual_item_id", "actual_shop"):
                data = json.loads(raw)
                sample = data["entries"][0]["witness"]["samples"][index]
                sample[key] = "other"
                with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                    checkout.report(data, STOP)
                del sample[key]
                with self.assertRaises(ValueError):
                    checkout.report(data, STOP)
        data = json.loads(raw)
        entry = data["entries"][0]
        entry["parts"].update(goods_fen=121000, discount_fen=1000)
        entry["review"].update(starts_at="2026-01-01T10:00:00+08:00",
                               ends_at="2026-01-03T10:00:00+08:00", coupon="满2000减100")
        with self.assertRaisesRegex(ValueError, "below_threshold"):
            checkout.report(data, STOP)
        entry["review"]["coupon"] = "满1210减100"
        with self.assertRaisesRegex(ValueError, "discount_mismatch"):
            checkout.report(data, STOP)
        entry["review"]["coupon"] = "满 1210 元减 10 元"
        self.assertEqual(checkout.report(data, STOP)["status"]["conditional"], 1)
        entry["review"]["coupon"] = "满1210-10"
        self.assertEqual(checkout.report(data, STOP)["status"]["conditional"], 1)
        entry["review"]["subsidy"] = "预售尾款"
        self.assertEqual(checkout.report(data, STOP)["failures_before_cutoff"]["terms_unverified"], 1)
        entry["review"]["subsidy"] = "none"
        for coupon, reason in (("满1211-10", "below_threshold"), ("满1210-11", "discount_mismatch"),
                               ("满1210抵10", "unverified reduction rule")):
            entry["review"]["coupon"] = coupon
            with self.assertRaisesRegex(ValueError, reason):
                checkout.report(data, STOP)

        legacy = json.loads(raw)
        for patch in ({"final_sku": "S11"}, {"purchase": "conditional"}, {"delivery": False},
                      {"spec_verified": False}, {"seller_key": "none"}, {"list_sku": "S11"}):
            data = json.loads(raw)
            data["entries"][0]["verification"].update(patch)
            self.assertNotIn("included", checkout.report(data, STOP)["status"])
        for label in ("付费会员专享", "三人成团", "标准装 16MB", "12期每期", "满200-10", "仅限北京"):
            data = json.loads(raw)
            e = data["entries"][0]
            for row in [data["watchlist"][0], e["witness"]["product"], e["review"]["product"],
                        *e["witness"]["samples"]]:
                row["selection"] = label
            e["review"]["confirmed_selection"] = label
            self.assertNotIn("included", checkout.report(data, STOP)["status"])
        for patch in (dict(channel="app-presale"), dict(channel="installment"), dict(channel="plus"),
                      dict(pack=2), dict(capacity="16GB×2", selection="已选：双条套装")):
            data = json.loads(raw)
            e = data["entries"][0]
            for row in (data["watchlist"][0], e["witness"]["product"], e["review"]["product"]):
                row.update(patch)
            if "selection" in patch:
                for sample in e["witness"]["samples"]:
                    sample["selection"] = patch["selection"]
                e["review"]["confirmed_selection"] = patch["selection"]
            self.assertNotIn("included", checkout.report(data, STOP)["status"])
        data = json.loads(raw)
        data["entries"][0]["witness"]["samples"][1]["actual_region"] = "CN-310102"
        self.assertIn("region_unverified", checkout.report(data, STOP)["failures_before_cutoff"])
        data = json.loads(raw)
        data["entries"].reverse()
        self.assertIn("clock_anomaly", checkout.report(data, STOP)["failures_before_cutoff"])
        from copy import deepcopy
        for channel, platform, expected in (("app", "jd", 0), ("app", "douyin", 2)):
            data = json.loads(raw)
            clone = deepcopy(data["entries"][0])
            clone["witness"]["platform"] = platform
            for part in (clone["witness"], clone["review"]):
                part["evidence"] = "manual-extra-test"
                part["product"].update(watch="other", platform=platform, channel=channel)
            clone["review"]["watch"] = "other"
            data["watchlist"].append(clone["witness"]["product"])
            clone["witness"]["samples"][0]["at"] = "2026-01-02T09:30:04+08:00"
            clone["witness"]["samples"][1]["at"] = clone["witness"]["observed_at"] = "2026-01-02T09:30:05+08:00"
            clone["review"]["checked_at"] = "2026-01-02T09:30:06+08:00"
            data["entries"].append(clone)
            result = checkout.report(data, STOP)
            variant = result["groups"][0]["variants"][0]
            self.assertEqual(variant["covered"], expected)
            self.assertEqual(variant["distinct_sellers"], int(bool(expected)))
        legacy["schema"] = "checkout-v2"
        del legacy["clock_unsafe"]
        for e in legacy["entries"]:
            del e["verification"]
            for sample in e["witness"]["samples"]:
                del sample["actual_region"]
        self.assertIn("legacy_verification_missing", checkout.report(legacy, STOP)["failures_before_cutoff"])
        legacy["schema"] = "checkout-v1"
        for sample in legacy["entries"][0]["witness"]["samples"]:
            for key in ("actual_sku", "actual_item_id", "actual_shop"):
                del sample[key]
        result = checkout.report(legacy, STOP)
        self.assertNotIn("included", result["status"])
        self.assertIn("旧版", result["warning"])
        self.assertEqual(result["failures_before_cutoff"], {"identity_missing": 1, "legacy_identity_missing": 1})

    def test_model_capacity_and_payment_conflicts(self):
        item = dict(model="WD_BLACK SN850X", capacity="2TB", variant="2TB 无散热片", channel="app",
                    shop="样例店", sku_id="skuA", region="CN-310115")
        e = dict(witness={"samples": [{"actual_region": item["region"]}] * 2},
                 verification=dict(seller_key="shop", spec_verified=True, self_verified=False, delivery=True,
                                   final_sku="skuA", list_sku=None, purchase="single"),
                 review=dict(list_fen=None, starts_at=None, member="none", subsidy="none", coupon="none"))
        for label in ("SN850X2TB", "WDS200T2X0E 2TB", "SN850X 2TB 7300MB/s", "SN850X 2TB 40Gbps"):
            self.assertIsNone(checkout._issue(e, dict(item, selection=label)), label)
        for label in ("2×2TB", "数量：2件", "两件装", "SN770", "带散热片", "请选择规格", "领券价",
                      "PLUS价", "预售尾款", "定金", "用券价", "以旧换新价", "每满1000减100"):
            self.assertIsNotNone(checkout._issue(e, dict(item, selection="SN850X 2TB "+label)), label)
        gpu = dict(item, model="RTX 5070 Ti 16G", capacity="16GB", variant="OC")
        self.assertIsNone(checkout._issue(e, dict(gpu, selection="5070 Ti 16GB")))
        self.assertIsNone(checkout._issue(e, dict(gpu, selection="5070 Ti 16GB 256bit")))
        self.assertIsNone(checkout._issue(e, dict(item, model="DDR5", capacity="16GB×2", variant="套装",
                                                  selection="2×16GB", pack=1)))
        self.assertEqual(checkout._issue(e, dict(gpu, selection="5060 Ti 16GB")), "spec_conflict")
        self.assertEqual(checkout._issue(e, dict(gpu, selection="5070 Ti 8GB", capacity="8GB")), "spec_conflict")
