"""No network access. Prices and links in these fixtures are invented."""
import hashlib
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest

from newswire import promotion_sections as promo

ZOL = "https://diy.zol.com.cn/1/2026.html"
YES = "https://diy.yesky.com/2/2026.shtml"
SINA = "https://finance.sina.com.cn/roll/2026-06-18/doc-testing2026.shtml"
TAKEN = "2026-06-18T12:00:00+08:00"
STOP = "2026-06-18T19:00:00+08:00"
JD = ["京东旗舰店", "限时抢购时间：6.16-6.18", "每满80减10", "RTX5070Ti X3 样例 16G",
      "原价：999元，券后：xxxx", "链接：https://item.jd.com/1.html?private=ignored"]
DY = ["抖音旗舰店", "限时抢购时间：6.18-6.20", "满300减20", "RTX 5060Ti 8G演示",
      "原价：888元，券后xxxx", "链接：https://v.douyin.com/demolink/"]


def lines(data):
    return promo.section_rows([promo.tidy(r) for r in data], date(2026, 6, 18))


def sample(data, url=ZOL):
    attr = {ZOL: 'itemprop="articleBody"', YES: 'class="article_infor"', SINA: 'id="artibody"'}[url]
    header = ('<meta property="article:published_time" content="2026-06-18T08:12:10+08:00"/>'
              if url == ZOL else '<span class="date">2026年06月18日 08:12</span>')
    paras = "".join(f"<p>{part}</p>" for part in data)
    return (f"<title>演示_{url[8:11]}</title>{header}<p>原价：1元</p>"
            f"<div {attr}>{paras}</div>").encode("utf-8" if url == SINA else "gb18030")


def page(data, url=ZOL):
    return promo.parse(sample(data, url), url, TAKEN, STOP)


class Sections(unittest.TestCase):
    def test_reposted_sections_and_no_checkout(self):
        jd, dy = page(JD+DY), page(JD+DY, YES)
        report = promo.review([jd, dy])
        self.assertEqual((report["raw_rows"], len(report["leads"])), (4, 2))
        self.assertEqual(report["verified_checkout"], 0)
        first, second = report["leads"]
        self.assertEqual((first["model"], first["gb"], first["edition"]), ("RTX5070TI", 16, "X3样例"))
        self.assertEqual((first["platform"], first["ends"], first["list_fen"]), ("jd", "2026-06-18", 99900))
        self.assertEqual((second["platform"], second["starts"], second["list_fen"]), ("dy", "2026-06-18", 88800))
        self.assertEqual(second["refs"][0]["paragraphs"], [10, 11, 12])
        for product in report["leads"]:
            self.assertIsNone(product["advertised_after_fen"])
            self.assertIsNone(product["store_id"])
            self.assertIsNone(product["checkout_fen"])
        for field in ("demolink", "item.jd", "private", "ignored"):
            self.assertNotIn(field, json.dumps(report))

    def test_stated_conditional_is_not_paid(self):
        rec = lines(DY[:-2] + ["原价：888.08元，券后：820.22元", DY[-1]])[0][0]
        self.assertEqual(rec["advertised_after_fen"], 82022)
        self.assertEqual(rec["list_fen"], 88808)
        self.assertIsNone(rec["checkout_fen"])
        self.assertFalse(lines(DY[:-2] + ["原价：888元，券后：999元", DY[-1]])[0])

    def test_scope_and_time_are_required(self):
        for seq in (DY[1:], DY[:1]+DY[2:], JD + ["抖音旗舰店"] + DY[-3:],
                    JD + ["拼多多品牌活动"] + JD[-3:], JD + ["抖音/天猫链接"] + JD[-3:],
                    JD + ["用券时间：6月19日"] + JD[-3:]):
            with self.subTest(seq=seq):
                self.assertEqual(len(lines(seq)[0]), 1 if seq[:1] == JD[:1] else 0)
        for dates in ("6.1-5.31", "6.18-6.31", "2.1-2.3", "6.18-7.30", "12.31-1.2"):
            self.assertFalse(lines([DY[0], "限时抢购时间："+dates, *DY[2:]])[0])

    def test_unsupported_edition_or_price(self):
        for model in ("RX9070GRE试售", "RTX 5070 12G 16G", "RTX5080/5070 16G", "RTX5060Ti 8G起售",
                      "RTX 5070 12G 赠品", "RTX5060 8G", "RTX 5060 样例或演示8G", "整机 RTX5070 X3 8G"):
            self.assertFalse(lines(DY[:3]+[model]+DY[-2:])[0], model)
        for price in ("满888减100", "最高立减 1200 元", "原价：999元起", "原价：999元，券后：xx元至850元"):
            self.assertFalse(lines(DY[:-2]+[price, DY[-1]])[0], price)
        self.assertFalse(lines(DY[:-1])[0])

    def test_links_do_not_transfer_across_markets(self):
        for end in (JD[-1], "链接：https://v.douyin.com.fake.example/demo",
                    "链接：https://v.douyin.com/", "链接：https://v.douyin.com@other.example/demo"):
            self.assertFalse(lines(DY[:-1]+[end])[0])

    def test_store_heading_missing_or_hidden(self):
        for extra in ("<script>抖音旗舰店</script>", '<span hidden>抖音旗舰店</span>', ""):
            self.assertFalse(page([extra]+DY[1:])["windowed_items"])
        self.assertFalse(page([*DY[:4], '<span hidden>原价：1元</span>', DY[-1]])["windowed_items"])

    def test_missing_price_is_explicit(self):
        obj = page(["抖音商城：最高立减500元", "满5000减500", "天猫：满1000减100",
                    "RTX 5060Ti 8G演示", "抖音/天猫链接：", DY[-1]], SINA)
        report = promo.review([obj])
        self.assertEqual(report["no_rows"], [0])
        self.assertFalse(report["leads"])

    def test_conflicting_advertisements_are_quarantined(self):
        report = promo.review([page(JD), page(JD[:-2]+["原价：1080元", JD[-1]], YES)])
        self.assertFalse(report["leads"])
        self.assertEqual(len(report["conflicts"]), 1)

    def test_late_wrong_or_ambiguous_input(self):
        for u, at in ((ZOL+"?x=1", TAKEN), (ZOL.replace("diy.", "www."), TAKEN),
                      (ZOL, STOP), (ZOL, "2026-06-17T02:30:00+08:00")):
            with self.assertRaises(ValueError):
                promo.parse(sample(DY), u, at, STOP)
        with self.assertRaises(ValueError):
            promo.parse(sample(JD) * 2, ZOL, TAKEN, STOP)

    def test_snapshot_hash_is_mandatory(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            raw = sample(JD)
            (p/"0.html").write_bytes(raw)
            index = p/"manifest.json"
            entry = dict(url=ZOL, sha256=hashlib.sha256(raw).hexdigest(), received=TAKEN)
            index.write_text(json.dumps([entry]))
            self.assertEqual(len(promo.read(index, STOP)), 1)
            (p/"0.html").write_bytes(sample(DY))
            with self.assertRaises(ValueError):
                promo.read(index, STOP)


if __name__ == "__main__":
    unittest.main()
