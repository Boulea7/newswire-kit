"""Offline, synthetic tests for the bounded public search and replay command."""
from datetime import datetime, timedelta, timezone
import hashlib
import html
import io
import json
from pathlib import Path
from contextlib import redirect_stdout
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl

from newswire import public_prices as pp, display_cards as dc

BASE_TIME = datetime(2026, 12, 28, 4, tzinfo=timezone(timedelta(hours=8)))
AT = BASE_TIME.isoformat()
CUTOFF = BASE_TIME.replace(hour=22).isoformat()
Q = pp.plan("pilot", "all")[0]
RULES = b"User-agent: *\nDisallow: /out/\n"


def card(number, price=1520, title="EXAMPLE RTX 5070 12GB desktop 显卡"):
    model = dict(platform="tb", shop="A" + str(number), title=title, spec="", stale=False,
                 ambiguous=False, observed="2026-12-28 03:59", price=price,
                 url=f"/out/a_{number}?source=deals")
    return f"""<article class="quote-card">
    <span class="tag">淘宝 / 天猫</span><span class="quote-source">平台采集</span>
    <span class="quote-card-price">¥{price} 展示价</span><span class="quote-card-title">{title}</span>
    <div class="quote-details"><span>店铺：A{number}</span><span>采集：{model['observed']}</span></div>
    <a data-buy-link data-platform="tb" data-product-label="{title}" href="{model['url']}">去购买</a>
    <input data-product="{html.escape(json.dumps(model))}"></article>"""


def pager(n=1, total=2, href=None):
    path = href or "/deals?" + Q + "&page=" + str(n + 1)
    link = f'<a href="{html.escape(path)}">下一页 →</a>' if n < total else ""
    return f'<nav class="pager" aria-label="搜索结果翻页"><span>{n} / {total}</span>{link}</nav>'


def body(q, cards="", count=0, nav="", extra=""):
    params = {"kw": "", "platform": "", **dict(parse_qsl(q))}
    form = '<form action="/deals" method="get" class="search-tools">'
    for k, v in params.items():
        if k in ("kw", "category"):
            form += f'<input name="{k}" value="{v}">'
        elif k != "page":
            form += (f'<select name="{k}"><option value="">不限</option>'
                     f'<option value="{v}" selected>测试</option></select>')
    form += extra + "</form>"
    related = pager(href="/deals?related_page=2#related-products").replace("搜索结果", "相关商品")
    return (f"<title>公开测试</title>{form}<span>{count} 条报价线索</span>{cards}{nav}{related}").encode()


def read(blob, q=Q):
    entry = dict(url=dc.BASE + "/deals?" + q, query=q, received_utc=AT, available=AT)
    return pp.read_page(blob, entry, CUTOFF)


