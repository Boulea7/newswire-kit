from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import author_capture as hub, fetch, files, hub_history as history, quote_http

STOP = "2026-01-03T08:00:00+08:00"
START = "2026-01-02T00:00:00Z"
HEAD = "2026-01-02T02:00:00Z"
NOW = datetime(2026,1,2,3,tzinfo=timezone.utc)
POLICY = (b"User-agent: *\nAllow: /\n", "text/plain", "")


def model(n=1, **kw):
    item = dict(id=f"lab/Test-{n}", sha=f"{n:040x}", lastModified=HEAD, createdAt="2026-01-01T00:00:00Z",
                disabled=False, private=False, gated=False)
    return {**item, **kw}


def commits(n=1):
    return [dict(id=f"{n:040x}", title="Update README", date=HEAD),
            dict(id="a"*40, title="fix inference example", date=START),
            dict(id="b"*40, title="test only", date="2026-01-01T23:59:59Z")]


def json_body(value):
    return files.compact(value).encode(), "application/json", ""


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.d=Path(self.enterContext(TemporaryDirectory()))
        self.root=self.d/"catalog"
        self.live=self.d/"commits"
        self.enterContext(patch.object(hub, "now", return_value=NOW))
        self.sleep=self.enterContext(patch.object(hub.time, "sleep"))
        self.get=self.enterContext(patch.object(quote_http, "_get_checked", side_effect=AssertionError))

    def catalog(self, *models):
        self.get.side_effect=[POLICY, json_body(list(models or [model()]))]
        out=hub.capture(self.root, ["lab"], STOP)
        self.assertTrue(out["complete"])
        self.pin=out["manifest_sha256"]
        self.get.reset_mock()
        self.get.side_effect=AssertionError
        self.sleep.reset_mock()

    def plan(self, **kw):
        return history.plan(self.root, pin=self.pin, since=START, cutoff=STOP, **kw)

    def invoke(self, *extra):
        buf=StringIO()
        with redirect_stdout(buf):
            history.main([str(self.root), "--pin", self.pin, "--since", START, "--cutoff", STOP, *extra])
        return files.decode(buf.getvalue())

    def test_rank_window_and_restricted(self):
        self.catalog(model(),model(2,gated=True),model(3,private=True),model(4,disabled=None),
                     model(5,gated="manual"),model(6,sha=None),model(7,lastModified=START),
                     model(8,lastModified="2026-01-01T23:59:59Z"))
        info, picks = self.plan(limit=1)
        self.assertEqual([r["id"] for r in picks], ["lab/Test-1"])
        self.assertEqual(info["ignored"],{"unchanged_before_window":1,"restricted_or_unknown":4,
                                        "missing_revision":1,"over_budget":1})
        self.assertEqual(self.invoke()["targets"][-1],history.target(model(7)))
        self.get.assert_not_called()

    def test_full_page_boundary_and_rows(self):
        self.catalog(*(model(i) for i in range(1,16)))
        out = self.invoke("--limit","4")
        self.assertEqual((out["full_pages"],out["possibly_clipped"]), (["lab"],["lab"]))
        self.assertEqual(len(out["targets"]),4)
        self.assertFalse(self.live.exists())

    def test_one_shot_plus_replay(self):
        self.catalog()
        self.get.side_effect = [POLICY, json_body(commits())]
        out=self.invoke("--live",str(self.live))
        self.assertEqual((out["title_count"],out["planned"],out["subjects"]),
                         (2,1,{"runtime":1,"documentation":1}))
        self.assertEqual(out["index"][0]["id"],"lab/Test-1@"+"a"*40)
        self.assertEqual(out["index_bytes"], len(files.compact(out["index"]).encode()))
        self.assertEqual(out["did_not_cross_start"], [])
        self.assertEqual(self.get.call_args_list[-1].args[0],history.target(model()))
        self.assertEqual(self.get.call_count,2)
        self.sleep.assert_called_once_with(5)
        self.get.reset_mock()
        detail=self.invoke("--saved",str(self.live),"--commit-pin",out["commit_pin"],
                           "--cards","0","--show",out["index"][0]["id"])
        self.assertEqual(detail["index"],[])
        self.assertTrue(detail["detail"]["link"].endswith("/commit/"+"a"*40))
        self.assertEqual(detail["detail"]["position"],1)
        self.assertIsNone(detail["confirmed_releases"])
        self.get.assert_not_called()

    def test_same_subject_not_merged_and_gaps_visible(self):
        self.catalog(model(),model(2))
        self.get.side_effect=[POLICY,json_body(commits()[:2]),json_body(commits(2)[:1])]
        result=self.invoke("--live",str(self.live))
        self.assertEqual(result["title_count"],3)
        self.assertEqual(result["repeated_subjects"],1)
        self.assertEqual(len(result["did_not_cross_start"]),2)

    def test_same_subject_prefers_later_commit_over_earlier_page_order(self):
        self.catalog(model(), model(2))
        older = commits()
        older[1]["date"] = "2026-01-02T00:01:00Z"
        newer = commits(2)
        newer[1]["date"] = "2026-01-02T00:35:00Z"
        self.get.side_effect = [POLICY, json_body(older), json_body(newer)]
        result = self.invoke("--live", str(self.live), "--cards", "1")
        self.assertTrue(result["index"][0]["id"].startswith("lab/Test-2@"))
        self.assertEqual(result["observed_first"], NOW.isoformat())

    def test_capture_cutoff_after_last_response(self):
        self.catalog()
        self.get.side_effect = [POLICY, json_body(commits())]
        deadline = datetime.fromisoformat(STOP)
        # The last read of the clock seals the batch after the individual requests.
        def clock():
            return deadline if (self.live/"requests.json").exists() else NOW
        with patch.object(hub, "now", side_effect=clock):
            saved = hub._capture(self.live, [model()], STOP, revisions=True)
        self.assertEqual(saved["failure"], "LateBatch")

    def test_even_empty_pages_cannot_observe_future_window(self):
        self.get.side_effect = [POLICY, json_body([])]
        out = hub.capture(self.root, ["lab"], STOP)
        with self.assertRaisesRegex(ValueError, "predates the window"):
            history.plan(self.root,pin=out["manifest_sha256"], since="2026-01-02T03:01:00Z", cutoff=STOP)

    def test_no_call_if_empty(self):
        self.catalog(model(1,gated=True))
        out=self.invoke("--live",str(self.live))
        self.assertEqual(out["planned"],0)
        self.assertFalse(self.live.exists())
        self.get.assert_not_called()

    def test_pin_or_inputs_changed(self):
        self.catalog()
        with self.assertRaises(ValueError):
            history.plan(self.root, pin="0"*64,since=START,cutoff=STOP)
        with self.assertRaises(ValueError):
            history.plan(self.root,pin=self.pin,since=START,cutoff=NOW.isoformat())
        (self.root/"0.html").write_text("[]")
        with self.assertRaises(ValueError):
            self.plan()

    def test_inconsistent_history(self):
        for data in [[], commits(99), commits()+commits()[:1], [dict(commits()[0],date=START)],
                     [dict(commits()[0],title="")], [dict(commits()[0],title="x"+" "*4400)], [dict(commits()[0],title="line\nnext")],
                     [commits()[0],commits()[-1],commits()[1]]]:
            with self.subTest(rows=len(data)), self.assertRaises(ValueError):
                history.validate(data,model(),NOW)
        for item in [model(id="lab/../x"),model(sha="not-a-sha"),model(id="other/./"),
                     model(private=True),model(id="lab/abc."),model(gated=None)]:
            with self.assertRaises(ValueError):
                history.target(item)

    def test_replay_rejects_edited_data_and_late_arrival(self):
        self.catalog()
        self.get.side_effect=[POLICY,json_body(commits())]
        out=self.invoke("--live",str(self.live))
        info,rows=self.plan()
        for change in [{"cutoff":NOW.isoformat()},{"author_available":STOP}]:
            with self.assertRaises(ValueError):
                history.review(self.live,out["commit_pin"],{**info,**change},rows)
        with self.assertRaises(ValueError):
            history.review(self.live,out["commit_pin"],info,[model(2)])
        with self.assertRaises(ValueError):
            history.review(self.live,out["commit_pin"],info,rows,show="lab/Test-1@"+"b"*40)
        (self.live/"0.html").write_text("[]")
        with self.assertRaises(ValueError):
            history.review(self.live,out["commit_pin"],info,rows)

    def test_stop_on_access_or_bad_response(self):
        self.catalog(model(),model(2))
        for n,error in enumerate((fetch.FetchError("pause",429),fetch.FetchError("stop",403),
                                  json_body(commits(2)))):
            self.get.reset_mock()
            self.get.side_effect=[POLICY,error]
            path=self.d/f"try-{n}"
            with self.assertRaises(SystemExit) as ex:
                self.invoke("--live",str(path))
            self.assertEqual(ex.exception.code,2)
            self.assertEqual(self.get.call_count,2)
            self.assertTrue(files.read(path/"integrity.json")["failure"])

    def test_visible_policy_block_has_no_retry(self):
        self.catalog()
        self.get.side_effect=[(b"User-agent: *\nDisallow: /api/\n", "text/plain", "")]
        with self.assertRaises(SystemExit):
            self.invoke("--live",str(self.live))
        self.get.assert_called_once()
        self.assertFalse((self.live/"0.html").exists())
