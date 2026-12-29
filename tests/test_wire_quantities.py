"""Offline examples for locating quantities, independent of claim verification."""
import unittest

from newswire.measure_review import compare, measures


class Quantities(unittest.TestCase):
    def test_explicit_configurations_and_rates(self):
        self.assertEqual(list(measures("16GB+512GB，8GB/16GB可选")), ["16GB", "512GB", "8GB"])
        self.assertEqual(list(measures("８ＧＢ ／ １６ＧＢ＋１ＴＢ")), ["8GB", "16GB", "1TB"])
        self.assertEqual(list(measures("8GB/s/12GB/s和16Gb/s")), ["8GB/s", "12GB/s", "16Gb/s"])
        self.assertEqual(list(measures("16GB +3% −4.2% +32GB")), ["16GB", "+3%", "-4.2%", "+32GB"])
        self.assertFalse(measures("AX200X3D A16GB+512GB PCIe x16 3840 × 2160 8GB/sec"))

    def test_localized_and_quoted_notes(self):
        source = [dict(start=24, end=96, text="Mit 1,234 GB/s und 9,6 GBit/s.")]
        for note in (source[0]["text"], "读取 1.234 GB/s，传输 9.6 Gb/s"):
            with self.subTest(note=note):
                result = compare(note, source, comma_decimal=True)
                self.assertEqual(result["not_located"], [])
                self.assertEqual(result["number_warnings"], [])
                self.assertEqual(result["locations"], [
                    dict(start=24, end=96, values=["1.234GB/s", "9.6Gb/s"])])
        grouped = [dict(start=24, end=96, text="1.234,56 GB/s")]
        result = compare("读取 1,234.56 GB/s", grouped, comma_decimal=True)
        self.assertEqual(result["locations"], [dict(start=24, end=96, values=["1234.56GB/s"])])

    def test_unresolved_grouping_retains_original_spelling(self):
        source = [dict(start=14, end=88, text="1234 GB/s und 3.000 Bit")]
        result = compare("㍿：１，２３４\u00a0ＧＢ／ｓ", source, comma_decimal=True)
        self.assertFalse(result["has_numeric_overlap"])
        self.assertEqual(result["not_located"], [])
        self.assertEqual(result["number_warnings"], [
            dict(source="passage", start=14, end=88, raw="3.000 Bit", reason="ambiguous_number_format"),
            dict(source="note", raw="１，２３４\u00a0ＧＢ／ｓ", reason="ambiguous_number_format")])

    def test_both_interpretations_in_source_require_review(self):
        source = [dict(start=4, end=50, text="1,234 GB/s und 1234 GB/s")]
        result = compare("1,234 GB/s", source, comma_decimal=True)
        self.assertEqual(result["locations"], [])
        self.assertEqual(result["number_warnings"], [
            dict(source="note", raw="1,234 GB/s", reason="ambiguous_number_format")])

    def test_every_matching_paragraph_even_when_labels_reversed(self):
        source = [dict(start=10, end=30, text="输入4倍，生成1.6倍。"),
                  dict(start=40, end=60, text="生成1.6倍，另有25%优惠。"),
                  dict(start=70, end=90, text="功率150W。")]
        result = compare("输入1.6倍，生成4倍。", source)
        self.assertTrue(result["has_numeric_overlap"])
        self.assertEqual(result["review"], [])
        self.assertEqual(result["locations"], [
            dict(start=10, end=30, values=["4倍", "1.6倍"]),
            dict(start=40, end=60, values=["1.6倍"])])
