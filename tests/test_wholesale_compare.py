"""Two independent synthetic captures and a price-only legacy archive. No live traffic."""
import contextlib
from datetime import datetime, timedelta
import gzip
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import wholesale_compare as c
from newswire import wholesale as w


def item(cat="gpu", index=1, **fields):
    q = dict(id=f"{cat}-{index:010d}", cat=cat, brand="例牌", name=f"晨星 {index} V2",
             spec="8 GB", note="", price=100, prev=100, chg=0, ask="")
    return {**q, **fields}


def sample(day=1, **rows):
    date_text = f"2020-01-{day:02d}"
    data = {k: rows.get(k, [item(k)]) for k in w.CATEGORIES}
    sizes = {k: len(v) for k, v in data.items()}
    stamp = dict(date=date_text, updated_at=date_text + " 11:00:00")
    payload = {w.META: dict(**stamp, cats=[dict(id=k, n=v) for k, v in sizes.items()])}
    for cat, page, path in w.pages(sizes):
        payload[path] = dict(date=date_text, list=data[cat], size=200, total=sizes[cat],
                             page=page, has_more=False)
    return {k: c.compact(dict(ok=True, data=v)).encode() for k, v in payload.items()}


def clock(day):
    return datetime(2020, 1, day, 13, tzinfo=w.CN)


def native(folder, day=1, **rows):
    payload = sample(day, **rows)
    payload[w.ROBOTS] = b"User-agent: *\nAllow: /\n"
    with patch.object(w, "now", return_value=clock(day)), patch.object(w.time, "sleep"), \
            patch.object(w, "request", side_effect=payload.__getitem__):
        w.capture(folder)
    return c.load(folder)


def archive(folder, seen_day=2, **rows):
    folder.mkdir()
    logs, sums = [], []
    for i, (path, body) in enumerate(sample(**rows).items()):
        filename = f"api-{i}.gz"
        zipped = gzip.compress(body)
        (folder / filename).write_bytes(zipped)
        sums.append(c.digest(zipped) + "  " + filename)
        seen = (clock(seen_day) - timedelta(hours=5) + timedelta(seconds=i)).isoformat()
        logs.append(c.compact(dict(file=filename, status=200, url=w.ORIGIN + path, size=len(body),
                                   start_utc=seen, received_utc=seen, sha256=c.digest(body))))
    buf = "\n".join(logs).encode()
    (folder / "api.jsonl").write_bytes(buf)
    sums.append(c.digest(buf) + "  api.jsonl")
    (folder / "SHA256SUMS").write_text("\n".join(sums))
    return c.load(folder)


def anchor(folder, mismatch=False):
    folder.mkdir()
    rows, pages = [], []
    moment = clock(1).isoformat()
    for k in w.CATEGORIES:
        page = c.digest(k.encode())
        q = item(k)
        rows.append(dict(url=f"{w.ORIGIN}/p/{q['id']}.html", category=k, day="2020-01-01",
                         model=q["name"], spec=q["spec"], seen=moment, digest=page,
                         price=99 if mismatch and k == "gpu" else 100))
        pages.append(dict(url=f"{w.ORIGIN}/c/{k}.html", start=moment, received=moment, digest=page, http=200))
    payload = c.compact(dict(type="index", rows=rows, errors={}, pages=pages)).encode()
    (folder / "prices.json").write_bytes(payload)
    w.files.save(folder / "integrity.json", dict(files={"prices.json": c.digest(payload)}, available=moment))


