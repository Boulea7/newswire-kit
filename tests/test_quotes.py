import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

from newswire.quotes import compare, identify, main, snapshot


def row(key="abc123", price="¥1,234", model="华硕 RTX 5060 Ti 星砂 双扇 16G",
        spec="16GB GDDR7", extra=""):
    return (f'<tr><td><a href="/p/gpu-{key}.html">{model}</a><em>{spec}</em></td>'
            f'<td class="t-price">{price}</td>{extra}</tr>')


def page(day, rows):
    return f'<p>批发渠道 未税 2026-01-{day:02}</p><table>{rows}</table>'.encode()


def capture(day, *rows):
    return snapshot(page(day, "".join(rows)), f"2026-01-{day:02}T00:30:00+08:00")


class QuotesTests(unittest.TestCase):
    def test_local_cli(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as buffer:
            first = Path(folder) / "a.html"
            second = Path(folder) / "b.html"
            first.write_bytes(page(1, row()))
            second.write_bytes(page(3, row(price="￥1,200", extra="<td>↑99</td>")))
            main([str(first), str(second), "--previous-at", "2025-12-31T16:30:00Z",
                  "--current-at", "2026-01-03T12:00:00+08:00"])
            result = json.loads(buffer.getvalue())
        self.assertEqual(result["days"], 2)
        self.assertEqual(result["items"][0]["delta"], -34)
        self.assertEqual(result["basis"], "wholesale_ex_tax")
        self.assertEqual(result["coverage"]["down"], 1)

    def test_coverage(self):
        old = capture(1, row(), row("down01"), row("same01"), row("gone01"), row("sold01"))
        new = capture(2, row("same01"), row("down01", "¥1100"), row(price="¥1400"),
                      row("new001"), row("sold01", extra="<td>缺货</td>"))
        result = compare(old, new)
        self.assertEqual(result["counts"], dict(up=1, down=1, flat=1, missing_current=1,
                                               missing_previous=1, out_of_stock=1))
        self.assertEqual(result["coverage"], dict(up=1, down=1, flat=1, matched=3,
                                                current_rows=5, current_urls=5,
                                                union_urls=6, current_priced=4))

    def test_reject_doubtful(self):
        for label in ("RTX5060Ti 星砂双扇", "华硕5060TI 8G 双扇", "华硕5060TI/5070 双扇",
                      "华硕影驰5060TI 双扇", "华硕5060TI 双扇 三风扇", "华硕5060TI",
                      "华硕5060TI 工包 双扇", "华硕5060TI SUPER 双扇", "华硕RX5060TI 双扇"):
            with self.subTest(label=label):
                sample = capture(1, row(model=label))["rows"][0]
                self.assertIsNone(sample["price"])
                self.assertIn("reason", sample)
        for price in ("¥0", "¥1,23", "¥-2", "¥1起", "¥1-2", "待询"):
            self.assertIsNone(capture(1, row(price=price))["rows"][0]["price"])

    def test_desktop_card_scope(self):
        for label in ("笔记本电脑", "Laptop GPU", "游戏本", "移动版", "移动显卡", "Mobile GPU",
                      "Max-Q", "Notebook", "适用笔记本和台式机的通用配件", "显卡支架", "仅背板"):
            with self.subTest(label=label):
                bad = row().replace("星砂", "星砂 " + label)
                current = capture(2, bad, row("normal"))
                self.assertEqual(current["counts"], {"non_desktop_card": 1, "priced": 1})
                self.assertIsNone(current["rows"][0]["price"])
                self.assertIsNone(compare(capture(1, row()), current)["items"][0]["delta"])
        for bad in (row(spec="16GB GDDR7 Laptop"), row(extra="<td>移动版</td>"),
                    "<caption>游戏本</caption>" + row(), row(extra='<td><img alt="移动显卡"></td>')):
            self.assertEqual(capture(1, bad)["coverage"]["priced"], 0)
        for title in ("星砂 游戏显卡", "星砂 游戏卡", "星砂 GAMING", "星砂 显卡本体", "星砂 全新未拆封"):
            self.assertEqual(capture(1, row().replace("星砂", title))["coverage"]["priced"], 1)

    def test_used_condition_and_sealed_stock(self):
        for label in ("99新", "95 新", "九成新", "闲置自用", "拆机显卡本体", "拆封", "展示样机",
                      "全新未拆 99新", "全新包装 翻新卡", "已拆包", "样卡"):
            with self.subTest(label=label):
                result = capture(1, row().replace("星砂", "星砂 " + label))["rows"][0]
                self.assertEqual(result["reason"], "condition")
                self.assertIsNone(result["price"])
        for label in ("全新未拆", "全新未拆封", "全新未拆箱"):
            result = capture(1, row(extra=f"<td>{label}</td>"))["rows"][0]
            self.assertEqual(result["condition"], "new_marked")
            self.assertEqual(result["price"], 1234)
        self.assertEqual(identify("华硕 RTX5060 全新未拆封 显卡本体", "8GB"), {"reason": "variant"})

    def test_stock_and_currency_inside_model(self):
        for text, reason in (("库存为0 现货", "out_of_stock"), ("不配送 有货", "incomparable_terms"),
                             ("100USD", "incomparable_terms"), ("台币", "incomparable_terms")):
            with self.subTest(text=text):
                self.assertEqual(capture(1, row().replace("星砂", "星砂 " + text))["counts"], {reason: 1})

    def test_identity(self):
        self.assertEqual(identify("影驰5090D V2 雪山水冷", "24GB")["chip"], "RTX 5090DV2")
        self.assertEqual(identify("微星RX9070 GRE 流沙三风扇", "12GB")["chip"], "RX 9070GRE")
        old = capture(1, row())
        for variant in (row().replace("双扇", "三风扇"), row().replace("华硕", "微星"),
                        row().replace("16G", "8G"), row(extra="<td>全新</td>"),
                        row(spec="16GB GDDR6")):
            self.assertEqual(compare(old, capture(2, variant))["counts"], {"variant_changed": 1})
        self.assertEqual(compare(old, capture(2, row(extra="<td>二手</td>")))["counts"], {"condition": 1})

    def test_shop(self):
        shop = row(extra='<td class="shop">甲</td>')
        other = shop.replace("甲", "乙")
        old = capture(1, shop)
        self.assertEqual(compare(old, capture(2, other))["counts"], {"shop_changed": 1})
        item = compare(old, capture(2, shop, other))["items"][0]
        self.assertEqual(item["status"], "ambiguous_shop_or_duplicate")
        self.assertIsNone(item["current"][0]["price"])
        self.assertIsNone(item["delta"])
        self.assertEqual(capture(2, shop.replace("甲", "甲/乙"))["rows"][0]["reason"], "ambiguous_shop")

    def test_non_current_markup(self):
        for price in ("<del>¥1100</del>", "<s>¥1100</s>", "<strike>¥1100</strike>",
                      '<span style="text-decoration: line-through">¥1100</span>',
                      '<span class="old-price">¥1100</span>', "<b hidden>¥1100</b>"):
            with self.subTest(price=price):
                item = compare(capture(1, row()), capture(2, row(price=price)))["items"][0]
                self.assertEqual(item["status"], "invalid_markup")
                self.assertIsNone(item["current"][0]["price"])
                self.assertIsNone(item["delta"])
        self.assertEqual(capture(1, row(price="<strong>￥1100</strong>"))["coverage"]["priced"], 1)

    def test_row_terms(self):
        for note in ("会员专享价", "仅预售定金", "本款含税", "日元", "券后价", "起订10件",
                     "Members only", "Pre-order deposit", "VAT included", "JPY", "USD",
                     "two for one", "¥1600", "三风扇", "另一个卖家"):
            with self.subTest(note=note):
                bad = row(price="¥1100", extra=f"<td>{note}</td>")
                old = capture(1, bad, row("normal"))
                self.assertEqual(old["coverage"]["priced"], 1)
                item = compare(old, capture(2, row()))["items"][0]
                self.assertEqual(item["status"], "previous_incomparable_terms")
                self.assertIsNone(item["delta"])
        for note in ("used", "open-box", "Refurbished", "非全新", "官翻"):
            self.assertEqual(capture(1, row(extra=f"<td>{note}</td>"))["counts"], {"condition": 1})
        self.assertEqual(capture(1, row(extra="<td>Sold out</td>"))["counts"], {"out_of_stock": 1})

    def test_shared_terms(self):
        for header in ("价格（含税）", "会员价", "价格（日元）", "Deposit", "Price (JPY)", "Tax incl."):
            html = page(1, f"<tr><th>{header}</th></tr>" + row()
                        + "</table><table>" + row("normal"))
            with self.subTest(header=header):
                self.assertEqual(snapshot(html, "2026-01-01T12:00:00Z")["counts"],
                                 {"incomparable_terms": 1, "priced": 1})
        for note in ("<caption>券后</caption>", "<tr><td>Pre-order only</td></tr>"):
            self.assertEqual(capture(1, row(), note)["coverage"]["priced"], 0)
        self.assertEqual(snapshot(page(1, row()) + b"All prices in JPY",
                                  "2026-01-01T12:00:00Z")["coverage"]["priced"], 0)

    def test_site_terms_prevent_false_price_drops(self):
        old = capture(1, row(price="¥2100"))
        for note in ("满2000减100", "满 ￥２０００-１００", "10件以上", "仅限北京", "月供", "12期", "团购价"):
            with self.subTest(note=note):
                raw = f"<p>{note}</p>".encode() + page(2, row(price="¥2000"))
                new = snapshot(raw, "2026-01-02T12:00:00Z")
                item = compare(old, new)["items"][0]
                self.assertEqual(item["status"], "incomparable_terms")
                self.assertIsNone(item["delta"])
        good = row(spec="16GB GDDR7 128bit")
        self.assertEqual(capture(2, good)["coverage"]["priced"], 1)

    def test_terms_in_attributes_and_changed_condition(self):
        for html in (row().replace('class="t-price"', 'class="t-price" data-currency="JPY"'),
                     '<tr><th title="会员专享">价格</th></tr>' + row(),
                     row(extra='<td><img alt="订金"></td>')):
            self.assertEqual(capture(1, html)["coverage"]["priced"], 0)
        old = capture(1, row())
        for html in (row(extra="<td>NEW</td>"), "<caption>全新</caption>" + row()):
            self.assertEqual(compare(old, capture(2, html))["counts"], {"variant_changed": 1})

    def test_ambiguous_identity_and_source(self):
        for model, spec in (("华硕 GTX 5060 DUAL 8GB", ""), ("华硕 RTX 5060 DUAL", "8G or 16G"),
                            ("华硕 RTX 5060 DUAL 8GB", "Ti"), ("华硕 RTX 5060 BLACK 8GB", ""),
                            ("华硕 5060 DUAL 8GB", "随机发货"), ("华硕 5060 DUAL 8GB", "4.8GB"),
                            ("华硕 5060 DUAL 8GB", "open box"), ("华硕 5060 DUAL", "8GB JPY")):
            with self.subTest(model=model, spec=spec):
                self.assertIn("reason", identify(model, spec))
        for field, value in (("currency", "JPY"), ("basis", "retail"), ("source", "other")):
            with self.assertRaises(ValueError):
                compare(capture(1, row()), dict(capture(2, row()), **{field: value}))

    def test_single_stale_archive(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as buffer:
            file = Path(folder) / "one.html"
            file.write_bytes(page(1, row()))
            main([str(file), "--current-at", "2026-01-01T20:00:00Z"])
            result = json.loads(buffer.getvalue())
        self.assertEqual(result["lag_days"], 1)
        self.assertEqual(result["coverage"], {"rows": 1, "urls": 1, "priced": 1})
        with self.assertRaises(ValueError):
            capture(1, row() + "更新2条显卡渠道报价")

    def test_provenance(self):
        for html in (page(2, row()), page(1, ""), page(1, row().replace("/p/", "https://example.org/p/")),
                     page(1, row()).replace("未税".encode(), b"<script>\xe6\x9c\xaa\xe7\xa8\x8e</script>")):
            with self.assertRaises(ValueError):
                snapshot(html, "2026-01-01T01:00:00Z")
        with self.assertRaises(ValueError):
            snapshot(page(1, row()), "2026-01-01T01:00:00")
        with self.assertRaises(ValueError):
            compare(capture(1, row()), capture(1, row()))

    def test_category_scope_and_ambiguous_navigation(self):
        html = (
            '<p>批发渠道 未税 2026-01-01</p>'
            '<a class="chip" href="#b9">二手充新显卡<i>1</i></a>'
            '<section class="brand" id="b1"><h2>华硕<span>1 款 · ¥1,234~1,234</span></h2>'
            '<table>' + row(model="GEFORCE RTX 5060 Ti 星砂 双扇 16G",spec="16GB GDDR7 / DLSS 4") +
            '</table></section>'
            '<section class="brand" id="b9"><h2>二手充新显卡<span>1 款 · ¥123~1,234</span></h2>'
            '<table>' + row("abc456") + '</table></section>'
        )
        def read(body):
            return snapshot(body.encode(), "2026-01-02T01:00:00+08:00")
        result = read(html)
        self.assertEqual(result["coverage"]["priced"],1)
        self.assertEqual(result["lag_days"],1)
        self.assertEqual(result["rows"][0]["brand_source"],"section")
        self.assertEqual(result["rows"][0]["brand"],"华硕")
        self.assertIsNone(result["rows"][1]["price"])
        with self.assertRaises(ValueError):
            compare(result,read(html))
        for changed in (html.replace("#b9","#b0"), html.replace("<i>1","<i>2"),
                        html.replace('id="b1"', 'id="b1" title="会员价"'),
                        html.replace("GEFORCE","微星 GEFORCE"),
                        html.replace("华硕<span>1","华硕<span>2"),
                        html + "<p>全场二手</p>"):
            self.assertEqual(read(changed)["coverage"]["priced"],0)

    def test_unambiguous_architecture_annotations(self):
        self.assertEqual(identify("微星 RTX 5070 12G GAMING TRIO 黑","12GB GDDR7 / DLSS 4")["memory_gb"],12)
        model = "双敏 RTX 5050 暴雪 8GD6 白色双风扇"
        self.assertEqual(identify(model,"8GB GDDR6 / DLSS 4")["memory_gb"],8)
        for spec in ("8GB GDDR7","8GB GDDR6 / 16GB","8GB GDDR6 / DLSS 4 / 16GB",
                     "8GB GDDR6 / DLSS 4 会员价", "8GB GDDR6 / DLSS 4|6"):
            self.assertIn("reason",identify(model,spec))
        self.assertIn("reason",identify(model+" / 双风扇","8GB GDDR6"))


    def test_conflicting_sections_aliases_and_display_range(self):
        html = ('<p>批发渠道 未税 2026-01-01</p>'
                '<a class="chip" href="#b0">影驰<i>2</i></a>'
                '<section class="brand" id="b0"><h2>影驰<span>2 款 · ¥1,000~2,000</span></h2>'
                '<table>' + row(model="GEFORCE RTX 5060 Ti 星砂 双扇 16G") +
                row("abc125", model="影驰5060 Ti 星砂 双扇 16G") + '</table></section>')
        def read(text):
            return snapshot(text.encode(),"2026-01-02T01:00:00+08:00")
        result = read(html)
        self.assertEqual(result["coverage"]["priced"],2)
        self.assertEqual(result["possible_aliases"],[{"urls":[r["url"] for r in result["rows"]],
                                                      "distinct_prices":1}])
        for changed in (html.replace("影驰<i>", "微星<i>"), html.replace("影驰<span>", "微星<span>"),
                        html.replace("影驰5060", "微星5060")):
            self.assertEqual(read(changed)["coverage"]["priced"],0)
        first = read(html.replace("¥1,234","¥999",1))["rows"][0]
        self.assertEqual(first["quoted_price"],999)
        self.assertIsNone(first["price"])
        self.assertEqual(first["reason"],"outside_section_range")

    def test_incompatible_values(self):
        for label in ("GDDR6","GDDR6X","租赁","月租","押金","租用","RENTAL"):
            self.assertIsNone(capture(1,row().replace("星砂",label+"星砂"))["rows"][0]["price"])
        for label in ("全新风扇", "全新包装", "NEW COOLER"):
            self.assertEqual(capture(1,row().replace("星砂",label+"星砂"))["rows"][0]["condition"],
                             "unspecified")

