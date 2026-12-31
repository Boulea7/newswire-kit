"""Offline, generated examples only."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import memory_tables as mt


def row(tag, values):
    return "<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in values) + "</tr>"


def page(url):
    parts = [f'<html lang="en"><title>{mt.TITLES[url]} Price Trends | TrendForce</title>',
             '<div class="price-last-update">Last Update 2040-02-01 22:00 (GMT+8)</div>']
    for key, (source, title, form, header) in mt.SCHEMAS.items():
        if source != url:
            continue
        if key in ("dram_contract", "flash_contract"):
            title += " (2H Dec)"
        if key == "pcc_oem_ssd_contract":
            title += " (4Q'39)"
        parts.append(f'<div class="price-content" id="{key}"><div class="price-title">{title}</div>')
        if header:
            clock = "2039-12-31 21:42" if key == "dram_spot" else "2039-12-18 10:00"
            parts.append(f'<div class="price-last-update">Last Update {clock} (GMT+8)</div>')
            columns = header.split("|")
            head = "<thead>" + row("th", columns) + "</thead>"
            items = ["Test 77Gb"]
            if key == "dram_spot":
                items.append("Test 77Gb eTT")
            if form in ("mixed", "module"):
                items = ["Test SO-DIMM"] + (items if form == "mixed" else [])
            body = ""
            for item in items:
                values = {"Item": item, "History": "", "Series": "Demo", "Capacity": "99 GB",
                          "Interface": "X", "Brand": "Example"}
                cells = [values.get(c, "&#9660; -2.31 %" if c.endswith("Change")
                                    else "1,002.00" if c.endswith("High")
                                    else "999.10" if c.endswith("Low") else "1001.234") for c in columns]
                body += row("td", cells)
        else:
            head, body = "", row("td", ["Test 55GB"])
        parts.append(f'<table class="price-table">{head}<tbody>{body}</tbody>'
                     '<tfoot><tr><td colspan="3">Updated on 1/1/2040</td></tr></tfoot></table></div>')
    return "".join(parts) + "</html>"


class TestMemoryTables(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.urls = [mt.FLASH, mt.REPORTS, mt.DRAM]
        self.source = {mt.FLASH: page(mt.FLASH), mt.DRAM: page(mt.DRAM), mt.REPORTS: "opaque"}
        self.available = "2040-01-01T00:01:00+08:00"
        self.cutoff = "2040-01-01T01:00:00+08:00"

    def seal(self, edit=None):
        files = {}

        def put(name, value):
            data = (value if isinstance(value, str) else json.dumps(value)).encode()
            (self.folder / name).write_bytes(data)
            files[name] = sha256(data).hexdigest()
            return files[name]

        put("intent.json", dict(kind="market", targets=self.urls, transport="python",
                                started_at="2039-12-31T15:59:00+00:00", cutoff=self.cutoff))
        receipts = []
        for i, url in enumerate([mt.HOST + "/robots.txt"] + self.urls):
            digest = put(f"{i-1}.html", self.source[url]) if i else put(mt.ROBOTS, "test")
            receipts.append(dict(start=f"2040-01-01T00:00:{i}0+08:00",
                                 end=f"2040-01-01T00:00:{i}2+08:00", url=url, status="ok",
                                 http=200, mime="text/html" if i else "text/plain", sha256=digest))
        if edit:
            edit(receipts[-1])
        put("requests.json", receipts)
        return put("integrity.json", dict(available=self.available, files=files))

    def test_index_and_detail(self):
        pin = self.seal()
        result = mt.inspect_capture(self.folder, pin)
        index = {t["id"]: t for t in result["tables"]}
        self.assertEqual(len(index), 15)
        self.assertEqual(sum(t["status"] == "no_quotes" for t in index.values()), 5)
        self.assertIsNone(index["lpddr_spot"]["updated"])
        self.assertNotIn("rows", index["dram_spot"])
        self.assertEqual(index["dram_spot"]["ett_count"], 1)
        self.assertEqual(index["dram_spot"]["status"], "within_age")
        self.assertEqual(index["dram_contract"]["status"], "stale")
        self.assertEqual(index["dram_contract"]["period"], "2H Dec")
        self.assertEqual(index["dram_contract"]["updated"], "2039-12-18T10:00:00+08:00")
        self.assertIsNone(result["currency"])
        self.assertIsNone(result["unit"])
        self.assertFalse(result["verified_retail"])
        for key, table in index.items():
            detail = mt.inspect_capture(self.folder, pin, table=key)["tables"]
            self.assertEqual(len(detail), 1)
            self.assertEqual(len(detail[0]["rows"]), table["count"])
        facts = mt.inspect_capture(self.folder, pin, table="dram_spot")["tables"][0]["rows"]
        self.assertEqual(facts[1]["grade"], "eTT")
        self.assertIsNone(facts[0]["grade"])
        self.assertEqual(facts[0]["daily_high"], "1002.00")
        self.assertEqual(facts[0]["session_change_pct"], "-2.31")
        mixed = mt.inspect_capture(self.folder, pin, table="dram_contract")["tables"][0]["rows"]
        self.assertEqual([x["form"] for x in mixed], ["module", "chip"])

    def test_age_and_cutoff(self):
        pin = self.seal()
        for opts in [dict(cutoff=self.available), dict(as_of="2039-12-31T16:00:59+00:00"),
                     dict(cutoff="2040-01-01T23:01:00"), dict(max_age_hours=0)]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                mt.inspect_capture(self.folder, pin, **opts)
        result = mt.inspect_capture(self.folder, pin, as_of="2040-01-02T00:00:00+08:00")
        self.assertEqual(result["tables"][0]["status"], "stale")
        self.cutoff = self.available
        with self.assertRaises(ValueError):
            mt.inspect_capture(self.folder, self.seal(), cutoff="2040-01-02T00:00:00+08:00")

    def test_receipts(self):
        for change in [dict(url=mt.FLASH), dict(sha256="a" * 64), dict(status="failed"),
                       dict(end=self.cutoff), dict(start="2039-12-31T23:59:00+08:00")]:
            pin = self.seal(lambda receipt: receipt.update(change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                mt.inspect_capture(self.folder, pin)

    def test_pin_and_hashes(self):
        pin = self.seal()
        with self.assertRaises(ValueError):
            mt.inspect_capture(self.folder, "0" * 64)
        for name in ("intent.json", "requests.json", "0.html", "1.html", "2.html", mt.ROBOTS):
            pin = self.seal()
            (self.folder / name).write_bytes(b"changed")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "SHA-256"):
                mt.inspect_capture(self.folder, pin)

    def test_page_required(self):
        self.urls.remove(mt.FLASH)
        with self.assertRaises(ValueError):
            mt.inspect_capture(self.folder, self.seal())

    def test_rejects_ambiguous_inputs_even_on_other_page(self):
        original = self.source[mt.DRAM]
        for old, new in [
                ('lang="en"', 'lang="it"'), ("DRAM Price Trends", "NAND Flash Price Trends"),
                ("dram_spot", "dram_contract"), ("Daily High", "Other"), ("<th>", '<th colspan="2">'),
                ("2039-12-31 21:42", "2040-01-01 00:02"), ("2H Dec", "2H Jan"),
                ("2039-12-31 21:42 (GMT+8)", "yesterday"), ("1,002.00", "1,02.00"),
                ("1001.234", "99999"), ("<td>999.10</td>", ""), ("999.10", "—"),
                ('<div class="price-last-update">Last Update 2039-12-31 21:42 (GMT+8)</div>', "")]:
            self.source[mt.DRAM] = original.replace(old, new, 1)
            self.assertNotEqual(original, self.source[mt.DRAM])
            with self.subTest(old=old), self.assertRaises(ValueError):
                mt.inspect_capture(self.folder, self.seal(), table="flash_spot")

    def test_uncertain_change(self):
        self.source[mt.DRAM] = self.source[mt.DRAM].replace("-2.31 %", "2.31 %")
        table = mt.inspect_capture(self.folder, self.seal(), table="dram_spot")["tables"][0]
        self.assertIsNone(table["rows"][0]["session_change_pct"])

    def test_cli(self):
        args = [str(self.folder), "--sha256", self.seal()]
        with redirect_stdout(StringIO()) as output:
            mt.main(args)
        self.assertNotIn("Test 77Gb", output.getvalue())
        with redirect_stdout(StringIO()) as output:
            mt.main(args + ["--json", "--table", "lpddr_spot"])
        self.assertEqual(json.loads(output.getvalue())["tables"][0]["rows"], [])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            mt.main(args[:-1] + ["bad"])
        self.assertEqual(error.exception.code, 2)

    def test_empty_price_table(self):
        source = self.source[mt.DRAM]
        start = source.index("<tbody>") + len("<tbody>")
        self.source[mt.DRAM] = source[:start] + source[source.index("</tbody>"):]
        with self.assertRaisesRegex(ValueError, "no quotes"):
            mt.inspect_capture(self.folder, self.seal())

    def test_duplicate_manifest_key(self):
        self.seal()
        path = self.folder / "integrity.json"
        modified = b'{"available":"invalid",' + path.read_bytes()[1:]
        path.write_bytes(modified)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            mt.inspect_capture(self.folder, sha256(modified).hexdigest())

    def test_quarter_and_catalog(self):
        self.source[mt.FLASH] = self.source[mt.FLASH].replace("4Q'39", "4Q'40")
        with self.assertRaisesRegex(ValueError, "quarter"):
            mt.inspect_capture(self.folder, self.seal())
        self.urls[1] = "https://example.invalid/"
        self.source[self.urls[1]] = "unrelated"
        with self.assertRaisesRegex(ValueError, "DRAM and NAND"):
            mt.inspect_capture(self.folder, self.seal())
