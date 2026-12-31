import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock

from newswire import archive_months as month

UTC = timezone.utc
A = datetime(2026, 12, 29, 18, tzinfo=UTC)
B = datetime(2026, 12, 31, 16, tzinfo=UTC)


class CalendarTest(unittest.TestCase):
    def test_at_local_midnight(self):
        self.assertEqual([x.key for x in month.plan("benchlife", A, B)], ["2026-12"])
        self.assertEqual([x.key for x in month.plan("pcwatch", A, B)], ["2027-01", "2026-12"])
        self.assertEqual([x.key for x in month.plan("computerbase", A, B)], ["2026-12"])
        self.assertEqual(month.plan("benchlife", A, B)[0].first_day, "2026-12-30")
        self.assertEqual(month.plan("akiba", A, B)[0].last_day, "2027-01-01")
        self.assertEqual(month.plan("benchlife", A, B + timedelta(microseconds=1))[0].key, "2027-01")

    def test_three_months_and_leap_year(self):
        a = datetime(2024, 1, 31, 5, tzinfo=UTC)
        rows = month.plan("pcwatch", a, a + timedelta(days=31))
        self.assertEqual([r.key for r in rows], ["2024-03", "2024-02", "2024-01"])
        self.assertEqual(rows[1].last_day, "2024-02-29")

    def test_month_404_does_not_erase_december(self):
        visit = Mock(side_effect=[404, 200])
        rows = month.inspect("pcwatch", A, B, visit)
        self.assertEqual(visit.call_count, 2)
        self.assertEqual([x["state"] for x in rows], ["index_missing", "received"])
        self.assertTrue(rows[1]["url"].endswith("index202612.html"))

    def test_never_skip_a_hold(self):
        for status in [206, 301, 401, 403, 412, 429, 500, 503]:
            visit = Mock(return_value=status)
            rows = month.inspect("akiba", A, B, visit)
            self.assertEqual(visit.call_count, 1)
            self.assertEqual([(x["http"], x["state"]) for x in rows],
                             [(status, "stop"), (None, "held")])

    def test_failures_do_not_continue(self):
        for value in [None, 200.0, True, -1, 600, "404"]:
            with self.assertRaises(ValueError):
                month.inspect("pcwatch", A, B, lambda _: value)
        visit = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            month.inspect("pcwatch", A, B, visit)
        self.assertEqual(visit.call_count, 1)

    def test_bad_window(self):
        for a, b in [(A, A), (B, A), (A.replace(tzinfo=None), B), (A, A + timedelta(days=32))]:
            with self.assertRaises(ValueError):
                month.plan("akiba", a, b)
        with self.assertRaises(ValueError):
            month.plan("other", A, B)

    def test_list_dates_keep_year(self):
        today = date(2027, 1, 1)
        for token in ["2026-12-29", "12-29"]:
            self.assertEqual(month.section_date(token, today), date(2026, 12, 29))
        self.assertEqual(month.section_date("2024-12-29", today), date(2024, 12, 29))
        self.assertEqual(month.section_date("01-01", today), today)
        for token in ["2028-01-01", "12-32", "00-10", "22-12-29", "2026-02-29", "12/30", ""]:
            with self.assertRaises(ValueError):
                month.section_date(token, today)

    def test_cli(self):
        opts = ["pcwatch", "--since", A.isoformat(), "--until", B.isoformat()]
        out = io.StringIO()
        with redirect_stdout(out):
            month.main(opts + ["--responses", "404,200"])
        result = json.loads(out.getvalue())
        self.assertIs(result["simulation"], True)
        self.assertEqual(result["checks"][1]["state"], "received")
        for responses in ["403,200", "404", "0", " 200", "404,404,404"]:
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                month.main(opts + ["--responses", responses])
