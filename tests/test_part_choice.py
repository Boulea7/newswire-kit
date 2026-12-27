import unittest
from newswire.part_choice import narrow, unique


class Choice(unittest.TestCase):
    def test_shared_spec_is_not_a_package(self):
        result = narrow("i5-14600KF", {"spec_code":"SRN42", "stepping":"b0"})
        self.assertEqual(len(result["candidates"]), 3)
        self.assertIn("packaging", result["varying"])
        self.assertIsNone(result["part"])
        self.assertEqual(narrow("i5-14600KF", {"packaging":"tray"})["state"], "part_not_observed")
        self.assertEqual(len(narrow("i5-14600KF", {"packaging":"box"})["candidates"]), 2)

    def test_conflicting_package(self):
        result = narrow("i5-14600KF", {"part":"BXC8071514600KF", "packaging":"TRAY"})
        self.assertEqual(result["state"], "outside_table_or_conflict")
        self.assertEqual(result["candidates"], [])

    def test_same_capacity_timing_different_parts(self):
        seen = dict(total_gb="48", modules="2", mt_s="6000", latency="cl28")
        table = "Hera-48-6000-CL28"
        result = narrow(table, seen)
        self.assertIn("color", result["varying"])
        self.assertEqual(result["state"], "ambiguous")
        self.assertEqual(narrow(table,dict(seen, color="silver"))["state"], "part_not_observed")
        result = narrow(table, dict(seen, part="BL.9BWWR.663"))
        self.assertEqual(result["state"], "catalog_part_only")
        self.assertIsNone(result["sku"])
        self.assertIsNone(result["checkout_fen"])
        for change in [dict(color="silver"), dict(modules="1"), dict(part="BL9BWWR.663")]:
            payload = dict(seen, part="BL.9BWWR.663")
            payload.update(change)
            self.assertFalse(narrow(table, payload)["candidates"])

    def test_bad_inputs(self):
        for q in ({}, {"sku":"1"}, {"packaging":True}, {"part":" "}, {"part":"０"}, []):
            with self.assertRaises(ValueError):
                narrow("i5-14600KF", q)
        with self.assertRaises(ValueError):
            unique([("part","1"),("part","2")])
