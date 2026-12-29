"""Check that missing, repeated and incomparable readings stay distinct offline."""
import json
import unittest

from newswire import market_quotes as mq


def book(n=10, flat=9, day=28):
    rows = []
    at = f"2026-12-{day}"
    for i in range(n):
        start = 100000 + i
        series = [{"fen": start + step, "day": f"2026-12-{d}", "window": 7}
                  for d, step in [(27, 0), (28, int(i >= flat)), (29, 2)] if d <= day]
        rows.append(dict(name=f"model-{i}", used=series,
                         on_day={"used": mq.compare(series, at), "new": {"status": "missing"}}))
    return dict(rows=rows, day=at, source=mq.INDEX, cutoff="2026-12-29T16:00:00+08:00", held=[])


class Repeat(unittest.TestCase):
    def test_threshold_and_inclusive_minimum(self):
        for size, equal, flag in [(12, 10, False), (12, 11, True), (9, 9, False),
                                  (10, 9, True), (10, 8, False), (20, 18, True)]:
            with self.subTest(size=size, equal=equal):
                data = book(size, equal)
                before = json.dumps(data)
                report = mq.coverage(data)
                self.assertFalse(report["daily"][0]["check_repeat"])
                last = report["daily"][-1]
                self.assertEqual((last["pairs"], last["unchanged"]), (size, equal))
                self.assertIs(last["check_repeat"], flag)
                shown = mq.digest(data)
                self.assertEqual(len(shown["cards"]), size)
                self.assertEqual(json.dumps(data), before)
                self.assertEqual(shown["cards"][0][-2:], [None, "check_repeat"] if flag else [0, "pair"])
                self.assertEqual(shown["cards"][-1][-2:],
                                 [None, "check_repeat"] if flag else [int(equal < size), "pair"])

    def test_daily_counts_do_not_combine_windows_or_series(self):
        data = book(18, 18)
        for i, row in enumerate(data["rows"]):
            if i < 9:
                for entry in row["used"]:
                    entry["window"] = 30
                row["on_day"]["used"] = mq.compare(row["used"], data["day"])
            row["new"] = [dict(entry, window=None) for entry in row["used"]]
            row["on_day"]["new"] = mq.compare(row["new"], data["day"])
        d = mq.digest(data)
        self.assertEqual([r["series"] for r in d["check_repeat"]], ["new"])
        self.assertEqual({x[5] for x in d["cards"] if x[1] == "used"}, {"pair"})
        self.assertEqual({x[5] for x in d["cards"] if x[1] == "new"}, {"check_repeat"})

    def test_change_requires_trust_in_both_endpoints(self):
        view = book(day=29)
        d = mq.digest(view)
        self.assertEqual(d["check_repeat"][0]["day"], "2026-12-28")
        self.assertTrue(all(line[-2:] == [None, "check_repeat"] for line in d["cards"]))
        self.assertEqual(view["rows"][0]["on_day"]["used"]["delta_fen"], 2)

    def test_missing_and_unsupported(self):
        data = book(day=29)
        for i, row in enumerate(data["rows"]):
            row["used"].pop()
            if i == 0:
                row["used"].pop()
            row["on_day"]["used"] = mq.compare(row["used"], data["day"])
        out = mq.digest(data)
        self.assertEqual(out["cards"], [])
        self.assertEqual(out["check_repeat"], [])
        self.assertEqual(out["latest"]["used"], dict(in_history=10, on_day=0, last="2026-12-28"))
        self.assertEqual(out["latest"]["new"], dict(in_history=0, on_day=0, last=None))

    def test_switch_and_gap(self):
        data = book(12, 12, 29)
        for i, row in enumerate(data["rows"]):
            if i < 2:
                row["used"][-1]["window"] = 30
            if i < 5:
                row["used"].pop(1)
            row["on_day"]["used"] = mq.compare(row["used"], data["day"])
        self.assertEqual(sum(r["pairs"] for r in mq.coverage(data)["daily"] if r["day"] == data["day"]), 7)
        self.assertFalse(mq.digest(data)["check_repeat"])

    def test_empty_after_cutoff(self):
        data = book(0)
        d = mq.digest(data)
        self.assertEqual(d["cards"], [])
        self.assertFalse(d["check_repeat"])
        self.assertFalse(mq.coverage(data)["daily"])
        self.assertEqual(d["latest"]["used"]["in_history"], 0)
