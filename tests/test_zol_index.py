"""Synthetic offline fixtures for the ZOL list index."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from newswire import zol_index as idx

HOST = "https://diy.zol.com.cn"
SOURCE = HOST + "/list.html"
URL = HOST + "/1/101.html"


def item(url=URL, title="样品X23 1TB SSD特惠", summary="", attrs=""):
    return (f'<li><div class="info-mod clearfix"><div class="info-head">'
            f'<a href="{url}" {attrs}>{title}</a></div><p>{summary}</p>'
            '<span class="foot-date">明天 12:00</span></div></li>')


def listing(*items):
    return '<ul class="content-list imglazyload">' + "".join(items) + "</ul>"


def archive(pages):
    # Model the three archive operations used by _pages, with no disk or transport.
    stamp = "2024-02-03T00:00:00+00:00"
    files, requests = {}, []

    def write(name, value):
        files[name] = json.dumps(value).encode()

    write("intent.json", dict(started_at=stamp, targets=list(pages)))
    for i, (url, body) in enumerate([*pages.items(), (HOST + "/robots.txt", "User-agent: *")]):
        html = url in pages
        name = f"{i}.html" if html else "diy.zol.com.cn.robots.txt"
        files[name] = body.encode("gbk")
        requests.append(dict(url=url, start=stamp, end=stamp, status="ok", http=200,
                             mime="text/html" if html else "text/plain",
                             sha256=sha256(files[name]).hexdigest()))
    write("requests.json", requests)
    write("integrity.json", dict(available=stamp, files={k: sha256(v).hexdigest() for k, v in files.items()}))
    return files


class TestIndex(unittest.TestCase):
    def setUp(self):
        self.files = {}
        for mock in (
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "is_symlink", return_value=False),
            patch.object(Path, "iterdir", side_effect=lambda: iter(map(Path, self.files))),
            patch.object(idx.zol, "_read", side_effect=lambda name, *args: self.files[name.name]),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def discover(self, *items, limit=12):
        self.files = archive({SOURCE: listing(*items)})
        return idx.discover([Path("sealed")], limit)["candidates"]

    def test_article_only_and_dedup(self):
        rows = self.discover(item("/1/101_all.html"), item("//diy.zol.com.cn/1/101.html"),
                             item(), item("/1/102_all.html"),
                             item("https://pc.zol.com.cn/1/103.html"),
                             item("https://news.zol.com.cn/1/104.html"))
        self.assertEqual(len(rows), 4)
        self.assertIn(URL, {row["url"] for row in rows})
        self.assertIn(HOST + "/1/102_all.html", {row["url"] for row in rows})
        for row in rows:
            self.assertIsNotNone(idx.zol._SOURCE.fullmatch(row["url"]))

    def test_hostile_links_and_media(self):
        bad = [SOURCE, HOST + "/more/2_1.shtml", "http://diy.zol.com.cn/1/101.html",
               HOST + ".test/1/101.html", HOST + "@other.test/1/101.html",
               HOST + ":443/1/101.html", "///1/101.html", "/1/101_2.html",
               "/1/../1/101.html", "/1/%31.html", "javascript:x", " " + URL,
               URL + "#", URL + "?a=1", URL + "&#10;", URL + "\\test", "//video.zol.com.cn/1/101.html"]
        self.assertEqual(self.discover(*(item(u) for u in bad), item(attrs='href="/1/103.html"'),
                                       item(attrs='onclick="go()"'), item(attrs='title="回放"'),
                                       item(title="X23 1TB SSD特惠直播"), item(summary="点击播放"),
                                       item().replace('class="info-mod', 'class="video info-mod'),
                                       item().replace("</a>", '<span class="live"></span></a>'),
                                       item().replace("</a>", "</a>[视频]"),
                                       item().replace("<li>", '<li class="video-item">'),
                                       item().replace("</a>", '</a><a href="/1/102.html">x</a>'),
                                       "<aside>" + item() + "</aside>"), [])

    def test_main_list_only(self):
        self.files = archive({SOURCE: item() + "<template>" + listing(item()) + "</template>"
                              + listing(item().replace("info-head", "info-pic"), item()[:-5])})
        self.assertEqual(idx.discover([Path("sealed")])["candidates"], [])

    def test_no_publication_or_confirmed_price(self):
        self.files = archive({SOURCE: listing(item(title="样品X23 <em>SSD</em>", summary="到手399元"),
                                              item("/1/102.html", "样品Y55显卡直降100元"),
                                              item("/1/103.html", "样品Z66主板仅售699元"))})
        data = idx.discover([Path("sealed")])
        self.assertEqual(data["evidence"], "listing_only")
        self.assertFalse(data["verified_retail"])
        self.assertNotIn("399", str(data))
        self.assertNotIn("明天", str(data))
        self.assertEqual([row["signal"] for row in data["candidates"]],
                         ["headline_amount", "promotion", "summary_hint"])
        for row in data["candidates"]:
            self.assertFalse({"price", "published", "published_local"} & row.keys())

    def test_rounds_and_limit(self):
        items = [item(f"/1/{n}.html", f"样品X{n} SSD 1TB 499元") for n in range(100, 120)]
        items.extend([item("/1/200.html", "样品DDR5 16GB内存条限时特惠"),
                      item("/1/201.html", "样品显卡排行榜500元"), item("/1/202.html", "手机内存仅999元")])
        rows = self.discover(*items)
        self.assertEqual(len(rows), 12)
        self.assertEqual([row["part"] for row in rows[:2]], ["ssd", "memory"])
        self.assertEqual(rows[:2], self.discover(*items, limit=2))
        for limit in (0, -1, 13, True):
            with self.assertRaises(ValueError):
                self.discover(*items, limit=limit)

    def test_mixed_pages_and_cli(self):
        self.files = archive({SOURCE: listing(item()), HOST + "/more/2_1.shtml": listing(item("/1/102.html")),
                              HOST + "/1/101_all.html": listing(item("/1/103.html"))})
        data = idx.discover([Path("sealed")])
        self.assertEqual(len(data["listings"]), 2)
        self.assertEqual(data["candidates"][0]["listing"], 1)
        with redirect_stdout(StringIO()) as out:
            idx.main(["sealed", "--urls"])
        self.assertEqual(out.getvalue(), HOST + "/1/102.html\n")

    def test_mixed_times_and_absent_pagination(self):
        older = item().replace("明天 12:00", "2001年01月01日 00:00")
        newer = item("/1/102.html").replace("明天 12:00", "2099年12月31日 23:59")
        self.files = archive({SOURCE: listing(older, newer) + '<a href="/more/1_2.shtml">下一页</a>'})
        data = idx.discover([Path("sealed"), Path("again")])
        self.assertEqual([a["url"] for a in data["candidates"]], [URL, HOST + "/1/102.html"])
        self.assertEqual(data["listings"][0]["headline_links"], 2)
        self.assertNotIn("2099", str(data["candidates"]))

    def test_fail_closed_including_late_receipts(self):
        for name in ("0.html", "1.html", "diy.zol.com.cn.robots.txt"):
            self.files = archive({SOURCE: listing(item()), HOST + "/more/2_1.shtml": listing(item())})
            if name == "1.html":
                del self.files[name]
            else:
                self.files[name] += b"x"
            with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                idx.main(["sealed", "--urls"])
            self.assertEqual(out.getvalue(), "")
        self.files = archive({URL: listing(item())})
        with self.assertRaises(ValueError):
            idx.discover([Path("sealed")])
