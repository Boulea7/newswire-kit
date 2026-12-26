"""Synthetic API packets only. No price assertions about any real retailer."""
import contextlib
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, MagicMock

from newswire import wholesale as w


def item(cat, n=1, **kwargs):
    row = dict(id=f"{cat}-{n:010d}", cat=cat, brand="样例厂", name=f"测试产品 {n}", spec="规格一",
               price=120, prev=121, chg=-1, ask="", note="")
    row.update(kwargs)
    return row


def api(day="2026-01-03", watch=(), **rows):
    parts = {k: rows.get(k, [item(k)]) for k in w.CATEGORIES}
    sizes = {k: len(v) for k, v in parts.items()}
    common = dict(date=day, updated_at=day + " 11:00:00")
    data = {w.META: dict(**common, cats=[dict(id=k, n=v) for k, v in sizes.items()])}
    for cat, page, path in w.pages(sizes):
        data[path] = dict(total=sizes[cat], page=page, size=200, date=day,
                          has_more=page * 200 < sizes[cat], list=parts[cat][200 * (page - 1):200 * page])
    for key in watch:
        q = next(x for r in parts.values() for x in r if x["id"] == key)
        data[w.item_path(key)] = dict(**q, **common, history=[{"d": "2026-01-01", "p": 121}])
    return data


def body(obj):
    return w.compact(dict(ok=True, data=obj)).encode()


def observed(data):
    return datetime.fromisoformat(data[w.META]["date"] + "T14:00:00+08:00")


def assemble(data):
    t = observed(data)
    return w.assemble({k: (body(v), t) for k, v in data.items()}, t + timedelta(seconds=5))


