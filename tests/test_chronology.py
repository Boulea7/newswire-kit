import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from newswire import collect, ledger, model, publish
from newswire.__main__ import parser, run
from newswire.parse import parse_items


SOURCE = dict(id="wire", desk="ai", family="wire", origin="primary", topic="ml",
              url="https://wire.example/events", kind="sse")


def at(us):
    return f"2026-01-01T00:00:00.{us:06}+00:00"


def event(key, us, desk="ai"):
    return dict(id=key, desk=desk, title=key, summary="Release",
                published=at(us), url="https://wire.example/story")


def frame(key, us, desk="ai"):
    return f"id: {key}\ndata: {json.dumps(event(key, us, desk))}\n\n".encode()


class Chronology(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "ledger.db"
        self.db = self.enterContext(ledger.connect(self.path, create=True))

    def poll(self, body, when, cursor, expected=None):
        meta = dict(status=200, cursor=cursor)
        with patch.object(collect, "fetch", return_value=(body, meta)) as request, \
                patch.object(collect, "now", return_value=at(when)), \
                patch.object(ledger, "now", return_value=at(when + 1)):
            result = collect.collect_one(self.db, SOURCE, hosts=frozenset())
            self.assertEqual(request.call_args.kwargs["cursor"], expected)
            return result

    def test_sse_replay_does_not_rewind_forward_cursor_or_backdate(self):
        self.poll(frame("a", 1), 1, "a")
        first = self.poll(frame("b", 5), 2, "b", "a")
        self.assertEqual(first["future"], 1)
        self.poll(frame("c", 3), 4, "c", "b")
        self.poll(frame("b", 5), 5, "b", "a")
        self.poll(frame("d", 7), 7, "d", "c")
        for end, expected in ((6, ["c", "a"]), (7, ["b", "c", "a"]), (9, ["d", "b", "c", "a"])):
            rows = ledger.window(self.db, "ai", at(end))
            self.assertEqual([r["title"] for r in rows], expected)
        self.assertEqual(rows[1]["observed"], at(5))
        self.assertEqual(ledger.latest(self.db, "wire")[1]["replay"], {})

    def test_replay_split_across_reads_interleaves_new_events(self):
        self.poll(frame("a", 1) + frame("b", 4), 2, "b")
        self.poll(frame("a", 1), 4, "a")
        self.poll(frame("c", 5), 5, "c", "b")
        self.poll(frame("b", 4), 6, "b", "a")
        state = ledger.latest(self.db, "wire")[1]
        self.assertEqual(state["replay"], {})
        self.assertEqual(state["cursor"], "c")

    def test_failed_replay_is_reported(self):
        self.poll(frame("a", 4), 2, "a")
        gap = self.poll(b"id: broken\ndata: {\n\n", 4, "broken")
        self.assertEqual(gap["coverage"], "replay_gap")
        self.poll(frame("b", 5), 5, "b", "a")
        self.assertEqual([r["title"] for r in ledger.window(self.db, "ai", at(7))], ["b"])

    def test_sse_invalid_data_does_not_advance_cursor(self):
        self.poll(frame("other", 1, "hardware"), 1, "other")
        for bad in (b"{", b'{"desk":"ai"}', b'{"desk":"hardware","desk":"ai"}'):
            result = self.poll(b"id: b\ndata: " + bad + b"\n\n", 2, "b", "other")
            self.assertEqual(result["status"], "invalid")
        self.poll(frame("b", 2), 3, "b", "other")

    def test_show_empty_cutoff_is_an_error(self):
        self.poll(frame("b", 2), 3, "b")
        key = ledger.window(self.db, "ai", at(5))[0]["id"]
        for cutoff in ("", at(4)):
            args = parser().parse_args(["show", "--db", str(self.path), "--cutoff", cutoff, key])
            with self.assertRaises(ValueError):
                run(args)

    def test_duplicate_publication_clock(self):
        body = (b'{"version":"https://jsonfeed.org/version/1.1","items":[{"title":"test",'
                b'"url":"https://wire.example/story","date_published":"2026-01-02T00:00:00Z",'
                b'"date_published":"2026-01-01T00:00:00Z"}]}')
        with self.assertRaises(ValueError):
            parse_items(dict(SOURCE, kind="jsonfeed"), body, observed=at(1))

    def test_publication_clock_round_trip(self):
        with self.assertRaises(ValueError):
            publish._public(dict(event("a", 1), published="2026-01-01T00:00:00-00:00"))
        feeds = publish._feeds({"a": publish._public(event("a", 15))})
        for kind, name in (("rss", "rss.xml"), ("jsonfeed", "feed.json")):
            [row] = parse_items(dict(SOURCE, kind=kind), feeds[name], observed=at(2))
            self.assertEqual(model.normalize(row)["published"], at(15))