class ReadPages(unittest.TestCase):
    def test_index_only_repeats_groups_with_different_displays(self):
        for prices, expected in (((1520, 1550), [["0:0", "0:1"]]), ((1500, 1500), [])):
            cards = "".join(card(i, p, "同文案 RTX 5070 12GB 显卡") for i, p in enumerate(prices))
            page = read(body(Q, cards, 2))[0]
            out = pp.short_index(pp.summarize([page], {Q: [(0, False)]}))
            self.assertEqual(out.get("different_display_refs", []), expected)
            self.assertEqual(out["counts"]["selected"], 1)
            self.assertEqual(out["counts"]["repeated"], 1)
            self.assertNotIn("同文案", str(out))
            self.assertNotIn("1520", str(out))
            self.assertNotIn("1550", str(out))

    def test_different_displays_beyond_slot(self):
        cards = card(1, 1510, "首条 RTX 5070 12GB 显卡")
        cards += card(2, 1550, "另一款 RTX 5070 12GB 显卡") + card(3, 1580, "另一款 RTX 5070 12GB 显卡")
        page = read(body(Q, cards, 3))[0]
        out = pp.short_index(pp.summarize([page], {Q: [(0, False)]}, limit=1))
        self.assertEqual(out["picks"], {"RTX5070": ["0:0"]})
        self.assertEqual(out["different_display_refs"], [["0:1", "0:2"]])

    def test_no_network_plan_and_fixed_catalog(self):
        with patch.object(pp.quote_http, "_get_checked", side_effect=AssertionError), redirect_stdout(io.StringIO()) as fp:
            self.assertEqual(pp.main([]), 0)
            self.assertFalse(json.loads(fp.getvalue())["online"])
        for name in pp.SETS:
            planned = pp.plan(name, "all")
            self.assertEqual(len(planned), len(set(planned)))
        for field in ("dy", "https://invalid.example/", "any"):
            with self.assertRaises(ValueError):
                pp.plan("all", field)
        for level in (True, 0, 4):
            with self.assertRaises(ValueError):
                pp.check_limits(level, CUTOFF)
        with self.assertRaises(ValueError):
            pp.check_limits(1, "2026-12-28T22:00:00")

    def test_related_links_are_not_main_results(self):
        self.assertIsNone(read(body(Q))[1])
        page, q = read(body(Q, card(1), 2, pager()))
        self.assertEqual(q, Q + "&page=2")
        self.assertEqual(page["page_cards"], 1)
        self.assertIsNone(read(body(q, card(2), 2, pager(2)), q)[1])
        hidden = "<script>" + pager() + "</script>"
        self.assertIsNone(read(body(Q, nav=hidden))[1])

    def test_changed_or_duplicated_page_rejected(self):
        for href in ("//evil.example/deals?" + Q + "&page=2", "/out/a", "/deals?" + Q + "&page=3",
                     "/deals?" + Q + "&page=2&page=2", "/deals?" + Q + "&page=2#related-products",
                     "/deals?" + Q + "&page=2&kw=0", "/deals?" + Q.replace("5070", "5080") + "&page=2"):
            with self.subTest(href=href), self.assertRaises(ValueError):
                read(body(Q, card(1), 2, pager(href=href)))
        for markup in (pager(2), pager() + pager(), pager().replace("<a ", "<a hidden "),
                       pager().replace("1 / 2", "0 / 0"), pager().replace("下一页", "其他")):
            with self.assertRaises(ValueError):
                read(body(Q, card(1), 2, markup))
        with self.assertRaises(ValueError):
            read(body(Q, card(1), 2), Q + "&page=2")

    def test_query_and_platform_echo(self):
        pdd = pp.plan("pilot", "pdd")[0]
        for blob in (body(Q), body(pdd, card(1), 1), body(pdd.replace("5070", "5080")),
                     body(pdd, extra='<input name="min" value="10">'),
                     body(pdd, extra='<input name="kw" value="RTX 5070">')):
            with self.assertRaises(ValueError):
                read(blob, pdd)
        page = read(body(Q, extra='<input name="p_socket" value="1700">'))[0]
        self.assertEqual(page["automatic_filters"], {"p_socket": "1700"})

    def test_capacity_gate_and_pending_count(self):
        pending = "<h2>17 条相关商品 · 待核价</h2><h3>相关商品 · 17 条待核对规格与价格</h3>"
        gate = "<span>请先选择总容量</span>"
        for text, hits, held in ((pending, 0, 17), (gate, None, None)):
            page = dc.extract(text.encode(), dc.BASE + "/deals?" + Q, AT, AT, CUTOFF)
            self.assertEqual((page["reported_hits"], page["pending_spec"]), (hits, held))
            self.assertEqual(page["cards"], [])
        for text in (pending.replace("17", "18", 1), pending + card(3), gate + pending):
            with self.assertRaises(ValueError):
                dc.extract(text.encode(), dc.BASE + "/deals?" + Q, AT, AT, CUTOFF)

    def test_pause_expands_beyond_limit_and_does_not_hide_other_capacity(self):
        cards = "".join(card(i, amount, f"示例{i} RTX 5070 12GB 显卡")
                        for i, amount in enumerate((1200, 1100, 2400)))
        cards += card(3, 1800, "示例 RTX 5070 16GB 显卡")
        page = read(body(Q, cards, 4))[0]
        out = pp.summarize([page], {Q: [(0, False)]}, limit=1)
        self.assertEqual([r["ref"] for r in out["paused"]], [[0, 0], [0, 1], [0, 2]])
        self.assertEqual(out["picks"]["RTX5070"][0]["ref"], [0, 3])
        self.assertEqual(out["omitted"], {})
        self.assertEqual(out["publishable_prices"], 0)
        self.assertNotIn("display_fen", str(out["paused"]))

    def test_accounting_and_description_clusters_before_limit(self):
        cards = card(0) + card(1, 1550)
        cards += card(2, 1520, "示例 RTX 5070 12GB OC 显卡")
        cards += card(3, 1520, "示例 RTX 5070 12GB 白色显卡")
        cards += card(4, 500, "百补 RTX 5070 12GB 显卡")
        cards += card(5, 800, "索泰 RTX 5070 12GB 游戏卡")
        cards += card(6, 88888, "占位 RTX 5070 16GB 显卡")
        page = read(body(Q, cards, 7))[0]
        page["cards"].append(dict(page["cards"][0], title="多选", link_fingerprint="extra",
                                  hold=["multiple_options", "price_type"]))
        out = pp.summarize([page], {Q: [(0, False)]})
        self.assertEqual(out["duplicate_refs"], [[[0, 0], [0, 1]]])
        self.assertEqual([r["ref"] for r in out["picks"]["RTX5070"]], [[0, 0], [0, 2]])
        self.assertEqual(out["second_look"], [dict(ref=[0, 5], reason="board_cue")])
        self.assertEqual(out["conditional"][0]["ref"], [0, 4])
        self.assertEqual(out["paused"][0]["ref"], [0, 6])
        keys = ("same_date", "page_held_on_date", "same_day", "filtered", "candidates",
                "selected", "conditional", "pause", "limited", "repeated")
        self.assertEqual([out["screening"][k] for k in keys], [8, 1, 7, 1, 6, 2, 1, 1, 1, 1])
        self.assertEqual(out["verified_checkout"], 0)

    def test_index_shows_paused_families_without_quoting_prices(self):
        cards = card(0, 88888) + card(1, 700, "百补 RTX 5070 显卡 16GB")
        cards += card(2, 900, "索泰 RTX 5070 16GB 游戏卡")
        page = read(body(Q, cards, 3))[0]
        report = pp.summarize([page], {Q: [(0, True)]})
        out = pp.short_index(report)
        self.assertEqual(out["paused"], {"RTX5070": ["0:0"]})
        self.assertEqual(out["conditional"], {"RTX5070": ["0:1"]})
        self.assertEqual(out["second_look"], ["0:2"])
        self.assertEqual(out["issues"]["page_cap"], 1)
        self.assertEqual(out["counts"]["selected"], 0)
        self.assertEqual(out["platforms"]["dy"], 0)
        self.assertFalse(out["picks"])
        for word in ("88888", "display_fen", "索泰", "http"):
            self.assertNotIn(word, str(out))

    def test_conflict_preserves_all_observations(self):
        group = [read(body(Q, card(1, amount), 1))[0] for amount in (1550, 1650)]
        r = dc.report(group)["rows"][0]
        self.assertEqual(r["hold"], ["conflict"])
        self.assertEqual([o["price_fen"] for o in r["observations"]], [155000, 165000])
        self.assertEqual([o["ref"] for o in r["observations"]], [[0, 0], [1, 0]])
        self.assertFalse(pp.part_queue.shortlist(group)["picks"])


