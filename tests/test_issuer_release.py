"""Synthetic local issuer snapshots only."""

import hashlib
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from newswire.issuer_release import main, replay

CUTOFF = "2025-02-01T17:00:00+08:00"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sha = self.pdf(b"one")
        self.cn = dict(
            source="cninfo", id="41", company="000001", notice_number="2025-001", http=200,
            observed_at="2025-02-01T08:36:00Z", available_at="2025-02-01T08:40:00Z",
            signed_on="2025-02-01", pdf_sha256=self.sha,
            response={"announcement": dict(announcementId="41", secCode="000001",
                                           announcementTime=1738425600000, storageTime=1738398600000)})
        self.em = dict(
            source="eastmoney", id="AN81", company="000001", http=200,
            observed_at="2025-02-01T16:41:00+08:00", available_at="2025-02-01T16:42:00+08:00",
            pdf_sha256=self.sha,
            response={"data": {"list": [dict(art_code="AN19"), dict(
                art_code="AN81", codes=[{"stock_code": "000001"}],
                notice_date="2025-02-02 00:00:00", display_time="2025-02-01 16:32:01:023")]}})

    def pdf(self, payload):
        body = b"%PDF-1.4\n" + payload + b"\n%%EOF"
        digest = hashlib.sha256(body).hexdigest()
        (self.root / (digest + ".pdf")).write_bytes(body)
        return digest

    def run_rows(self, *rows):
        return replay(rows, self.root, CUTOFF)

    def test_one_chain_keeps_clocks_distinct(self):
        report = self.run_rows(self.em, self.cn)
        self.assertEqual(report["failures"], [])
        chain, = report["chains"]
        self.assertIsNone(chain["published_at"])
        self.assertEqual(chain["issues"], [])
        cn, em = chain["observations"]
        self.assertEqual(cn["id"], "41")
        self.assertEqual(em["id"], "AN81")
        self.assertEqual(cn["company"], "000001")
        self.assertEqual(cn["signed_on"], "2025-02-01")
        self.assertEqual(cn["notice_date"], "2025-02-02")
        self.assertEqual(cn["stored_at"], "2025-02-01T16:30:00+08:00")
        self.assertEqual(em["displayed_at"], "2025-02-01T16:32:01.023000+08:00")
        self.assertIsNone(em["stored_at"])
        self.assertIsNone(cn["displayed_at"])
        self.assertEqual(em["observed_at"], "2025-02-01T08:41:00+00:00")

    def test_other_page_shapes_and_missing_clocks(self):
        cn_item = self.cn["response"]["announcement"]
        self.cn["response"] = {"classifiedAnnouncements": [[cn_item]]}
        self.em["response"] = {"data": {"art_code": "AN81", "security": [{"stock": "000001"}],
                                       "eitime": "2025-02-01 16:30:01"}}
        chain, = self.run_rows(self.cn, self.em)["chains"]
        self.assertEqual(chain["observations"][1]["warnings"],
                         ["missing_notice_date", "missing_platform_clock"])
        self.cn["response"] = {"announcements": [cn_item]}
        self.assertEqual(len(self.run_rows(self.cn)["chains"]), 1)
        self.cn["response"]["announcements"].append(cn_item)
        self.assertEqual(self.run_rows(self.cn)["failures"][0]["reason"], "missing_or_ambiguous_id")

    def test_cutoff_excludes_late_corroboration_and_conflicts_before_reading_pdf(self):
        self.em.update(available_at="2025-02-01T09:00:00Z", pdf_sha256="a" * 64)
        report = self.run_rows(self.cn, self.em)
        self.assertEqual(report["failures"], [{"record": 2, "reason": "at_or_after_cutoff"}])
        self.assertEqual(report["chains"], self.run_rows(self.cn)["chains"])
        self.assertNotIn("AN81", json.dumps(report))

    def test_identity_and_attachment_errors(self):
        cases = [
            (dict(company="999999"), "company_mismatch"),
            (dict(id="42"), "missing_or_ambiguous_id"),
            (dict(pdf_sha256="../x"), "missing_or_invalid_digest"),
            (dict(pdf_sha256="a" * 64), "missing_local_pdf"),
            (dict(signed_on="2025-02-29"), "invalid_date"),
            (dict(observed_at=None), "missing_witness_clock"),
            (dict(available_at="2025-02-01T08:35:00Z"), "availability_before_observation"),
        ]
        report = self.run_rows(*(dict(self.cn, **override) for override, _ in cases))
        self.assertFalse(report["chains"])
        self.assertEqual([r["reason"] for r in report["failures"]], [reason for _, reason in cases])
        (self.root / (self.sha + ".pdf")).write_bytes(b"%PDF-changed")
        self.assertEqual(self.run_rows(self.cn)["failures"][0]["reason"], "pdf_hash_mismatch")

    def test_revisions_do_not_overwrite_and_number_is_company_scoped(self):
        other = dict(self.em, pdf_sha256=self.pdf(b"two"), notice_number="2025-001")
        chains = self.run_rows(self.cn, other)["chains"]
        self.assertEqual(len(chains), 2)
        for chain in chains:
            self.assertEqual(chain["issues"], ["multiple_pdfs_for_identifier"])
        other["company"] = other["response"]["data"]["list"][1]["codes"][0]["stock_code"] = "000002"
        self.assertFalse(any(c["issues"] for c in self.run_rows(self.cn, other)["chains"]))
        other.update(pdf_sha256=self.sha, notice_number="2025-002")
        chain, = self.run_rows(self.cn, other)["chains"]
        self.assertEqual(chain["issues"], ["conflicting_company", "conflicting_notice_number"])

    def test_http_failures_and_bad_dates(self):
        self.em["response"]["data"]["list"][1]["display_time"] = "2025-02-01"
        self.cn["response"]["announcement"]["storageTime"] = 1738398600
        report = self.run_rows({"http": 401}, {"http": 403}, {"http": 429}, self.cn, self.em)
        self.assertEqual([r["reason"] for r in report["failures"]],
                         ["http_401", "http_403", "http_429", "invalid_epoch_ms",
                          "invalid_display_time"])
        with self.assertRaises(ValueError):
            replay([], self.root, "2025-01-01")

    def test_ambiguous_companies_and_containers(self):
        self.cn["response"]["announcements"] = [self.cn["response"]["announcement"]]
        self.em["response"]["data"]["list"][1]["codes"].append({"stock_code": "000002"})
        report = self.run_rows(self.cn, self.em)
        self.assertEqual([f["reason"] for f in report["failures"]],
                         ["missing_or_ambiguous_container", "ambiguous_company"])

    def test_conflicting_dates_and_late_display_are_never_publication(self):
        em = self.em["response"]["data"]["list"][1]
        em.update(display_time="2025-02-01 16:55:00", notice_date="2025-02-03")
        self.em.update(signed_on="2025-02-02", published_at="2025-02-01T11:10:00Z")
        chain, = self.run_rows(self.cn, self.em)["chains"]
        self.assertEqual(chain["issues"], ["conflicting_notice_date", "conflicting_signed_on"])
        self.assertEqual(chain["observations"][1]["warnings"], ["platform_clock_after_observation"])
        self.assertIsNone(chain["published_at"])

    def test_multiple_files_for_same_platform_id(self):
        replacement = dict(self.cn, pdf_sha256=self.pdf(b"replacement"), notice_number=None)
        chains = self.run_rows(self.cn, replacement)["chains"]
        self.assertEqual(len(chains), 2)
        self.assertTrue(all(c["issues"] == ["multiple_pdfs_for_identifier"] for c in chains))

    @patch("socket.socket", side_effect=AssertionError("network call"))
    def test_cli_and_duplicate_json_keys(self, _socket):
        manifest = self.root / "example.ndjson"
        manifest.write_text(json.dumps(self.cn) + "\n" + json.dumps(self.em), encoding="utf8")
        args = [str(manifest), "--pdf-dir", str(self.root), "--cutoff", CUTOFF]
        with redirect_stdout(StringIO()) as result:
            main(args)
        self.assertEqual(json.loads(result.getvalue()), self.run_rows(self.cn, self.em))
        manifest.write_text('{"source":"a","source":"b"}', encoding="utf8")
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            main(args)
