import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from newswire import desk_index, files, ledger, model, paragraph_jobs
from newswire import reading_bridge as bridge


STOP = "2026-01-03T00:00:00Z"
SEEN = "2026-01-02T13:05:00Z"
SAVED = "2026-01-02T13:06:00Z"
CHECKED = "2026-01-02T13:07:00Z"


def record(name, title, paragraphs):
    row = model.normalize(dict(
        desk="hardware", topic="storage", family=name, source=name, origin="primary",
        url=f"https://{name}.example/a", title=title, text=" ".join(paragraphs),
        basis="explicit", published="2026-01-02T12:00:00Z", observed=SEEN, mode="captured"))
    original = {k: row[k] for k in ("title", "url", "source", "published")}
    original.update(evidence_id=row["id"], paragraphs=paragraphs, complete=True,
                    body_sha256=ledger.fingerprint(paragraphs), observed_at=SEEN, available_at=SAVED)
    return row, original


def answers(jobs):
    return [dict(batch=j["batch"], items=[
        dict(id=d["id"], core=[1], mechanism=[], limit=[])
        for d in files.decode(j["messages"][1]["content"])["documents"]]) for j in jobs]


class ReadingBridge(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.base / "news.sqlite3"
        self.db = self.enterContext(ledger.connect(self.path, create=True))
        self.focus = self.base / "focus"
        a, self.a = record("reed", "芦湾发布星砂固态硬盘", ["已交付两块样机。", "  仅限实验室测试。"])
        b, self.b = record("fern", "蕨谷公布内存样片", ["样片通过压力测试。"])
        ledger.append(self.db, [a, b], channel="archive")
        index = self.base / "index"
        desk_index.write_index(self.db, index, desk="hardware", cutoff=STOP, view="archive")
        local = files.read(index / "local.json")
        picks = [local["ids"].index(r["id"]) + 1 for r in (a, b)]
        desk_index.focus(self.db, index, dict(batch=local["batch"], pick=picks), self.focus)
        paragraphs = self.b["paragraphs"] + ["交期未定。", "外地仓库不在本次试点。"]
        self.long = dict(self.b, paragraphs=paragraphs, body_sha256=ledger.fingerprint(paragraphs))
        self.match = dict(evidence_id=b["id"], title=b["title"], url=b["url"],
                          original_id=bridge.original_id(self.long), checked=True, checked_at=CHECKED)

    def bind(self, *rows, matches=None):
        return bridge.bind(self.db, self.base / "index", self.focus, list(rows), matches=matches)

    def test_cli_mixed_and_return_to_source(self):
        def call(cmd, *extra):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bridge.main([cmd, "--index", str(self.base / "index"),
                             "--db", str(self.path), "--matches", str(self.base / "matches"),
                             str(self.focus), str(self.base / "originals"), *extra])
            return files.decode(out.getvalue())

        files.save(self.base / "originals", [self.long, self.a])
        files.save(self.base / "matches", [self.match])
        jobs = call("prepare")
        for private in ("observed_at", "recorded", "https:", self.a["evidence_id"], "checked_at"):
            self.assertNotIn(private, ledger.compact(jobs))
        files.save(self.base / "jobs", jobs)
        files.save(self.base / "answers", answers(jobs))
        packet = call("verify", str(self.base / "jobs"), str(self.base / "answers"), "--lead")
        self.assertTrue(packet["review_only"])
        self.assertEqual((packet["cutoff"], packet["view"]), (STOP, "archive"))
        first, second = packet["documents"]
        self.assertEqual(first["binding"], "exact")
        self.assertEqual(first["paragraphs"][1]["text"], self.a["paragraphs"][1])
        self.assertEqual(second["binding"], "separate")
        self.assertEqual(second["match"], self.match)
        self.assertEqual(second["missing_context"], [3])
        self.assertEqual(second["metadata"]["available_at"], SAVED)
        self.assertEqual(second["original_id"], bridge.original_id(self.long))
        self.assertEqual(second["paragraphs"][1]["text"], "交期未定。")
        self.assertEqual([first["witness"], second["witness"]], files.lines(self.focus / "evidence.ndjson"))

    def test_wrong_or_missing(self):
        for bad in ([self.a], [self.a, self.a], [self.a, self.long],
                    [self.a, self.b, dict(self.b, evidence_id="extra")]):
            with self.assertRaises(ValueError):
                self.bind(*bad)
        for change in (dict(source="other"), dict(title="别稿"), dict(url="https://other.example/a"),
                       dict(published=SEEN), dict(complete=1), dict(paragraphs=[]), dict(text="片段"),
                       dict(paragraphs=["新版本"], body_sha256=ledger.fingerprint(["新版本"])),
                       dict(paragraphs=self.a["paragraphs"][::-1]), dict(available_at=STOP),
                       dict(modified=SAVED), dict(observed_at=STOP), dict(available_at="2026-01-02")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.bind(dict(self.a, **change), self.b)

    def test_explicit_longer_version(self):
        for change in (dict(checked=1), dict(checked=False), dict(checked_at=STOP),
                       dict(checked_at=SEEN), dict(title="其他稿"), dict(original_id="other"),
                       dict(url="https://other.example/b"), dict(evidence_id=self.a["evidence_id"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.bind(self.a, self.long, matches=[dict(self.match, **change)])
        wrong = ["同标题的另一篇，无法核对原摘录。"]
        other = dict(self.long, paragraphs=wrong, body_sha256=ledger.fingerprint(wrong))
        with self.assertRaises(ValueError):
            self.bind(self.a, other, matches=[dict(self.match, original_id=bridge.original_id(other))])

    def test_changed_jobs_clocks_and_answers(self):
        source = self.bind(self.a, self.b)
        jobs = paragraph_jobs.prepare(source)
        changed = self.bind(dict(self.a, available_at=CHECKED), self.b)
        with self.assertRaises(ValueError):
            bridge.verify(changed, jobs, answers(jobs))
        reply = answers(jobs)
        reply[0]["items"][0]["core"] = [3]
        with self.assertRaises(ValueError):
            bridge.verify(source, jobs, reply)
        jobs[0]["messages"][0]["content"] = "changed"
        with self.assertRaises(ValueError):
            bridge.verify(source, jobs, answers(jobs))

    def test_changed_witness_even_with_recomputed_digest(self):
        path = self.focus / "evidence.ndjson"
        rows = files.lines(path)
        rows[0]["recorded"] = SAVED
        files.save_lines(path, rows)
        manifest = self.focus / "manifest.json"
        files.save(manifest, dict(files.read(manifest), evidence_digest=ledger.fingerprint(rows)))
        with self.assertRaisesRegex(ValueError, "witness"):
            self.bind(self.a, self.b)

    def test_changed_cutoff_with_identical_pool(self):
        path = self.focus / "manifest.json"
        files.save(path, dict(files.read(path), cutoff="2026-01-02T23:59:59Z"))
        with self.assertRaisesRegex(ValueError, "window changed"):
            self.bind(self.a, self.b)

    def test_title_only_and_after_cutoff_in_history(self):
        title, t = record("leaf", "叶谷仅发布测试标题", [])
        late, l = record("late", "次日才看到的公告", ["仅次日可见。"])
        late["observed"] = STOP
        ledger.append(self.db, [title, late], channel="archive")
        index = self.base / "history"
        desk_index.write_index(self.db, index, desk="hardware", cutoff=STOP, view="history")
        local = files.read(index / "local.json")
        p = ["独立原文中有这一段。"]
        t.update(paragraphs=p, body_sha256=ledger.fingerprint(p))
        for item, error in [(t, "title alone"), (l, "late")]:
            folder = self.base / item["source"]
            number = local["ids"].index(item["evidence_id"]) + 1
            desk_index.focus(self.db, index, dict(batch=local["batch"], pick=[number]), folder)
            with self.assertRaisesRegex(ValueError, error):
                bridge.bind(self.db, index, folder, [item])

    def test_changed_pool(self):
        ledger.append(self.db, [record("other", "另一款测试板", ["样品已交付。"])[0]], channel="archive")
        with self.assertRaisesRegex(ValueError, "window changed"):
            self.bind(self.a, self.b)