class Capture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name) / "session"
        self.req = []
        self.rules = RULES
        self.failure = None
        self.stamp = BASE_TIME
        for mocker in (patch.object(pp.quote_http, "_get_checked", side_effect=self.reply),
                       patch.object(pp, "now", self.clock),
                       patch.object(pp.time, "sleep", self.advance)):
            mocker.start()
            self.addCleanup(mocker.stop)

    def clock(self):
        self.stamp += timedelta(milliseconds=5)
        return self.stamp.isoformat()

    def advance(self, sec):
        self.stamp += timedelta(seconds=round(sec, 2))

    def reply(self, url, *, result_query):
        self.req.append((url, result_query))
        if url == pp.RULES:
            return self.rules, "text/plain", ""
        self.assertEqual(url, dc.BASE + "/deals")
        if self.failure:
            if isinstance(self.failure, Exception):
                raise self.failure
            return self.failure, "text/html", ""
        if result_query == Q:
            return body(Q, card(1), 2, pager()), "text/html", ""
        if result_query == Q + "&page=2":
            return body(result_query, card(2), 2, pager(2)), "text/html", ""
        return body(result_query), "text/html", ""

    def take(self, depth=2):
        return pp.capture(self.dir, "pilot", "all", depth, CUTOFF)

    def test_replay_after_first_pages(self):
        ans = self.take()
        self.assertEqual(ans["state"], "complete")
        self.assertEqual([q for _, q in self.req], [None, *pp.plan("pilot", "all"), Q + "&page=2"])
        n = len(self.req)
        pages, ledger = pp.replay(self.dir, ans["sha256"])
        self.assertEqual(len(self.req), n)
        out = pp.summarize(pages, ledger)
        self.assertEqual((out["cards"], out["candidates"], out["verified_checkout"]), (2, 2, 0))
        self.assertEqual(out["queries"][0]["issues"], [])
        self.assertEqual(len(dc.read_manifest(self.dir / "manifest.json", CUTOFF)), 7)
        with redirect_stdout(io.StringIO()) as fp:
            self.assertEqual(pp.main(["--replay", str(self.dir), "--sha256", ans["sha256"], "--brief"]), 0)
            self.assertEqual(json.loads(fp.getvalue())["query_count"], 6)
        self.assertEqual(len(self.req), n)
        with self.assertRaises(FileExistsError):
            self.take()

    def test_source_drift_and_duplicate_link(self):
        page = read(body(Q, card(1), 3, pager()))[0]
        next_page = read(body(Q, card(1), 2, pager(2)), Q + "&page=2")[0]
        summary = pp.summarize([page, next_page], {Q: [(0, True), (1, False)]})
        self.assertEqual(summary["distinct"], 1)
        self.assertEqual(set(summary["queries"][0]["issues"]),
                         {"hit_count_changed", "overlap", "incomplete_or_changed"})

    def test_depth_cap(self):
        out = pp.summarize(*pp.replay(self.dir, self.take(1)["sha256"]))
        self.assertIn("page_cap", out["queries"][0]["issues"])
        self.assertEqual(out["queries"][0]["seen"], 1)

    def test_changed_manifest_and_modified_page(self):
        pin = self.take()["sha256"]
        with self.assertRaises(ValueError):
            pp.replay(self.dir, "0" * 64)
        (self.dir / "01.gz").write_bytes((self.dir / "02.gz").read_bytes())
        with self.assertRaises(ValueError):
            pp.replay(self.dir, pin)

    def test_robots_and_error_stop(self):
        self.rules = b"User-agent: *\nDisallow: /deals\n"
        out = self.take()
        self.assertEqual(len(self.req), 1)
        self.assertEqual(out["state"], "partial")
        with self.assertRaises(ValueError):
            pp.replay(self.dir, out["sha256"])

    def test_throttling_is_not_retried(self):
        self.failure = pp.fetch.FetchError("stop", 429, 360)
        out = self.take()
        self.assertEqual(out["error"]["http"], 429)
        self.assertEqual(out["error"]["retry_after"], 360)
        self.assertEqual(len(self.req), 2)
        self.assertEqual(out["state"], "partial")

    def test_challenge_is_not_saved(self):
        self.failure = b'<title>Blocked</title><meta http-equiv="refresh" content="2">'
        out = self.take()
        self.assertEqual(len(self.req), 2)
        self.assertEqual(out["state"], "partial")
        self.assertFalse((self.dir / "01.gz").exists())

    def test_bad_cadence_and_skipped_pages_fail_even_with_new_pin(self):
        self.take()
        path = self.dir / "manifest.json"
        original = path.read_bytes()
        for change in ("elapsed", "missing", "wrong_request"):
            obj = json.loads(original)
            e = obj["entries"]
            if change == "elapsed":
                e[1]["start_utc"] = e[0]["available"]
            elif change == "missing":
                del e[-1]
                del obj["queries"][-1]
            else:
                e[-1]["url"] = e[1]["url"]
            path.write_bytes(pp.encode(obj))
            with self.assertRaises(ValueError):
                pp.replay(self.dir, hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
