from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from newswire import scheduled_prices as s


def entry(name, value, free="Not available"):
    lines = ["<tr>"]
    for item in (name, free, value):
        lines += ["<td>", item, "</td>"]
    return "\n".join(lines+["</tr>"])


def table(model="gemini-example", extra="", offer=None, tier="Standard"):
    if offer is None:
        offer = "$2.75 through November 30, 2024.\n$1.50 starting December 1, 2024."
    return "\n".join([
        "## Gemini Example {#"+model+"}", "*[`"+model+"`](/docs/models/"+model+")*",
        tier, "<table>", "<thead>", entry("Feature", "Paid Tier, per 1M tokens in USD", "Free Tier"),
        "</thead>", "<tbody>", entry("Input price", offer), extra,
        "</tbody>", "</table>"
    ])


def parse(doc):
    raw = doc.encode("utf-8")
    with TemporaryDirectory() as root:
        path = Path(root)/"sample.md"
        path.write_bytes(raw)
        return s.verify(path, sha256(raw).hexdigest())


class Schedule(unittest.TestCase):
    def test_dated_pairs_and_precision(self):
        rows, notes = parse(table())
        self.assertEqual(notes, [])
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["tier"], "Standard")
        self.assertEqual(r["metric"], "input")
        self.assertEqual((r["usd_before"], r["usd_after"]), ("2.75", "1.50"))
        self.assertEqual((r["prior_through"], r["starting"]), ("2024-11-30", "2024-12-01"))
        self.assertTrue(table().splitlines()[r["lines"][0]-1].startswith("$2.75"))

    def test_other_models_tiers_and_notes(self):
        doc = "\n".join(["> Starting August 1, 2024, the rule changes.", table(), table(tier="Batch"),
                         table("gemini-other")])
        data = parse(doc)
        out = s.summary(data, "local")
        self.assertEqual(out["model_rows"], {"gemini-example": 2, "gemini-other": 1})
        self.assertEqual(out["other_notice_lines"], [1])
        self.assertIsNone(out["publication_time"])
        self.assertFalse(out["bill_verified"])
        self.assertNotIn("schedule", out)
        selected = s.summary(data, "local", "gemini-example", "Batch", "2024-12-01")
        self.assertEqual(len(selected["schedule"]), 1)
        for model, tier, day in ((None, "Standard", None), ("other", None, None),
                                 ("gemini-example", "Flex", None), (None, None, "2024-11-30")):
            with self.assertRaises(ValueError):
                s.summary(data, "local", model, tier, day)

    def test_cache_storage_and_audio_equivalents_kept_separate(self):
        cache = entry("Context caching price",
                      "$0.5 through November 30, 2024.\n$0.75 starting December 1, 2024.\n"
                      "$0.25 / 1,000,000 tokens per hour (storage price) through November 30, 2024.\n"
                      "$0.65 / 1,000,000 tokens per hour (storage price) starting December 1, 2024.")
        audio = entry("Output price",
                      "$8.00 (audio) through November 30, 2024.\n$10.00 (audio) starting December 1, 2024.\n"
                      "Equivalent to $0.002 per 10s audio through November 30, 2024.\n"
                      "Equivalent to $0.0025 per 10s audio starting December 1, 2024.")
        d = parse(table(extra=cache+"\n"+audio))
        self.assertEqual([r["metric"] for r in d[0]], ["input", "cache", "cache_1m_hour",
                                                       "audio_output", "audio_equivalent_10s"])
        self.assertEqual(s.summary(d, "local")["audio_equivalents"], 1)

    def test_bad_date_order_and_numeric_shape(self):
        for replacement in ("December 2", "November 30", "February 30", "Foo 12"):
            with self.subTest(value=replacement), self.assertRaises(ValueError):
                parse(table().replace("December 1", replacement))
        for replacement in ("$-1", "1,250", "$1e3", "USD 1", "$1.25 (text)", "$1 limited", "$1 — $3"):
            with self.subTest(value=replacement), self.assertRaises(ValueError):
                parse(table().replace("$1.50", replacement))

    def test_layout_changes_malformed_and_stale_owner(self):
        doc = table()
        for bad in [doc+"\n"+doc, doc.replace("per 1M", "per 1K"),
                    doc.replace("Standard", "Unknown"), doc.replace("$1.50", "$1.50 (audio)"),
                    doc.replace("Free Tier", "Tier"), doc.replace("Input price", "Price"),
                    doc.replace("models/gemini-example", "models/gemini-other"),
                    doc.replace("Standard", "## Other heading\nStandard"),
                    doc.replace("</tr>", ""), doc.replace("2024.", "2024. Limited offer"),
                    doc.replace("2024.\n$1", "2024.\n</td>\n<td>\n$1"),
                    doc.replace("starting", "through"), "text", "<!--"+doc+"-->",
                    "```\n"+doc+"\n```", doc+"\n$6 starting March 3, 2024."]:
            with self.subTest(key=sha256(bad.encode()).hexdigest()), self.assertRaises(ValueError):
                parse(bad)

    def test_do_not_ignore_unparsed_changes_or_truncated_tables(self):
        for offer in ("$3 until November 30, 2024.\n$4 effective December 1, 2024.",
                      "$2 through Nov. 30, 2024.\n$1 from Dec. 1, 2024.",
                      "2024-11-30: $3.00\n2024-12-01: $4.00"):
            with self.subTest(offer=offer), self.assertRaises(ValueError):
                parse(table(extra=entry("Output price", offer)))
        for suffix in ("<table>\n<thead>", "$0.1 until Jan 1, 2027", "From January 1, 2027: $12.00"):
            with self.assertRaises(ValueError):
                parse(table()+"\n"+suffix)

    def test_conflicting_open_intervals(self):
        later = "$1.50 through December 31, 2024.\n$1.99 starting January 1, 2025."
        with self.assertRaises(ValueError):
            parse(table(extra=entry("Input price", later)))

    def test_decimal_directions_omit_audio_equivalents(self):
        unchanged = "$2.70 through November 30, 2024.\n$2.700 starting December 1, 2024."
        price = ("$4 (audio) through November 30, 2024.\n$7 (audio) starting December 1, 2024.\n"
                 "Equivalent to $0.001 per 10s audio through November 30, 2024.\n"
                 "Equivalent to $0.00175 per 10s audio starting December 1, 2024.")
        data = parse(table(extra=entry("Output price", price))+"\n"+table(offer=unchanged, tier="Batch"))
        report = s.summary(data, "local")
        self.assertEqual(report["direct_rates"], {"higher": 1, "lower": 1, "same": 1})
        self.assertEqual(report["rows"], 4)
        self.assertEqual(report["audio_equivalents"], 1)

    def test_invalid_file_or_pin(self):
        with TemporaryDirectory() as root:
            path = Path(root)/"demo"
            path.write_text(table())
            with self.assertRaises(ValueError):
                s.verify(path, "0"*64)
            link = Path(root)/"alias"
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                s.verify(link, sha256(path.read_bytes()).hexdigest())
