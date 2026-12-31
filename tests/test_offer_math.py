"""Synthetic tests, plus optional read-only checks against externally pinned archives."""
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from newswire import offer_math as om


OFFER = "示范牌 Q321 8GB 京东活动价10.20元，立减1.2元，下单1件实付低至9元。"


def check(*paragraphs, **changes):
    row = dict(kind="purchase_card", title="示范牌", system=False, multiple_products=False,
               rejected_links=0, body_links=[], cards=[
                   dict(product="示范牌 Q321 8GB", platform="jd", card_label="10.21元")])
    row.update(changes)
    return om._check(row, list(paragraphs))


class OfferMath(unittest.TestCase):
    def test_signed_differences(self):
        report = check("", OFFER.replace("9元", "9.01元"))
        self.assertEqual(report["paragraph"], 2)
        self.assertEqual(report["body_gap_fen"], -1)
        self.assertEqual(report["card_gap_fen"], 1)
        self.assertEqual(report["observations"][0]["conditions"], ["低至"])
        self.assertNotIn("示范牌", str(report))

    def test_gift(self):
        for condition in ("首购", "会员"):
            report = check(OFFER.replace("立减1.2元，", f"叠加1.20元{condition}礼金后"))
            self.assertEqual(report["body_gap_fen"], 0)
            self.assertIn(condition, report["observations"][0]["conditions"])

    def test_product_identity_needs_more_than_brand_and_size(self):
        for a, b in [("RTX 4060", "RTX 5060"), ("RTX4060", "RTX4060 Ti"), ("RX 7900 XT", "RX 7900 XTX"),
                     ("DDR5-6000", "DDR4-3200"), ("DDR5 6000", "DDR5-6200"), ("", "")]:
            card = dict(product="示范牌 " + a + " 8GB", platform="jd", card_label="10.20元")
            with self.subTest(a=a, b=b):
                self.assertNotIn("card_gap_fen", check(OFFER.replace("Q321", b), cards=[card]))
        for a, b in [("RTX 4060 Ti", "RTX4060Ti"), ("DDR5-6000", "DDR5 6000")]:
            card = dict(product="示范牌 " + a + " 8GB", platform="jd", card_label="10.20元")
            self.assertEqual(check(OFFER.replace("Q321", b), cards=[card])["card_relation"], "start")
        ddr = dict(product="示范牌 DDR5-4800 8GB CL40", platform="jd", card_label="10.20元")
        line = OFFER.replace("Q321", "DDR5 4800（DDR5世代） CL40")
        self.assertEqual(check(line, cards=[ddr])["card_relation"], "start")
        self.assertNotIn("card_gap_fen", check(line.replace("CL40", "CL36"), cards=[ddr]))
        self.assertNotIn("body_gap_fen", check(OFFER, title="示范牌 Q321 晒单返京豆后价格"))
        self.assertNotIn("body_gap_fen", check(OFFER, "整机专享，晒单返京豆。"))

    def test_no_inference(self):
        for old, new in [
            ("1件", "2件"), ("下单1件", ""), ("1.2元", "1.201元"),
            ("立减1.2元", "享8折"), ("立减", "最高立减"), ("立减", "或可立减"),
            ("9元", "9元起"), ("9元", "9.001元"), ("9元", "9万元"),
            ("9元", "9元/件"), ("活动价", "原价"), ("活动价", "非活动价"),
            ("Q321", "Q432"), ("8GB", "16GB"), ("示范牌", "另一品牌"),
            ("京东", "淘宝"), ("京东", "京东套餐"), ("京东", "京东两件"),
            ("。", "，运费另计。"), ("。", "，另加会员券。"), ("。", "，另加1元。"),
        ]:
            with self.subTest(change=new):
                self.assertNotIn("body_gap_fen", check(OFFER.replace(old, new)))
        self.assertNotIn("card_gap_fen", check(OFFER, OFFER))
        self.assertNotIn("card_gap_fen", check(OFFER, "另需会员"))
        self.assertEqual(check(OFFER, cards=[dict(card_label="10.001元")])["status"],
                         "invalid_card")
        self.assertNotIn("card_gap_fen", check(*OFFER.split("，")))

    def test_attribution(self):
        for change in [dict(cards=[]), dict(multiple_products=True), dict(system=True),
                       dict(kind="platform_conflict"), dict(rejected_links=1)]:
            self.assertEqual(check(OFFER, **change)["status"], "unattributed")

    def test_rate_history_and_precision(self):
        line = "示范牌 Q321 8GB 京东1件8.5折活动，原价20元，到手价17元，较历史售价25元直降32%。"
        report = check(line)
        self.assertEqual(report["method"], "single_rate")
        self.assertEqual(report["body_gap_fen"], 0)
        self.assertEqual(report["observations"][0]["conditions"], ["8.5折"])
        self.assertTrue(report["observations"][0]["history_excluded"])
        for old, new in [("20元", "20.01元"), ("8.5折", "8.5折起"), ("1件", "2件"),
                         ("1件", "满1件"), ("历史", "套餐"), ("历史售价", "其他售价"),
                         ("到手价", "约到手价"), ("17元", "17元另付邮费")]:
            with self.subTest(new=new):
                self.assertNotIn("body_gap_fen", check(line.replace(old, new)))

    def test_kit(self):
        kit = "示范牌 48GB(24GBx2) DDR5 5600 CL40"
        text = OFFER.replace("示范牌 Q321 8GB", kit.replace("x", "×") + "套装")
        card = dict(product=kit, platform="jd", card_label="10.2元")
        report = check(text, cards=[card])
        self.assertEqual(report["unit"], "kit")
        self.assertEqual(report["card_relation"], "start")
        for old, new in [("套装", "单条"), ("套装", "每条套装"), ("48GB", "64GB"),
                         ("5600", "6000"), ("CL40", "CL42"), ("×2", "×3")]:
            self.assertNotIn("body_gap_fen", check(text.replace(old, new), cards=[card]))
        self.assertNotIn("body_gap_fen", check(text.replace("48GB", "64GB"),
                            cards=[dict(card, product=kit.replace("48GB", "64GB"))]))

    def test_claim_and_opaque_card(self):
        card = dict(product="示范牌 B54", platform="tmall", product_id=None, card_label="9元")
        text = OFFER.replace("Q321 8GB 京东", "B54 天猫")
        report = check(text, cards=[card])
        self.assertEqual(report["card_relation"], "claim")
        self.assertEqual(report["card_gap_fen"], -120)
        self.assertNotIn("card_gap_fen", check(text.replace("B54", "B55"), cards=[card]))
        self.assertNotIn("body_gap_fen", check(text.replace("天猫", "京东天猫"), cards=[card]))

    def test_savings_after_claim(self):
        title = "Example逐风V3 AZ 4321"
        line = title + "，京东活动价100元，下单1件，实付80元，立省20元。"
        # Even identical prices cannot bridge unverified brand aliases.
        card = dict(platform="jd", product="样例牌 AZ 4321 逐风V3", card_label="80元")
        report = check(line, title=title, cards=[card])
        self.assertEqual(report["body_gap_fen"], 0)
        self.assertEqual(report["card_relation"], "identity_unknown")
        self.assertNotIn("card_gap_fen", report)
        for bad in [line.replace("立省", "最多立省"), line.replace("逐风", "追风"),
                    line.replace("立省20元", "相比去年立省20元"), line.replace("，立省20元", "")]:
            self.assertNotIn("body_gap_fen", check(bad, title=title, cards=[card]))

    def test_article_isolation(self):
        seal = b'{"files":{"a.html":"test"}}'
        pin = om.sha256(seal).hexdigest()
        row = dict(file="a.html", sha256="test", source="")
        with (patch.object(om.zol, "_read", return_value=seal),
              patch.object(om.zol, "_SOURCE") as source,
              patch.object(om.zol, "_pages", return_value=[(row, "<p>private</p>")]) as pages):
            source.fullmatch.return_value = ("", "", "article")
            with self.assertRaises(ValueError):
                om.analyze(Path("."), pin)
            self.assertEqual(om.analyze(Path("."), pin, isolate=True)["pages"],
                             [{"file": "a.html", "status": "unsupported_article"}])
            row["sha256"] = "changed"
            with self.assertRaisesRegex(ValueError, "outside pin"):
                om.analyze(Path("."), pin, isolate=True)
            for failure in [UnicodeDecodeError("gbk", b"?", 0, 1, "invalid"),
                            ValueError("digest mismatch"), OSError("missing")]:
                pages.side_effect = failure
                with self.assertRaises(type(failure)):
                    om.analyze(Path("."), pin, isolate=True)

    def test_pin_format(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            om.analyze(Path("."), "abc")


@unittest.skipUnless(os.environ.get("OFFER_ARCHIVE"), "optional pinned offline fixture")
class OfflineReplay(unittest.TestCase):
    def test_counts(self):
        root = Path(os.environ["OFFER_ARCHIVE"])
        pin = os.environ["OFFER_PIN"]
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            om.analyze(root, ("0" if pin[0] != "0" else "1") + pin[1:])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            om.main([str(root), "--pin", pin])
        report = json.loads(output.getvalue())
        self.assertFalse(report["verified_retail"])
        self.assertEqual(report, om.analyze(root, pin, isolate=True))
        pages = report["pages"]
        compared = [p for p in pages if p["status"] == "compared"]
        counts = (len(pages), len(compared), sum(bool(p["body_gap_fen"]) for p in compared),
                  sum(bool(p.get("card_gap_fen")) for p in compared))
        self.assertEqual(counts, tuple(map(int, os.environ["OFFER_COUNTS"].split(","))))
        for page in pages:
            if page not in compared:
                self.assertNotIn("body_gap_fen", page)
                self.assertNotIn("card_gap_fen", page)