class WholesaleCompare(unittest.TestCase):
    def setUp(self):
        out = TemporaryDirectory()
        self.addCleanup(out.cleanup)
        self.root = Path(out.name)
        self.a = self.root / "a"
        self.b = self.root / "b"

    def test_guarded_changes(self):
        changed = [dict(name="晨星 1 V3"), dict(note="换保 3年保"), dict(name="散片清货"),
                   dict(note="税后"), dict(currency="USD"), dict(name="测试"), dict(brand="不同"),
                   dict(spec="12 GB"), dict(name="清仓返利"), dict(name="拆机"),
                   dict(stock="unknown"), dict(tax_included=True), dict(new_field="silent change")]
        a = native(self.a, gpu=[item(index=i) for i in range(1, len(changed) + 1)])
        b = native(self.b, 2, gpu=[item(index=i, **opts) for i, opts in enumerate(changed, 1)])
        result = c.compare(a, b, full=True)
        self.assertEqual(result["categories"]["gpu"]["comparable"], 0)
        self.assertEqual(result["categories"]["gpu"]["held"], dict(
            model_changed=1, warranty_changed=1, special_sale=2, tax_review=2, currency_review=1,
            placeholder=1, brand_changed=1, spec_changed=1, condition_review=1,
            stock_review=1, unknown_field=1))
        self.assertEqual(result["items"][item()["id"]]["changed"], ["name"])

    def test_restored_missing_duplicate_and_old_price(self):
        a = native(self.a, gpu=[item(index=i, **({"price": 0, "ask": "电讯"} if i == 1 else {}))
                                for i in range(1, 9)])
        b = native(self.b, 2, gpu=[item(), item(index=2, price=0, ask="缺货"),
                                  item(index=3, name="显影-300"), item(index=4, name="显影 300"),
                                  item(index=5, price=90, prev=101, chg=-11), item(index=6),
                                  item(index=7, price=120, chg=20), item(index=9)])
        result = c.compare(a, b, full=True)
        count = result["categories"]["gpu"]
        self.assertEqual(count, dict(union=9, comparable=2, up=1, down=0, flat=1, held=dict(
            quote_restored=1, quote_lost=1, duplicate_model=2, prior_unconfirmed=1,
            missing_previous=1, missing_current=1)))
        self.assertNotIn("delta", result["items"][item()["id"]])
        self.assertEqual(result["examples"][0]["delta_1d"], 20)

    def test_legacy_no_synthetic_receipt(self):
        a = archive(self.a)
        self.assertIsNone(a["available_at"])
        self.assertEqual(a["lag_days"], 1)
        with self.assertRaisesRegex(ValueError, "no available_at"):
            c.load(self.a, clock(3))
        b = native(self.b, 2, gpu=[item(price=101, chg=1)])
        self.assertEqual(c.compare(a, b)["status"], "stale_baseline_without_index")
        index = self.root / "index"
        anchor(index)
        c.anchor(a, index)
        self.assertEqual(a["index"]["matches"], 4)
        result = c.compare(a, b, full=True)
        self.assertEqual(result["evidence"], "retrospective")
        cited = result["items"][result["examples"][0]["id"]]
        self.assertEqual(cited["before"]["anchor"]["seen"], clock(1).isoformat())
        self.assertFalse((self.a / "receipt.json").exists())

    def test_mismatch_and_tamper(self):
        a, b = archive(self.a), native(self.b, 2)
        index = self.root / "index"
        anchor(index, mismatch=True)
        c.anchor(a, index)
        self.assertEqual(c.compare(a, b)["categories"]["gpu"]["held"], {"index_unconfirmed": 1})
        (index / "prices.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "index checksum mismatch"):
            c.anchor(a, index)
        (self.a / "api-1.gz").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "archive checksum"):
            c.load(self.a)
        (self.b / "02.raw").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "response mismatch"):
            c.load(self.b)

    def test_cutoff_and_repeated_date(self):
        a = native(self.a)
        b = native(self.b, gpu=[item(price=120, chg=20)])
        for later, status in [(a, "same_batch"), (b, "same_date_revision")]:
            result = c.compare(a, later)
            self.assertEqual(result["status"], status)
            self.assertFalse(result["examples"])
            self.assertEqual(result["categories"]["gpu"]["flat"], 0)
        self.assertEqual(c.compare(a, b, expected="2020-01-02")["status"], "expected_date_missing")
        with self.assertRaisesRegex(ValueError, "cutoff"):
            c.load(self.a, clock(1))
        with self.assertRaisesRegex(ValueError, "mixed units"):
            c.compare(a, dict(b, currency="USD"))

    def test_cli_examples_and_denominators(self):
        old = native(self.a)
        change = dict(price=99, chg=-1)
        new = native(self.b, 4, **{cat: [item(cat, **change)] for cat in w.CATEGORIES})
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = c.main([str(self.a), str(self.b), "--expect-date", "2020-01-04", "--limit", "2",
                           "--until", clock(5).isoformat()])
        result = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(result["evidence"], "two_receipts")
        self.assertEqual(result["days"], 3)
        self.assertEqual(len({r["cat"] for r in result["examples"]}), 2)
        self.assertIsNone(result["examples"][0]["delta_1d"])
        for part in result["categories"].values():
            self.assertEqual(part["comparable"], sum(part[k] for k in ("up", "flat", "down")))
            self.assertEqual(part["union"], part["comparable"] + sum(part["held"].values()))
        self.assertEqual(c.compare(new, old)["status"], "date_regressed")
        self.assertEqual(c.compare(old, dict(new, lag_days=1))["status"], "stale_current")
        self.assertEqual(c.compare(old, dict(new, observed_at=old["available_at"]))["status"],
                         "overlapping_observations")

    def test_unexpected_terms_and_omitted_prices(self):
        payload = sample()
        meta = w.decode(payload[w.META])
        payload[w.META] = c.compact(dict(ok=True, data=dict(meta, currency="USD"))).encode()
        with patch(__name__ + ".sample", return_value=payload), self.assertRaisesRegex(ValueError, "terms"):
            archive(self.a)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(c.main([str(self.a)]), 2)
        self.assertEqual(json.loads(output.getvalue())["examples"], [])

    def test_legacy_selected_history_is_never_a_pair(self):
        snap = archive(self.a)
        q = snap["items"][item()["id"]]
        q.update(points=[["2019-12-29", 104], ["2020-01-01", 100]],
                 detail_sha256="1"*64, detail_seen=snap["observed_at"])
        result = c.audit(snap)
        self.assertEqual(result["status"], "single_batch")
        self.assertNotIn("categories", result)
        self.assertIsNone(result["selected_history"][q["id"]]["delta_1d"])
