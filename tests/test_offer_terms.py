"""Offline tests. Every number below is invented."""
import unittest
from newswire import offer_terms as terms


class Terms(unittest.TestCase):
    def test_subsidy_is_an_eligibility_signal(self):
        text = "活动售价为90元，享国家补贴3%起立减2.70元，下单1件，最终实付低至87.3元。"
        d = terms.inspect([text])
        self.assertEqual(d["check"], "listed_amounts_only")
        self.assertEqual(d["residual_fen"], 0)
        self.assertEqual([g["role"] for g in d["gates"]], ["subsidy"])
        self.assertEqual([text[x["start"]:x["end"]] for x in d["spans"]], ["90元", "3%起", "2.70元", "87.3元"])
        self.assertNotIn("price", d)
        self.assertNotIn("retail", d)

    def test_single_threshold_is_not_a_second_price(self):
        text = "活动价800元，满600元减30元，可叠加定向补贴，直接减免20元，下单1件实付748元。"
        d = terms.inspect(["简版", text])
        step = d["spans"][1]
        self.assertEqual((step["paragraph"], step["role"], step["floor_fen"], step["off_fen"]),
                         (2, "threshold", 60000, 3000))
        self.assertEqual(d["residual_fen"], 200)
        for old, new in [("600", "900"), ("可叠加", "或可享"), ("可叠加", "另享"),
                         ("可叠加", "不可叠加"), ("满600", "每满600"), ("1件", "2件"),
                         ("满600", "未满600"), ("活动价", "原价"), ("满600", "不满600")]:
            with self.subTest(new=new):
                self.assertNotIn("residual_fen", terms.inspect([text.replace(old, new)]))

    def test_no_implied_cashback(self):
        text = "活动价100元，下单1件，收货后晒单返10元京豆，折算实付低至90元"
        d = terms.inspect([text])
        self.assertEqual(d["check"], "non_cash_or_delayed")
        self.assertEqual([x["role"] for x in d["spans"]], ["asking", "reward", "claim"])
        self.assertNotIn("residual_fen", d)
        self.assertEqual(terms.inspect(["活动价100元，立减1元，下单1件实付99元", "好评获赠礼物"])["check"],
                         "non_cash_or_delayed")

    def test_rewards_and_rates(self):
        base = "活动价100元，下单1件，立减10元，实付90元"
        for suffix in ("红包", "代金券", "×12期", "/月", "每期", "消费券"):
            with self.subTest(suffix=suffix):
                data = terms.inspect([base+suffix])
                self.assertNotIn("residual_fen", data)
                if suffix in ("红包", "代金券", "消费券"):
                    self.assertEqual(data["spans"][-1]["role"], "reward")
        for prefix in ("次单", "下次", "返后", "折算"):
            self.assertNotIn("residual_fen", terms.inspect([base.replace("立减", prefix+"立减")]))
        self.assertFalse(terms.inspect(["荣耀 Magic V2折叠屏，性能提升30%。"])["spans"])
        data = terms.inspect([base], title="晒单返京豆后价格")
        self.assertEqual(data["check"], "non_cash_or_delayed")
        self.assertEqual(data["gates"][0]["paragraph"], 0)

    def test_ambiguous_money(self):
        base = "活动标注售价为100元，可享立减10元，下单1件，实付90元"
        for old, new in [("10元", "10.005元"), ("10元", "110元"), ("10元", "10元起"),
                         ("100元", "100至120元"), ("100元", "100元到120元"), ("10元", "10万元"),
                         ("立减", "最高可立减"), ("立减", "未立减"), ("立减", "满30元或立减"),
                         ("1件", "11件"), ("100元", "100.000元"), ("90元", "90元左右"),
                         ("下单", "每满300元再减5元，下单"), ("100元", "1,100元")]:
            with self.subTest(new=new):
                self.assertNotIn("residual_fen", terms.inspect([base.replace(old, new)]))
        for gate in ["套装", "另收运费", "需付尾款", "不参加", "换购另付", "以旧换新不能叠加"]:
            with self.subTest(gate=gate):
                self.assertNotIn("residual_fen", terms.inspect([base, gate]))
        self.assertNotIn("residual_fen", terms.inspect([base, base]))
        self.assertNotIn("residual_fen", terms.inspect(base.split("，")))

    def test_no_inference_from_percentage_or_history(self):
        text = "目前活动价100元，参与1件8折，叠加5%补贴立减2元，下单1件，实付低至78元。"
        self.assertNotIn("residual_fen", terms.inspect([text]))
        text = "券后价仅80元，相比原价100元直降20元"
        self.assertNotIn("residual_fen", terms.inspect([text]))
        self.assertEqual(terms.inspect([text])["spans"][1]["role"], "reference")

    def test_not_every_numeral_is_a_price(self):
        for text in ["USB3.0元素系列", "USB3元素", "3元件", "10元器件", "2元数据",
                     "显示器覆盖100%sRGB色域", "100% DCI-P3", "处理器100%负载"]:
            with self.subTest(text=text):
                self.assertFalse(terms.inspect([text])["spans"])
        d = terms.inspect(["页面标价为900元，补贴金额不超过500元，到手价约为800元，历史最低价为700元。"])
        self.assertEqual([x["role"] for x in d["spans"]], ["asking", "cap", "estimate", "reference"])
        self.assertNotIn("residual_fen", d)

    def test_limits(self):
        for data in ["invalid", [], [None], ["额"*8193], ["1元 " * 107], ["金额"] * 201]:
            if data == []:
                self.assertEqual(terms.inspect(data)["check"], "incomplete")
            else:
                with self.assertRaises(ValueError):
                    terms.inspect(data)
