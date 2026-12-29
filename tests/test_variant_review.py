import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import variant_review as v

QUERY = dict(model="RTX 5060 Ti", capacity="16G", require=["七彩虹", "战斧", "DUO"],
             exclude=["OC", "ULTRA", "豪华版"])
TITLE = "样例 七彩虹 战斧 GeForce RTX 5060 Ti DUO 16GB 显卡"
CUT = "2026-11-05T20:00:00+08:00"


def row(**kwargs):
    return dict(dict(title=TITLE, platform="jd", shop="示例甲", spec="", terms="", price_fen=510000,
                     observed="2026-11-05T03:15:00+00:00", hold=[]), **kwargs)


def audit(*cards):
    return v.classify(QUERY, list(cards), CUT)


class Triage(unittest.TestCase):
    def test_one_lead(self):
        result = audit(row(), row(), row(shop="示例乙"))
        self.assertEqual(result["cards"], 3)
        self.assertEqual(result["review"], [[0, 1], [2]])
        self.assertEqual(result["verified_checkout"], 0)
        blob = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("示例", blob)
        self.assertNotIn("510000", blob)
        self.assertNotIn("sku", blob)

    def test_failures(self):
        for field, value, flag in (
            ("hold", ["upstream"], "source_hold"),
            ("title", TITLE.replace("Ti ", ""), "missing_exact_model"),
            ("title", TITLE.replace("16GB", "8GB"), "wrong_or_missing_capacity"),
            ("title", TITLE.replace("DUO", "TRIO"), "incomplete_variant"),
            ("title", TITLE.replace("DUO", "DUO2"), "incomplete_variant"),
            ("title", TITLE.replace("DUO", "DUO OC"), "excluded_variant"),
            ("title", TITLE + " 8G", "multiple_capacities"),
            ("title", TITLE + " 华硕", "assortment"),
            ("title", TITLE + "Ultra", "assortment"),
            ("title", TITLE + " 不含显卡", "other_product_or_condition"),
            ("title", TITLE + " 显卡挡板", "other_product_or_condition"),
            ("title", TITLE + " 免费延保", "other_product_or_condition"),
            ("title", TITLE + " 会员专享", "price_condition"),
            ("title", TITLE + " 预估到手", "price_condition"),
            ("spec", "16GB · 5060件/包装单位", "package_label"),
            ("spec", "8GB/16GB", "assortment"),
            ("terms", "参考价 需京东PLUS", "price_condition"),
            ("terms", "新人券后", "price_condition"),
            ("shop", "京东自营", "unknown_store"),
            ("shop", "平台未提供", "unknown_store"),
            ("shop", "", "unknown_store"),
            ("platform", "multi", "mixed_platform"),
            ("price_fen", None, "missing_amount"),
            ("observed", None, "unknown_time"),
            ("observed", "2026-11-04T15:59:59Z", "different_day"),
            ("observed", "2026-11-05T12:00:01Z", "future"),
        ):
            with self.subTest(field=field, value=value):
                r = audit(row(**{field:value}))
                self.assertFalse(r["review"])
                self.assertEqual(r["reasons"].get(flag), 1, r)

    def test_cannot_buy_back_a_hold(self):
        for field in (dict(price_fen=345600), dict(terms="PLUS"),
                      dict(observed="2026-11-05T12:00:01Z"), dict(hold=["ambiguous"])):
            result = audit(row(), row(**field))
            self.assertFalse(result["review"])
            self.assertEqual(result["descriptions"], 1)
            self.assertEqual(result["held"][0]["refs"], [0, 1])
            if "hold" not in field:
                self.assertEqual(result["reasons"]["display_conflict"], 1)

    def test_ssd(self):
        q = dict(model="990 PRO", capacity="2TB", require=["三星", "MZ-V9P2T0BW", "国行"])
        title = "三星990 PRO PCIe 4.0 NVMe SSD 2TB"
        resolved = title + " MZ-V9P2T0BW 国行"
        b = v.classify(q, [row(title=title), row(title=resolved, spec="2048GB"), row(title=resolved),
                           row(title=resolved.replace("0BW", "0BWX"))], CUT)
        self.assertEqual(b["review"], [[2]])
        self.assertEqual(b["reasons"]["incomplete_variant"], 2)
        self.assertEqual(b["reasons"]["multiple_capacities"], 1)

    def test_bad_input(self):
        for q in (dict(require=[]), dict(require=[" "]), dict(model="14600K"), dict(model="GPU"),
                  dict(require=["DUO"], exclude=["ｄｕｏ"]), dict(capacity="2.0T"), dict(other=1)):
            with self.assertRaises(ValueError):
                v.classify(dict(QUERY, **q), [], CUT)
        for r in (row(hold=""), row(platform="amz"), row(price_fen=0),
                  row(price_fen=True), row(price_fen=1.0), row(observed=CUT[:19])):
            with self.assertRaises(ValueError):
                audit(r)

    def test_command(self):
        with TemporaryDirectory() as tmp:
            q, r = Path(tmp) / "q.json", Path(tmp) / "r.json"
            q.write_text(json.dumps(QUERY))
            p = dict(kind="listing_leads_only", pages=[dict(received=CUT, available=CUT, cutoff=CUT)], rows=[row()])
            r.write_text(json.dumps(p))
            with patch("sys.argv", ["variant_review", str(q), str(r), "--cutoff", CUT]):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    v.main()
                self.assertEqual(json.loads(out.getvalue())["review"], [[0]])
                p["pages"][0].update(available="2026-11-05T20:01:00+08:00")
                r.write_text(json.dumps(p))
                with self.assertRaises(ValueError):
                    v.main()
                r.write_text('[{"shop":1,"shop":2}]')
                with self.assertRaises(ValueError):
                    v.main()
