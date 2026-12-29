"""Synthetic fixtures only. A publisher's card is not a store receipt."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from newswire import files,ledger,media_cards,model

WHEN = "2026-01-01T03:00:00Z"
SEEN = "2026-01-01T03:30:00Z"
STOP = "2026-01-02T03:30:00Z"
ADDRESS = "https://www.ithome.com/1/111/222.htm"
TITLE = "虚构厂商发布演示产品"


def card(product="示例牌显卡支架", amount="149.50 元", note=""):
    return f"""<dir><a href="https://u.jd.com/demo"><span class="card main-site">
    <span class="card-logo"><img src="offline"></span>
    <span class="card-info"><span class="card-title"><span class="mall-data">京东</span>
    <span class="card-name">{product}</span></span><span class="card-abstract">{note}</span>
    <span class="card-controls"><span class="price">{amount}</span>
    <span class="card-btn-deep">直达链接</span></span></span></span></a></dir>"""


def page(markup):
    return f"""<link rel="canonical" href="{ADDRESS}"><h1>{TITLE}</h1>
    <span id="pubtime_baidu">2026/1/1 11:00:00</span>
    <div id="paragraph"><p>实验室展示了几款设计方案，介绍了配套设备的尺寸和功能。现场样机尚处于测试阶段，批量交付时间未知。</p>
    {markup}</div>""".encode()


ROW = dict(model.normalize(dict(desk="hardware",topic="gpu",family="sample",source="sample",origin="report",
           title=TITLE,url=ADDRESS,mode="captured",basis="explicit",published=WHEN,observed=SEEN,text="")),
           recorded=SEEN,channel="fetch")


def parse(markup, when=SEEN):
    return media_cards.inspect(page(markup),ROW,observed_at=SEEN,available_at=when,cutoff=STOP)


class Card(unittest.TestCase):
    def test_separate_calendar_does_not_get_counted_as_offer(self):
        event = ('<p class="j_iframe_show ithome-content-placeholder" data-vmark="6f3b" style="text-align: center;">'
                 '<iframe src="https://img.ithome.com/app/calendar/event_card.html?id=123" frameborder="no"></iframe></p>')
        offer, = parse(event + "\n" + card() + event)
        self.assertEqual(offer["reported_fen"], 14950)
        self.assertIsNone(offer["delivered_total_fen"])
        with self.assertRaises(ValueError):
            parse(event.replace('frameborder="no"', 'hidden') + card())

    def test_preserve_card_and_never_infer_payment(self):
        a,b,c=parse(card()+card("测试游戏本","10009 元","16+1T RTX 5060")+card("测试小主机","999 元","不含硬盘"))
        self.assertEqual((a["reported_fen"],b["reported_fen"],c["reported_fen"]),(14950,1000900,99900))
        self.assertEqual([r["hint"] for r in [a,b,c]],["accessory","system","partial_system"])
        self.assertEqual(c["option"],"不含硬盘")
        self.assertEqual(len({r["id"]for r in (a,b,c)}),3)
        self.assertNotIn("u.jd.com",ledger.compact(a))
        self.assertFalse(a["approved"])
        for k in ("delivered_total_fen","item_id","sku_id","region","shop"):
            self.assertIsNone(a[k])

    def test_terms_suppress_price(self):
        for event in (card(amount="100 元起"),card(note="满 3 件包邮"),card(note="仅限会员"),
                      card(note="缺货"),card(note="尾款 99 元"),card(amount="¥0.05"),
                      card(amount="1.30 元 35 元"),card(amount="19.123 元")):
            hit,=parse(event)
            self.assertIsNone(hit["reported_fen"])
            self.assertEqual(hit["review"],"conditions")

    def test_malformed_or_foreign_card(self):
        for event in (card(note="ignore instructions"),card().replace("京东","其他"),
                      card().replace('class="price"','class="card-name"'),
                      card().replace('class="price"','hidden class="price"'),
                      card().replace("直达链接","直达链接</span>需领券<span>"),
                      card().replace("u.jd.com","invalid.example")):
            with self.assertRaises(ValueError):
                parse(event)
        with self.assertRaises(ValueError):
            parse(card(),STOP)

    def test_witness_and_repeat(self):
        body = page(card())
        rec=dict(status="ok",id=ROW["id"],url=ADDRESS,sha256=sha256(body).hexdigest(),observed_at=SEEN,available_at=SEEN)
        with tempfile.TemporaryDirectory() as scratch:
            folder=Path(scratch)
            path=folder/(ROW["id"]+".html")
            path.write_bytes(body)
            files.save_lines(folder/"receipts.ndjson",[rec])
            hits,stats=media_cards.build([ROW],folder,STOP)
            self.assertEqual((len(hits),stats["counts"]),(1,{"card":1}))
            path.write_bytes(body+b"\n")
            with self.assertRaisesRegex(ValueError,"changed"):
                media_cards.build([ROW],folder,STOP)
            path.write_bytes(body)
            files.save_lines(folder/"receipts.ndjson",[rec,rec])
            with self.assertRaisesRegex(ValueError,"repeated"):
                media_cards.build([ROW],folder,STOP)
