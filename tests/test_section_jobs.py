"""Offline section planning, round trips and rejected inputs."""

import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from newswire import field_origin, industry_reports
from newswire.ledger import compact
from newswire.section_jobs import main, prepare, verify

DATE = "2026-01-01T00:00:00+08:00"
CUT = "2026-01-02T00:00:00+08:00"
ARTICLE = {"title": "试产", "url": "https://factory.example/trial", "times": {"published": DATE},
           "paragraphs": ["  首段  "] + ["示例"] * 21 + ["只限测试。"]}
PLAN = [[1, 7, 13, 19]]


def report():
    row = {"title": "Market", "url": "https://factory.example/report", "published": DATE,
           "received": CUT, "late": True, "lane": "tracking"}
    html = "".join(f"<h2>{name}</h2>\n<p>Example product is in limited trial.</p>"
                   for name in ("Parts", "Parts", "Memory", "Parts"))
    return row | {"cards": industry_reports.sections("skhynix", row, html)}


def read_job(job):
    doc, = json.loads(job["messages"][1]["content"])["documents"]
    return doc


def replies(jobs):
    return [{"batch": job["batch"],
             "items": [{"id": read_job(job)["id"], "core": [1], "mechanism": [], "limit": []}]}
            for job in jobs]


class SectionJobs(unittest.TestCase):
    @patch("socket.socket", side_effect=AssertionError("network"))
    def test_verbatim_round_trip(self, _):
        jobs = prepare(ARTICLE, starts=PLAN)
        self.assertEqual(len(jobs), 4)
        self.assertEqual(len({read_job(job)["id"] for job in jobs}), 4)
        self.assertNotIn(DATE, compact(jobs))
        self.assertNotIn("factory.example", compact(jobs))
        for job in jobs:
            self.assertIn("禁止使用工具", job["messages"][0]["content"])
            texts = read_job(job)["paragraphs"]
            self.assertEqual([p["n"] for p in texts], list(range(1, len(texts) + 1)))
        answers = replies(jobs)
        answers[-1]["items"][0].update(core=[2], mechanism=[1], limit=[5])
        packet = verify(ARTICLE, jobs, answers, starts=PLAN)
        self.assertTrue(packet["review_only"])
        doc, = packet["documents"]
        self.assertEqual(doc["metadata"]["published"], DATE)
        self.assertEqual(doc["url"], ARTICLE["url"])
        full = [p for s in doc["sections"] for p in s["context"]]
        self.assertEqual([p["text"] for p in full], ARTICLE["paragraphs"])
        self.assertEqual([p["n"] for p in full], list(range(1, 24)))
        for p in full:
            self.assertEqual(p["sha256"], hashlib.sha256(p["text"].encode()).hexdigest())
        self.assertEqual(doc["sections"][-1]["selection"],
                         {"core": [20], "mechanism": [19], "limit": [23]})
        self.assertEqual(doc["sections"][-1]["unselected"], [21, 22])
        selected = [1, 7, 13, 19, 20, 23]
        self.assertEqual([p["n"] for p in doc["paragraphs"]], selected)
        self.assertEqual(doc["missing_context"], [n for n in range(1, 24) if n not in selected])

    def test_contiguous_runs_and_report_metadata(self):
        row = report()
        source = {"reports": [row], "cutoff": CUT, "view": "history", "open_window": True}
        jobs = prepare(source)
        self.assertEqual([len(read_job(j)["paragraphs"]) for j in jobs], [2, 1, 1])
        doc, = verify(source, jobs, replies(jobs))["documents"]
        self.assertTrue(doc["metadata"]["late"])
        self.assertTrue(doc["metadata"]["open_window"])
        self.assertEqual(doc["metadata"]["received"], CUT)
        self.assertEqual(doc["metadata"]["view"], "history")
        self.assertEqual(doc["metadata"]["cutoff"], CUT)
        self.assertEqual(doc["sections"][0]["context"][1]["card_id"], row["cards"][1]["id"])
        self.assertEqual(doc["sections"][2]["context"][0]["line"], row["cards"][3]["line"])
        with self.assertRaises(ValueError):
            prepare(source, starts=[[1, 4]])
        with self.assertRaises(ValueError):
            prepare(source | {"reports": [row | {"cutoff": DATE}]})
        for cards in ([], row["cards"][1:], row["cards"][::-1], row["cards"] * 2,
                      row["cards"][:1] + row["cards"][2:], [row["cards"][0] | {"text": "changed"}]):
            with self.assertRaises(ValueError):
                prepare(row | {"cards": cards})

    def test_invalid_starts_and_articles(self):
        for points in (None, [], [[]], [[2]], [[1, 1]], [[1, 4, 2]], [[0]], [[1, 24]], [[True]],
                       [[1, 2.0]], [[1, "2"]], [1], [[1], [1]], {"1": [1]}):
            with self.subTest(points=points), self.assertRaises(ValueError):
                prepare(ARTICLE, starts=points)
        for change in ({"paragraphs": ["a", " ", "b"]}, {"paragraphs": ["https://fake.example"]},
                       {"title": "www.example.org"}, {"published": CUT}, {"body_sha256": "bad"},
                       {"times": {"published": 1}}, {"times": None}, {"cutoff": ""},
                       {"http_status": 403}):
            with self.assertRaises(ValueError):
                prepare(ARTICLE | change, starts=[[1]])
        with self.assertRaises(ValueError):
            prepare([ARTICLE, ARTICLE], starts=PLAN * 2)
        with self.assertRaises(ValueError):
            prepare(ARTICLE, starts=PLAN, max_bytes=100)
        origin = field_origin.review(ARTICLE, CUT, whole=True)
        prepare(origin, starts=PLAN)
        with self.assertRaises(ValueError):
            prepare(origin | {"focus": origin["focus"][:-1]}, starts=PLAN)

    def test_no_cross_document_or_cross_batch_reuse(self):
        other = ARTICLE | {"url": "https://factory.example/other"}
        source = [ARTICLE, other]
        plan = PLAN * 2
        jobs = prepare(source, starts=plan)
        answers = replies(jobs)
        packet = verify(source, jobs, answers, starts=plan)
        self.assertEqual(len(packet["documents"]), 2)
        self.assertEqual(len({read_job(job)["id"] for job in jobs}), 8)
        for bad in (source[::-1], [ARTICLE, other | {"available_at": CUT}],
                    [ARTICLE, other | {"paragraphs": other["paragraphs"][:-1]}]):
            with self.assertRaises(ValueError):
                verify(bad, jobs, answers, starts=plan)
        with self.assertRaises(ValueError):
            verify(source, jobs, answers, starts=PLAN + [[1, 7, 14, 19]])
        for j, a in ((jobs[::-1], answers[::-1]), (jobs, answers[4:] + answers[:4]),
                     (jobs[:-1], answers[:-1]), (jobs, answers[1:]), (jobs * 2, answers * 2),
                     (jobs, [answers[0]] * 8), (jobs, []), (None, None)):
            with self.assertRaises(ValueError):
                verify(source, j, a, starts=plan)
        bad = deepcopy(jobs)
        bad[0]["messages"][0]["content"] += " "
        with self.assertRaises(ValueError):
            verify(source, bad, answers, starts=plan)
        for change in ({"id": read_job(jobs[4])["id"]}, {"url": ARTICLE["url"]}, {"summary": "猜测"},
                       {"core": [7]}, {"core": [1, 1]}, {"core": [True]}, {"core": []}, {"limit": [1]}):
            bad = deepcopy(answers)
            bad[0]["items"][0].update(change)
            with self.assertRaises(ValueError):
                verify(source, jobs, bad, starts=plan)

    def test_cli_mixed_and_duplicate_keys(self):
        with TemporaryDirectory() as tmp:
            src, starts, jobs, answers = (Path(tmp) / n for n in ("src", "starts", "jobs", "answers"))
            src.write_text(compact([report(), ARTICLE]))
            starts.write_text(compact([None, *PLAN]))
            opts = ["--starts", str(starts)]
            with redirect_stdout(io.StringIO()) as out:
                main(["prepare", str(src), *opts])
            jobs.write_text(out.getvalue())
            answers.write_text(compact(replies(json.loads(jobs.read_text()))))
            args = ["verify", str(src), str(jobs), str(answers), *opts]
            with redirect_stdout(io.StringIO()) as out:
                main(args)
            self.assertEqual([d["count"] for d in json.loads(out.getvalue())["documents"]], [4, 23])
            answers.write_text(answers.read_text().replace('"core":', '"core":[], "core":'))
            with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(SystemExit):
                    main(args)
            self.assertEqual(out.getvalue(), "")
