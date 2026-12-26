import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from newswire.steam import compare, main, snapshot

T1 = "2025-02-01T12:00:00+08:00"
T2 = "2025-02-02T12:00:00+08:00"


def page(*tables, title="January 2025"):
    return (f"<h1>Steam Hardware &amp; Software Survey: {title}</h1>"
            f'<div id="sub_stats">{"".join(tables)}</div>').encode()


def table(title="ALL VIDEO CARDS", rows=(("Mock X", "1%", "2%", "+1%"),), months=("DEC", "JAN")):
    def cell(name, value, header=""):
        return f'<div class="substats_col_{name}{header}">{value}</div>'

    def values(old, new, delta, header=""):
        return (cell("month", old, header) + cell("month_last_pct", f"<strong>{new}</strong>", header)
                + cell("month_last_chg", delta))

    html = cell("left", title, " col_header") + values(*months, "&nbsp;", " col_header")
    for name, *data in rows:
        label = cell("left", f'<div><img src="unused"><span>{name}</span></div>')
        html += f'<div class="substats_row">{label}{values(*data)}</div>'
    return html


class SteamTests(unittest.TestCase):
    def test_scope_and_year(self):
        data = snapshot(page(table("OVERALL DISTRIBUTION OF CARDS"), table(),
                             table("DIRECTX 12 GPUS"), table("LINUX VIDEO CARDS"),
                             table("ALL VIDEO CARDS (Windows)"),
                             '<div data-platform="mac">' + table() + '</div>'), T1)
        self.assertEqual(set(data["tables"]), {"all", "linux", "windows", "mac"})
        self.assertEqual(len(data["ignored_sections"]), 2)
        self.assertEqual(data["tables"]["all"]["months"], ["2024-12", "2025-01"])
        self.assertEqual(data["observed"], "2025-02-01T04:00:00+00:00")

    def test_share_and_change(self):
        rows = [("Mock X", "0.30%", "0.20%", "−0.10%"),
                ("Mock X Ti", "-", "0.20%", "+0.20%"),
                ("Mock X Laptop GPU", "0.00%", "0.20%", "+0.20%"),
                ("Other", "1.00%", "1.22%", "+0.21%")]
        result = snapshot(page(table(rows=rows)), T1)["tables"]["all"]
        self.assertEqual(result["coverage"]["2024-12"],
                         dict(present=3, missing=1, zeros=1, sum_pct=1.3))
        cards = result["cards"]
        self.assertTrue(cards["Other"]["aggregate"])
        self.assertEqual(result["change_mismatches"], ["Other"])
        self.assertEqual(cards["Mock X"]["delta_pp"]["2025-01"], -0.1)
        self.assertIsNone(cards["Mock X Ti"]["delta_pp"]["2025-01"])
        self.assertEqual(cards["Mock X Laptop GPU"]["delta_pp"]["2025-01"], 0.2)

    def test_revision_and_missing(self):
        old = snapshot(page(table(), table("MAC VIDEO CARDS")), T1)
        new = snapshot(page(table(rows=[("Mock X", "-", "0.00%", "-"),
                                        ("Mock Y", "-", "1%", "-")])), T2)
        result = compare(old, new)["overlap"]
        self.assertEqual(list(result), ["all"])
        self.assertEqual(result["all"]["only_current"], ["Mock Y"])
        self.assertEqual(result["all"]["comparable_cells"], 1)
        self.assertEqual(result["all"]["revisions"], [
            dict(name="Mock X", month="2025-01", previous_pct=2, current_pct=0, revision_pp=-2)])
        self.assertIsNone(result["all"]["availability_changes"][0]["revision_pp"])
        with self.assertRaises(ValueError):
            compare(new, old)

    def test_rolling_window(self):
        first = snapshot(page(table()), T1)
        second = snapshot(page(table(months=("JAN", "FEB")), title="February 2025"), T2)
        result = compare(first, second)["overlap"]["all"]
        self.assertEqual(result["months"], ["2025-01"])
        self.assertEqual(result["revisions"][0]["revision_pp"], -1)
        later = snapshot(page(table(months=("FEB", "MAR")), title="March 2025"),
                         "2025-04-01T00:00:00Z")
        self.assertEqual(compare(first, later)["overlap"]["all"]["comparable_cells"], 0)

    def test_invalid(self):
        for html in [page(table("DIRECTX 12 GPUS")), page(table(), table()),
                     page(table("UNKNOWN VIDEO CARDS")), page(table(months=("NOV", "JAN"))),
                     page(table()).replace(b"1%</div>", b"125%</div>"),
                     page(table()).replace(b"substats_col_month_last_pct", b"other"),
                     page(table())[:-6], page(table(), title="January 2026"),
                     page(table(rows=[("X", "0%", "0%", "0%")] * 2))]:
            with self.subTest(html=html), self.assertRaises(ValueError):
                snapshot(html, T1)
        with self.assertRaises(ValueError):
            snapshot(page(table()), "2025-02-01T00:00:00")

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "survey.html"
            path.write_bytes(page(table()))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main([str(path), str(path), "--previous-at", T1, "--current-at", T2])
            self.assertEqual(json.loads(out.getvalue())["overlap"]["all"]["revisions"], [])


def overview(label="Windows, Mac and Linux", key="combined"):
    return page(f"""
        <a href="?platform={key}" style="display: none;">Choice</a>
        <span id="platform_pulldown"><img>{label}</span>
        <div id="cat3_stats_row"><div class="stats_col_left">Video Card Description</div></div>
        <div id="cat3_details">
          <div class="stats_data_row">
            <div class="stats_col_mid data_row"><div><span>Mock X</span></div></div>
            <div class="stats_col_right data_row">1.23%</div>
            <div class="stats_col_right2 data_row">+0.13%</div>
          </div>
        </div>""")


class OverviewTests(unittest.TestCase):
    def test_filters(self):
        for label, key, expected in [("Windows, Mac and Linux", "combined", "combined"),
                                     ("Linux Only", "linux", "linux"), ("Mac Only", "mac", "mac"),
                                     ("Windows Only", "pc", "windows")]:
            data = snapshot(overview(label, key), T1)
            card = data["tables"][expected]["cards"]["Mock X"]
            self.assertEqual(card["share_pct"], {"2025-01": 1.23})
            self.assertEqual(card["delta_pp"], {})
            self.assertEqual(card["reported_delta_pp"], 0.13)
        with self.assertRaises(ValueError):
            snapshot(overview("Mac Only", "pc"), T1)
        with self.assertRaises(ValueError):
            compare(snapshot(overview(), T1), snapshot(page(table()), T2))

    def test_separate_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            detail, main_page = Path(tmp) / "a", Path(tmp) / "b"
            detail.write_bytes(page(table()))
            main_page.write_bytes(overview())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main([str(detail), "--current-at", T1, "--overview", str(main_page), "--overview-at", T2])
            data = json.loads(out.getvalue())
            self.assertEqual(data["tables"]["all"]["cards"]["Mock X"]["share_pct"]["2025-01"], 2)
            self.assertNotEqual(data["source"], data["overview"]["source"])
            self.assertEqual(list(data["overview"]["tables"]), ["combined"])

    def test_adjacent_overview_captures(self):
        old = snapshot(overview().replace(b"January 2025", b"December 2024"), T1)
        new = snapshot(overview().replace(b"1.23%", b"0.23%"), T2)
        info = compare(old, new)["overlap"]["combined"]
        self.assertEqual(info["months"], [])
        self.assertEqual(info["monthly_delta_pp"], {"Mock X": -1})
        self.assertEqual(info["revisions"], [])
