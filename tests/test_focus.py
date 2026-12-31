"""Offline examples. All links are inert identifiers."""
from contextlib import redirect_stdout
import io
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from newswire import daybook, focus, ledger
from newswire.files import read
from newswire.select import select
from newswire.__main__ import pack


def row(n, title, text="", origin="report", desk="ai", tag="", **changes):
    url = ("https://github.com/demo/stone/releases/tag/" + tag if tag
           else f"https://example.org/{n}")
    item = dict(id=f"{n:020x}", source=f"s{n}", family=f"f{n}", desk=desk,
                published="2026-01-01T00:00:00Z", observed="2026-01-01T00:00:01Z",
                topic="dev", title=title, text=text, url=url, origin=origin,
                basis="explicit", mode="captured")
    return {**item, **changes}


def ranked(rows, **kw):
    return select(rows, profile="focus", **kw)


class FocusTest(unittest.TestCase):
    def test_local_notes_are_not_official_news(self):
        post = row(1, "Oak Lab v1.2: comparing a new model", "Open-source benchmark for AI.", "community")
        wish = row(2, "Feature request: please add local AI tools", origin="community")
        slide = row(3, "The future of transport", "Intercity buses arrive today.")
        result = ranked([slide, wish, post])
        self.assertEqual([x["id"] for x in result["cards"]], [post["id"]])
        self.assertEqual(result["cards"][0]["origin"], "community")
        self.assertEqual(result["diagnostics"]["held"], {
            wish["id"]: "recheck_request", slide["id"]: "recheck_scope"})
        self.assertEqual(set(x["id"] for x in result["diagnostics"]["reserve"]),
                         {wish["id"], slide["id"]})

    def test_diy_component(self):
        cross = row(1, "Smartwatch gets 2 GB of RAM", desk="hardware")
        chip = row(2, "独显显存颗粒价格下调", desk="hardware")
        sale = row(3, "[US-CA] Old 16 GB laptop", origin="community", desk="hardware")
        policy = row(4, "消费品以旧换新政策变更", desk="hardware")
        for seq in permutations([cross, chip, sale, policy]):
            out = ranked(list(seq), limit=1)
            self.assertEqual(out["cards"][0]["id"], chip["id"])
            self.assertEqual(out["diagnostics"]["reserve"][0]["why"], "policy")
            self.assertEqual(out["diagnostics"]["held"][sale["id"]], "recheck_request")

    def test_spurious_brands_and_technical_reports(self):
        for desk, good, bad in [
            ("ai", "人工知能の評価", "AI 时代，重新认识葡萄园"),
            ("hardware", "그래픽카드 가격", "图书销售额增长三倍"),
            ("hardware", "冷排微通道改版", "投资者迎来节假日")]:
            d = ranked([row(1, good, desk=desk), row(2, bad, desk=desk)])
            self.assertEqual([x["title"] for x in d["cards"]], [good])

    def test_build_and_related_release_stay_out_of_jobs(self):
        a = row(1, "Stone v2.0.0 released", "New AI inference support.", "primary", tag="v2.0.0")
        b = row(2, "Stone desktop v2.0.0", "New window.", "primary", tag="desktop-v2.0.0")
        c = row(3, "b10475", "Enable new AVX512 kernels on small devices.", "primary", tag="b10475")
        d = row(4, "b10476", "Update links.", "primary", tag="b10476")
        e = row(5, "b10477", "Clients no longer accept the old parameter.", "primary", tag="b10477")
        f = row(6, "b10478", "Add new Vulkan backend.", "report", tag="b10478")
        out = ranked([a, b, c, d, e, f])
        self.assertEqual([x["id"] for x in out["cards"]], [a["id"]])
        reserve = out["diagnostics"]["reserve"]
        self.assertEqual(reserve[0]["why"], "compatibility")
        self.assertEqual({x["id"]: x["why"] for x in reserve}, {
            e["id"]: "compatibility", b["id"]: "related_release", c["id"]: "build_change"})
        self.assertEqual({x["title"] for x in reserve}, {e["title"], b["title"], c["title"]})
        self.assertEqual(sum(q == "test_build" for q in out["diagnostics"]["held"].values()), 4)

    def test_promotion_never_rescued(self):
        a = row(1, "限时领券 国补 电脑", desk="hardware")
        out = ranked([a])
        self.assertEqual(out["diagnostics"]["held"], {a["id"]: "promotional"})
        self.assertEqual(out["diagnostics"]["reserve"], [])
        self.assertEqual(out["cards"], [])

    def test_bytes_and_order(self):
        rows = [row(n, f"{n}号模型发布 " + "长名字"*50) for n in range(20)]
        a = ranked(rows, byte_budget=2)
        b = ranked(list(reversed(rows)), byte_budget=2)
        self.assertEqual(a, b)
        d = a["diagnostics"]
        self.assertEqual((a["cards"], d["bytes"]), ([], 2))
        self.assertEqual(len(d["pending"]), 20)
        self.assertTrue(0 < len(d["reserve"]) <= 6)
        self.assertLessEqual(len(ledger.compact(d["reserve"]).encode()), 1152)
        self.assertTrue(all(r["title"].endswith("…") for r in d["reserve"]))
        self.assertEqual(focus.reserve(rows, d["pending"], {}, budget=2), [])

    def test_only_selected_ids_in_workers(self):
        with TemporaryDirectory() as td:
            for mode in ("focus", "daily", "rotate"):
                path = Path(td)/mode
                with patch.object(ledger, "window", return_value=[
                        row(1, "人工智能模型发布"), row(2, "旧剧重播")]):
                    result = pack(None, desk="ai", cutoff="2026-01-01T08:00:00+08:00",
                                  hours=24, view="live", limit=1, byte_budget=8200,
                                  out=path, profile=mode)
                self.assertEqual((path/"reserve.json").exists(), mode == "focus")
                if mode == "focus":
                    reserve = read(path/"reserve.json")
                    self.assertEqual(result["reserve_count"], len(reserve))
                    self.assertEqual(result["reserve_digest"], ledger.fingerprint(reserve))
                    self.assertEqual(result["reserve_bytes"], len(ledger.compact(reserve).encode()))
                    self.assertNotIn(reserve[0]["title"], ledger.compact(read(path/"job-001.json")))

    def test_demo_and_budget(self):
        with TemporaryDirectory() as td, redirect_stdout(io.StringIO()), patch(
                "newswire.collect.fetch", side_effect=AssertionError):
            path = Path(td)/"sample"
            daybook.main(["--demo", "--desk", "ai", "--profile", "focus", "--limit", "0",
                          "--cutoff", "2026-01-03T08:00:00+08:00", "--out", str(path)])
            result = read(path/"packet"/"manifest.json")
            self.assertEqual(result["jobs"], {})
            self.assertEqual((result["profile"], result["reserve_count"]), ("focus", 1))
            self.assertIn("reserve.json", (path/"brief.md").read_text())
            self.assertEqual(read(path/"sources.json")["profile"], "focus")

    def test_disabled_by_default(self):
        for profile in ("rotate", "daily"):
            out = select([row(1, "Painting release")], profile=profile)
            self.assertEqual(len(out["cards"]), 1)
            self.assertNotIn("reserve", out["diagnostics"])
        with self.assertRaises(ValueError):
            select([], profile="unsupported")
