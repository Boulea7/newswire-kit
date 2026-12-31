import unittest

from newswire.edition_versions import review, _unique


def sample(hour, title, **fields):
    time = f"2026-01-01T{hour:02}:00:00Z"
    return dict(dict(source="demo", url="https://example.org/article-50-percent",
                     title=title, observed=time, available=time), **fields)


STOP = "2026-01-01T12:00:00Z"


class Editions(unittest.TestCase):
    def test_lost_and_returned(self):
        a = sample(1, "Laptop sample up to 11%", summary="demo")
        b = sample(3, "New sample", summary="demo")
        c = sample(4, a["title"], summary="demo")
        result = review([b, a, a, c], STOP)
        self.assertTrue(result["review_only"])
        lost, restored = result["alerts"]
        self.assertEqual(lost["old_only"], ["11%"])
        self.assertEqual(lost["old_scope"], ["laptop", "up to"])
        self.assertEqual(restored["new_only"], ["11%"])
        self.assertEqual(lost["witnesses"][1]["row"], 1)
        self.assertNotIn("summary", lost["untrusted_excerpts"])

    def test_cutoff_receipt_not_publication(self):
        result = review([sample(1, "2GB", available=STOP),
                         sample(2, "3GB"), sample(12, "4GB")], STOP)
        self.assertEqual((result["excluded"], result["alerts"]), (2, []))

    def test_identical_text_separate_identity(self):
        a = sample(1, "5%")
        for variant in [dict(source="another"), dict(id="b"), dict(url="https://example.org/b")]:
            self.assertFalse(review([a, sample(2, "10%", **variant)], STOP)["alerts"])
        self.assertFalse(review([a, sample(2, "5% revised wording")], STOP)["alerts"])

    def test_conflict_notice_and_conditions(self):
        a = sample(1, "demo", summary="仅限会员 15W")
        b = sample(2, "demo", summary="更正 17W")
        alert, = review([a, b], STOP)["alerts"]
        self.assertIn("possible_conflict", alert["flags"])
        self.assertIn("correction_review", alert["flags"])
        self.assertIn("会员", alert["old_scope"])
        self.assertEqual(alert["new_only"], ["17W"])

    def test_unchanged_number_new_scope_or_retraction(self):
        for title in ["Only 3%", "撤稿 3%"]:
            self.assertTrue(review([sample(1, "3%"), sample(2, title)], STOP)["alerts"])

    def test_untrusted(self):
        for bad in [dict(available="2026"), dict(url="https://user@example.org/"),
                    dict(summary="a"*4097), dict(source="\u202e"), dict(id=[]),
                    dict(observed=STOP), dict(available="2026-01-01T01:00:00")]:
            with self.assertRaises(ValueError):
                review([sample(1, "demo", **bad)], STOP)
        with self.assertRaises(ValueError):
            review([sample(1, "2%"), sample(1, "4%")], STOP)
        with self.assertRaises(ValueError):
            _unique([("title", "A"), ("title", "B")])

    def test_duration(self):
        a = sample(1, "prototype 9.5 hours")
        b = sample(2, "prototype 8 hours")
        delta, = review([a, b], STOP)["alerts"]
        self.assertEqual(delta["old_only"], ["9.5h"])
        self.assertEqual(delta["new_only"], ["8h"])

    def test_separate_clock_for_first_and_last(self):
        rows = [sample(1, "$1,234"), sample(2, "$1,234"), sample(3, "$890.11")]
        alert, = review(rows, STOP)["alerts"]
        self.assertEqual(alert["old_first_row"], 1)
        self.assertEqual(alert["witnesses"][0]["row"], 2)
        self.assertEqual(alert["old_only"], ["$1234"])
        self.assertEqual(alert["new_only"], ["$890.11"])