class TestWholesale(unittest.TestCase):
    def test_review_and_zero(self):
        data = api(gpu=[item("gpu", 1, brand="二手充新显卡"), item("gpu", 2, name="二手冲新"),
                       item("gpu", 3, price=0, ask="电讯"), item("gpu", 4, price=0),
                       item("gpu", 5, name="含税 会员价"), item("gpu", 6, chg=89)],
                   ssd=[item("ssd", ask="缺货", price=0)],
                   cpu=[item("cpu", note="1年保 260 / 3年保 300 拆")],
                   ram=[item("ram", name="样例 32G 拆")])
        snap = assemble(data)
        self.assertEqual(snap["items"]["gpu-0000000003"]["channel_cny"], None)
        self.assertEqual(snap["items"]["ssd-0000000001"]["stock"], "unknown")
        self.assertEqual(snap["items"]["cpu-0000000001"]["exclude"], "condition_review")
        self.assertEqual(snap["items"]["ram-0000000001"]["exclude"], "condition_review")
        self.assertEqual(w.brief(snap)["coverage"]["gpu"], dict(total=6, priced=4, eligible=0,
                         held=dict(condition_review=2, inquiry=1, missing_price=1, terms_review=1,
                                   change_conflict=1)))

    def test_ambiguity(self):
        q = [item("ssd", 1, name="样例 X1 480G SATA 联保"),
             item("ssd", 2, name="样例 SSDX1 480G SATA", prev=122, chg=-2)]
        data = api(ssd=q, watch=[q[0]["id"]])
        snap = assemble(data)
        for k in q:
            row = snap["items"][k["id"]]
            self.assertEqual(row["exclude"], "possible_alias")
            self.assertNotIn("points", row)

    def test_gap_history(self):
        key = item("gpu")["id"]
        data = api(watch=[key])
        pulse = w.brief(assemble(data))["source_history"][0]
        self.assertEqual(pulse["days"], 2)
        self.assertIsNone(pulse["delta_1d"])
        detail = data[w.item_path(key)]
        for field, bad in [("history", [{"d": "2026-01-03", "p": 121}]),
                           ("history", [{"d": "2026-01-01", "p": 119}]),
                           ("history", [{"d": "2026-01-01", "p": 121}] * 2),
                           ("price", 400), ("spec", "规格二"), ("date", "2026-01-02")]:
            with self.subTest(field=field), patch.dict(detail, {field: bad}):
                snap = assemble(data)
                self.assertEqual(snap["items"][key]["exclude"], "history_conflict")
                self.assertEqual(w.brief(snap)["history_count"], 0)

    def test_pagination(self):
        data = api(gpu=[item("gpu", i) for i in range(201)])
        self.assertEqual(w.brief(assemble(data))["coverage"]["gpu"]["total"], 201)
        p = next(path for path in data if "page=2" in path)
        for bad in [dict(page=1), dict(total=200), dict(list=[item("gpu", 1)]), dict(list=[]),
                    dict(date="2026-01-02"), dict(has_more=True)]:
            with self.subTest(bad=bad), patch.dict(data[p], bad), self.assertRaises(ValueError):
                assemble(data)

    def test_change_panel(self):
        prior = assemble(api("2026-01-02", gpu=[item("gpu", i) for i in range(1, 7)]))
        rows = [item("gpu", 1, price=101, prev=120, chg=-19), item("gpu", 2, spec="改款"),
                item("gpu", 3), item("gpu", 4, name="工包"), item("gpu", 5, price=122, chg=1),
                item("gpu", 7)]
        next_day = assemble(api(gpu=rows))
        result = w.comparison(next_day, prior)
        self.assertEqual(result["categories"]["gpu"], dict(union=7, comparable=3, down=1, up=1, flat=1,
                         missing_previous=1, missing_current=1, condition_review=1, identity_changed=1))
        self.assertEqual(w.brief(next_day, prior)["largest_absolute_moves_cny"][0]["delta_1d"], -19)
        gap = w.comparison(assemble(api("2026-01-05", gpu=rows)), prior)
        self.assertEqual(gap["days"], 3)
        self.assertIsNone(gap["items"]["gpu-0000000001"]["delta_1d"])
        self.assertEqual(w.comparison(dict(next_day, lag_days=1), prior)["comparable"], 0)

    def test_same_day(self):
        past = assemble(api())
        for revised in [True, False]:
            later = assemble(api(gpu=[item("gpu", price=122, chg=1)]) if revised else api())
            later["observed_at"] = "2026-01-03T14:10:00+08:00"
            later["available_at"] = "2026-01-03T14:11:00+08:00"
            result = w.comparison(later, past)
            self.assertEqual(result["status"], "same_day_revision" if revised else "same_batch")
            self.assertEqual(result["comparable"], 0)
            self.assertNotIn("items", result)

    def test_clock_and_identity(self):
        with self.assertRaises(ValueError):
            w.comparison(assemble(api()), assemble(api()))
        data = api()
        data[w.META]["updated_at"] = "2026-01-03 16:00:00"
        with self.assertRaises(ValueError):
            assemble(data)
        with self.assertRaises(ValueError):
            w.item_path("gpu-1234567890&q=extra")
        with self.assertRaises(ValueError):
            w.request("https://example.com")

    def test_receipt_replay(self):
        key = item("ssd")["id"]
        data = api(watch=[key])
        answers = {k: body(v) for k, v in data.items()}
        answers[w.ROBOTS] = b"User-agent: *\nAllow: /\n"
        with TemporaryDirectory() as d, patch.object(w.time, "sleep"), \
                patch.object(w, "now", return_value=observed(data)), \
                patch.object(w, "request", side_effect=answers.__getitem__) as get:
            root = Path(d) / "packet"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                w.main(["capture", str(root), "--watch", key])
            self.assertEqual(get.call_count, 7)
            self.assertEqual(json.loads(output.getvalue())["history_count"], 1)
            full = io.StringIO()
            with contextlib.redirect_stdout(full):
                w.main(["replay", str(root), "--full"])
            self.assertEqual(get.call_count, 7)
            self.assertEqual(json.loads(full.getvalue())["items"][key]["points"][-1][1], 120)
            with self.assertRaises(ValueError):
                w.replay(root, observed(data))
            with self.assertRaises(FileExistsError):
                w.capture(root)
            hold = w.capture(Path(d) / "duplicate", previous=w.replay(root))
            self.assertEqual(hold["status"], "already_observed_date")
            self.assertEqual(get.call_count, 9)
            (root / "snapshot.json").write_text("{}")
            self.assertEqual(w.replay(root)["date"], "2026-01-03")
            (root / "02.raw").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "response mismatch"):
                w.replay(root)
            (root / "receipt.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                w.replay(root)

    def test_stale_source(self):
        data = api()
        with TemporaryDirectory() as d, patch.object(w.time, "sleep"), \
                patch.object(w, "now", return_value=observed(data) + timedelta(days=1)), \
                patch.object(w, "request", side_effect=[b"User-agent: *\nAllow: /", body(data[w.META])]):
            folder = Path(d) / "old"
            self.assertEqual(w.capture(folder)["status"], "stale_source_date")
            self.assertFalse((folder / "snapshot.json").exists())
            with self.assertRaises(ValueError):
                w.replay(folder)

    def test_access_stop(self):
        for status in (401, 403, 429):
            with self.subTest(status=status), TemporaryDirectory() as d, patch.object(w.time, "sleep"), \
                    patch.object(w, "request", side_effect=[b"User-agent: *\nAllow: /",
                                 w.fetch.FetchError("blocked", status, 120)]) as get:
                folder = Path(d) / "incomplete"
                with self.assertRaises(w.fetch.FetchError):
                    w.capture(folder)
                self.assertEqual(get.call_count, 2)
                self.assertEqual(w.files.read(folder / "failure.json")["http"], status)
                self.assertFalse((folder / "receipt.json").exists())
        with TemporaryDirectory() as d, patch.object(w, "request", return_value=b"User-agent: *\nDisallow: /") as get:
            with self.assertRaisesRegex(ValueError, "robots_disallow"):
                w.capture(Path(d) / "blocked")
            self.assertEqual(get.call_count, 1)

    def test_transport_fixed_target(self):
        conn = MagicMock()
        res = conn.getresponse.return_value.__enter__.return_value
        res.status = 302
        res.getheader.return_value = None
        with patch.object(w.fetch, "_proxy", return_value=None), \
                patch.object(w.fetch, "_Connection", return_value=conn) as driver:
            with self.assertRaises(w.fetch.FetchError):
                w.request(w.META)
            self.assertEqual(driver.call_args.args[:2], (w.HOST, 443))
            self.assertEqual(conn.request.call_count, 1)
            self.assertEqual(conn.request.call_args.args, ("GET", w.META))
            conn.close.assert_called_once()
            res.status = 200
            with patch.object(w.fetch, "_body", return_value=(b"ok", None)):
                self.assertEqual(w.request(w.ROBOTS), b"ok")
