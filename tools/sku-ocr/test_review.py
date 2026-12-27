"""Offline synthetic fixtures. No user files are required."""
from copy import deepcopy
import unittest

from review import decide, review


def make(price="123.45", extra=None):
    numbers = ["¥" + price]
    if extra:
        numbers.append("¥" + extra)
    token = dict(box=[240, 29, 710, 79], confidence=50, prices=numbers, labels=["提交订单"])
    return dict(line=1, width=924, image="a"*64, redPercent=66,
                strike=[] if extra is None else [593, 710, 50, 31],
                passes=[[token], [deepcopy(token)], [dict(token, prices=[price])]])


class ReviewTests(unittest.TestCase):
    def test_single_candidate_never_approves(self):
        row, = review([make()])
        self.assertEqual(row["candidate_fen"], 12345)
        self.assertIs(row["approved"], False)
        self.assertEqual(row["stock"], "unknown")
        self.assertEqual(row["independent_images"], 1)
        self.assertEqual(row["time_observations"], 0)

    def test_no_fuzzy_digit_repair(self):
        for bad in ["123.4", "123.46", "12345", "123.450", "123,45"]:
            for j in range(3):
                scan = make()
                scan["passes"][j][0]["prices"] = ["¥"+bad]
                self.assertIsNone(decide(scan)[0])

    def test_ambiguous_coupons_and_selection(self):
        for label in ["会员", "拼团", "成团", "人团", "人拼", "拼购", "拼价", "团长", "拼着买", "专属", "满减", "限时", "团购", "团价", "参团", "直播", "专享", "新客", "新人", "首单", "粉丝", "补贴", "券后", "已下架", "不可购买", "预售", "单价", "单独购买", "拼单", "抢光", "到货通知", "售罄"]:
            scan = make()
            scan["passes"][0][0]["labels"] = [label]
            self.assertIsNone(decide(scan)[0])
        for pct in (0, 39, 100):
            self.assertIsNone(decide(dict(make(), redPercent=pct))[0])

    def test_two_prices_require_a_line_through_right_hand_glyphs(self):
        scan = make(extra="145.67")
        self.assertEqual(decide(scan), (12345, "right_price_struck"))
        for strike in ([], [540, 670, 50, 44], [580, 710, 95, 40],
                       [580, 710, 50, 0], [233, 363, 49, 50]):
            self.assertIsNone(decide(dict(scan, strike=strike))[0])
        self.assertIsNone(decide(make(extra="112.34"))[0])
        self.assertIsNone(decide(dict(make(), strike=scan["strike"]))[0])

    def test_retry_requires_two_marked_reads_and_a_numeric_read(self):
        for missing in (0, 1):
            scan = make(extra="145.67")
            scan["retry"] = [dict(scan["passes"][0][0], box=[240, 14, 710, 64])]
            scan["passes"][1][0]["box"] = [138, 29, 608, 79]
            scan["passes"][missing] = []
            self.assertEqual(decide(scan), (12345, "right_price_struck"))
            for field, bad in (("labels", ["售完"]), ("labels", ["预售"]),
                               ("prices", ["¥123.46", "¥145.67"]),
                               ("prices", ["¥123.45"]), ("confidence", 10),
                               ("box", [240, 14, 590, 64]), ("box", [240, 60, 710, 89])):
                retry = [dict(scan["retry"][0], **{field: bad})]
                self.assertIsNone(decide(dict(scan, retry=retry))[0])
            self.assertIsNone(decide(dict(scan, strike=[]))[0])
            for drop in (1-missing, 2):
                test = deepcopy(scan)
                test["passes"][drop] = []
                self.assertIsNone(decide(test)[0])

    def test_retry_cannot_override_a_symbol_or_warning(self):
        scan = make()
        scan["retry"] = [dict(scan["passes"][0][0], box=[240, 14, 710, 64])]
        for failed in (dict(prices=["¥123.46"]), dict(prices=["¥123,45"]),
                       dict(prices=["¥123.46"], confidence=10),
                       dict(prices=[], labels=["缺货"])):
            scan["passes"][1] = [dict(scan["passes"][0][0], **failed)]
            self.assertIsNone(decide(scan)[0])
        scan["passes"][1] = []
        self.assertEqual(decide(scan)[0], 12345)
        rows = list(review([scan, dict(scan, line=2)]))
        self.assertTrue(all(r["reason"] == "reused_image" for r in rows))

    def test_inset_dual_offers_are_unverified(self):
        for main, reference in [("123.45", "145"), ("123", "145.50"), ("123", "145")]:
            scan = dict(make(price=main, extra=reference), offset=23)
            self.assertEqual(decide(scan), (None, "inset_dual_offer_needs_review"))
        self.assertEqual(decide(dict(make(), offset=23))[0], 12345)

    def test_shared_images_held_even_if_amounts_match(self):
        rows = list(review([make(), dict(make(), line=2)]))
        self.assertEqual([r["reason"] for r in rows], ["reused_image"]*2)
        self.assertTrue(all(r["candidate_fen"] is None for r in rows))


if __name__ == "__main__":
    unittest.main()
