"""Compare two saved, dated GPU wholesale lists. No network or retail inference."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata

ORIGIN = "https://diannaobaojia.com"
PRODUCT = re.compile(r"/p/gpu-[a-z0-9]{6,24}\.html")
CN = timezone(timedelta(hours=8))
LIMIT = 1_100_000
SOURCE = {"basis": "wholesale_ex_tax", "currency": "CNY", "source": ORIGIN + "/c/gpu.html"}
BRANDS = "华硕 微星 七彩虹 影驰 技嘉 双敏 索泰 耕升 映众 铭瑄 蓝宝石 迪兰 华擎 撼讯 瀚铠 盈通 讯景 万丽 旌宇".split()
# Explicit variants only. Never collapse D/V2, Ti, XT, GRE or memory sizes.
CAPACITIES = {
    "5090": (32,), "5090D": (32,), "5090DV2": (24,), "5080": (16,),
    "5070TI": (16,), "5070": (12,), "5060TI": (8, 16), "5060": (8,),
    "5050": (8,), "9070XT": (16,), "9070": (16,), "9070GRE": (12,),
    "9060XT": (8, 16), "9060": (8,),
}
CHIP = re.compile(r"(?<![A-Z0-9])(?:RTX|RX)?([0-9]{4}(?:D\s*V2|D|TI|XT|GRE)?)(?![0-9])")
MEMORY = re.compile(r"(?<![0-9.])([0-9]{1,3})\s*GB?(?![A-Z0-9])")
NON_CARD = re.compile(
    r"笔记本|游戏本|轻薄本|移动(?:显卡|端|版|平台|工作站|GPU)|移动独显|显卡(?:扩展)?坞|"
    r"显卡(?:支架|转接线|延长线|保护套|散热垫)|通用配件|仅(?:风扇|背板|外壳|散热器)|"
    r"LAP[ -]?TOP|NOTE[ -]?BOOK|MAX[ -]?Q|(?<![A-Z])MOBILE(?![A-Z])")
USED = re.compile(r"闲置|自用转让|准新|九九新|九五新|样机|展示卡|样卡|拆机|(?<!未)拆(?:封|包|箱)|已拆|翻修|翻包|回收卡|"
                  r"(?<!\d)(?:[1-9]\d?|9{3})\s*(?:成|%)?新|"
                  "二手|冲新|充新|矿|工包|裸包|维修|翻新|返修|散装|瑕疵|官翻|展示机|成新|样品|开箱|退货|非全新|再制造|"
                  r"OPEN[ -]?BOX|SECOND[ -]?HAND|REFURB|PRE[ -]?OWNED|RENEWED|REPAIRED|NOT[ -]?NEW|\bUSED\b")
SOLD = re.compile(r"库存(?:量)?\s*(?:为|[:=])?\s*0+(?![\d.])|(?<!\d)0件?库存|无库存|库存不足|"
                  r"缺货|无货|售罄|售完|断货|停产|OUT[ -]?OF[ -]?STOCK|SOLD[ -]?OUT|UNAVAILABLE")
PRICE = re.compile(r"¥\s*([1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]{0,7})")


# Only accept known annotations outside the identified product, seller and price.
ANNOTATION = re.compile(r"全新(?:未拆(?:封|包|箱)?)?|NEW|现货|有货|IN STOCK|未税|CNY|RMB|人民币|[-—]|[↑↓]\s*[0-9,]+")
TERMS = re.compile(
    r"(?:不支持|无法|不能|不可|不)(?:配送|发货|送达)|超出配送范围|"
    r"满\s*¥?\s*[0-9]|仅限|团购|拼团|月供|月付|每期|[0-9]{1,3}\s*期|"
    r"(?:[2-9]|[1-9][0-9]{1,4}|[二两三四五六七八九十])\s*(?:件|台|张|套)\s*(?:及?以上|起|价|装|合计)|"
    r"会员|专享|补贴|券|预售|预付|[订定]金|尾款|首付|分期|以旧换新|满减|满返|返现|套餐|起购|起批|起售|起订|批量价|另计|加税|含票|税费|限购|折扣价|"
    r"租赁|租用|日租|月租|时租|租金|押金|租售|每(?:天|月)|元[/／](?:日|天|时|月)|RENTAL|LEASE|PER MONTH|"
    r"原价|划线|历史价|建议价|零售价|到手价|单购|搭售|另加|运费|包邮|(?<!不)含税|税后|非未税|"
    r"日[元圆币]|日本?円|美元|美金|港[币元]|欧元|英镑|台[币幣]|韩元|澳元|加元|[円$€£₩]|"
    r"(?<![A-Z])(?:JPY|USD|HKD|EUR|GBP|TWD|KRW|AUD|CAD|SGD|YEN)(?![A-Z])|"
    r"MEMBER|SUBSCRIBER|EXCLUSIVE|COUPON|REBATE|CASHBACK|SUBSID|BUNDLE|PRE[ -]?(?:ORDER|SALE)|DISCOUNT|VIP|PROMOTION|PLUS TAX|SHIPPING|FREIGHT|"
    r"DEPOSIT|DOWN PAYMENT|INSTALLMENT|TRADE[ -]?IN|MINIMUM ORDER|MSRP|LIST PRICE|RETAIL PRICE|"
    r"(?:TAX|VAT)[ -]?(?:INCL|PAID)|INCL(?:UDES?|UDING)?\.?\s*(?:TAX|VAT)")
INVALID_STYLE = re.compile(r"LINE-THROUGH|DISPLAY\s*:\s*NONE|VISIBILITY\s*:\s*HIDDEN")
INVALID_CLASS = re.compile(r"(?:^|[\s_-])(?:OLD|ORIGINAL|STRIKE|DELETED|HIDDEN|HIDE|WAS)(?:$|[\s_-])")


def clean(value):
    return " ".join(unicodedata.normalize("NFKC", value).upper().split())


def new_card(text):
    return bool(re.search(r"全新(?!风扇|配件|外壳|导热|散热|包装|涂装|贴纸|背板|电源|设计|升级)|\bNEW\b(?!\s*(?:FAN|PACKAGE|DESIGN|COOLER))",
                          text.replace("全 新", "全新")))


def identify(model, spec):
    """Return only verified fields, or a reason for abstaining."""
    label = clean(model)
    spec = clean(spec)
    # A memory and architecture annotation in one specification cell. Do not
    # generalize to a slash in the product name or between two capacities.
    if re.fullmatch(r"\d{1,3}\s*GB\s+GDDR[567]X?\s*/\s*DLSS\s+[234](?:\.\d+)?",spec):
        spec = spec.replace("/"," ")
    if len(set(re.findall(r"GDDR\s*([0-9]+X?)",label + " " + spec))) > 1:
        return {"reason": "memory"}
    generation = re.match(r"^(\d{1,3})GB\s+GDDR([567])(?![A-Z0-9])",spec)
    if generation:
        cap, gen = generation.groups()
        # GD6/7 is accepted only when the separate specification agrees.
        label = re.sub(r"(?<!\d)" + cap + "GD" + gen + r"(?![A-Z0-9])",cap + "GB",label)
    full = label + " " + spec
    if USED.search(full) or USED.search(full.replace(" ", "")):
        return {"reason": "condition"}
    if NON_CARD.search(full) or NON_CARD.search(full.replace(" ", "")):
        return {"reason": "non_desktop_card"}
    if re.search(r"[/、或?|]|随机|混搭|不详|待定|多款|任选|混发|RANDOM|MIXED|\bOR\b", full):
        return {"reason": "mixed_variant"}
    if TERMS.search(full):
        return {"reason": "incomparable_terms"}
    brands = [b for b in BRANDS if b in full]
    if len(brands) != 1 or not label.startswith(brands[0]):
        return {"reason": "brand"}
    # Remove spaces only between the series and digits, or digits and suffix.
    label = re.sub(r"(RTX|RX)\s+(?=[0-9])|(?<=[0-9])\s+(?=TI|GRE|XT|D\b)", r"\1", label)
    if re.search(r"GTX|RTX|RX|[0-9]{4}", spec):
        return {"reason": "model"}
    hits = list(CHIP.finditer(label))
    if (len(hits) != 1 or len(re.findall(r"[0-9]{4}", label)) != 1
            or re.search(r"GTX|(?:RTX|RX)(?![0-9])", label)):
        return {"reason": "model"}
    hit = hits[0]
    sku = hit[1].replace(" ", "")
    series = "RX" if sku.startswith("9") else "RTX"
    tail = label[hit.end():]
    if (sku not in CAPACITIES or (hit[0] != hit[1] and not hit[0].startswith(series))
            or (series == "RX" and "GEFORCE" in full) or (series == "RTX" and "RADEON" in full)
            or re.match(r"[A-Z]|\s*[- ]?(?:TI|SUPER|XT|GRE|D\b|V2\b)", tail)):
        return {"reason": "model"}
    if re.search(r"(?<![A-Z])(?:SUPER|TI|XT|GRE)(?![A-Z])", tail + " " + spec):
        return {"reason": "model"}
    sizes = {int(x) for x in MEMORY.findall(full)}
    if (len(sizes) != 1 or next(iter(sizes)) not in CAPACITIES[sku]
            or re.search(r"\d\s*(?:GB?|TB|MB|吉)(?!HZ|RE|DDR)", MEMORY.sub(" [CAP] ", full))):
        return {"reason": "memory"}
    cooling = sorted(set(re.findall(r"[一单双二三四1234]风?扇|水冷|被动散热", full)))
    if len(cooling) > 1:
        return {"reason": "cooling"}
    variant = MEMORY.sub("", label[len(brands[0]):hit.start()] + " " + tail)
    variant = re.sub(r"GEFORCE|RADEON|全新|未拆(?:封|包|箱)?|显卡本体|NEW|BLACK|WHITE|盒装|盒包|黑色|白色|GDDR[567]|"
                     r"[一单双二三四1234]风?扇|水冷|被动散热|[\W_]", "", variant)
    if not variant or variant in {"OC", "O", "显卡", "标准版", "未知", "普通版", "UNKNOWN", "STANDARD", "GPU"}:
        return {"reason": "variant"}
    return {"brand": brands[0], "chip": series + " " + sku, "memory_gb": sizes.pop(),
            "cooling": cooling[0] if cooling else None,
            "condition": "new_marked" if new_card(full) else "unspecified"}


class ListParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.page = []
        self.row = None
        self.hidden = None
        self.active = {}
        self.outside = []
        self.table = None
        self.tables = []
        self.invalid = []
        self.groups = {}
        self.scope = None
        self.navigation = []
        self.chip = None

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            return
        if tag in ("script", "style", "template", "noscript"):
            self.hidden = tag
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "section":
            if self.scope is not None:
                raise ValueError("nested brand section")
            key = attrs.get("id") or ""
            if "brand" in classes and re.fullmatch("b[0-9]+",key):
                if key in self.groups or self.table or self.chip:
                    raise ValueError("ambiguous brand section")
                self.scope = self.groups[key] = {"labels": [], "tables": []}
        if tag == "a" and self.table is None and self.scope is None and "chip" in classes:
            dest = attrs.get("href") or ""
            if re.fullmatch("#b[0-9]+",dest):
                if self.chip is not None:
                    raise ValueError("nested category link")
                self.chip = []
                self.navigation.append((dest[1:],self.chip))
        if tag == "table":
            if self.chip is not None:
                raise ValueError("table inside category link")
            if self.table is not None:
                raise ValueError("nested table")
            self.table = {"notes": [], "rows": []}
            self.tables.append(self.table)
            if self.scope is not None:
                self.scope["tables"].append(self.table)
        if tag == "tr":
            if self.row is not None:
                raise ValueError("nested or incomplete row")
            self.row = defaultdict(list)
        metadata = clean(" ".join(attrs.get(k) or "" for k in
                                  ("class", "title", "aria-label", "alt", "data-currency")))
        if TERMS.search(metadata) or USED.search(metadata) or SOLD.search(metadata) or NON_CARD.search(metadata):
            if self.row is not None:
                self.row["restricted"].append(True)
            elif self.table is not None:
                self.table["notes"].append(metadata)
            elif self.scope is not None:
                self.scope["labels"].append(metadata)
            else:
                self.outside.append(metadata)
        invalid = (tag in ("del", "s", "strike") or "hidden" in attrs
                   or clean(attrs.get("aria-hidden") or "") == "TRUE"
                   or INVALID_STYLE.search(clean(attrs.get("style") or ""))
                   or INVALID_CLASS.search(clean(attrs.get("class") or "")))
        if (invalid or self.invalid) and tag not in {"area", "base", "br", "col", "embed", "hr", "img",
                                    "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.invalid.append(tag)
        if self.row is None:
            return
        if self.invalid or invalid:
            self.row["invalid"].append(tag)
        if tag in ("td", "th"):
            self.row["notes"].append([])
        field = None
        if tag == "a" and PRODUCT.fullmatch(attrs.get("href") or ""):
            self.row["path"].append(attrs["href"])
            field = "model"
        elif tag == "em":
            field = "spec"
        elif tag == "td" and "t-price" in classes:
            field = "price"
        elif tag == "td" and {"shop", "seller", "t-shop", "t-seller"}.intersection(classes):
            field = "shop"
        if field:
            if tag in self.active:
                raise ValueError("nested quote field")
            self.active[tag] = field
            self.row[field].append([])

    def handle_data(self, data):
        if self.hidden:
            return
        if self.invalid and self.row is None:
            return
        self.page.append(data)
        if self.row is None:
            if self.table is not None:
                self.table["notes"].append(data)
            elif self.scope is not None:
                self.scope["labels"].append(data)
            elif self.chip is not None:
                self.chip.append(data)
            else:
                self.outside.append(data)
        if self.row is not None:
            self.row["text"].append(data)
            if not self.active and data.strip():
                if not self.row["notes"]:
                    self.row["notes"].append([])
                self.row["notes"][-1].append(data)
            for field in self.active.values():
                self.row[field][-1].append(data)

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden:
                self.hidden = None
            return
        if tag == "a" and self.chip is not None:
            self.chip = None
        if tag == "section" and self.scope is not None:
            if self.table is not None:
                raise ValueError("brand section ends inside a table")
            if not self.scope["tables"]:
                self.outside.extend(self.scope["labels"])
            for data in self.scope["tables"]:
                data["notes"].extend(self.scope["labels"])
            self.scope = None
        if self.invalid and self.invalid[-1] == tag:
            self.invalid.pop()
        if tag == "table":
            if self.row is not None:
                raise ValueError("incomplete table row")
            self.table = None
        self.active.pop(tag, None)
        if tag == "tr" and self.row is not None:
            if self.active:
                raise ValueError("unclosed quote field")
            if self.row["path"]:
                if self.table is None:
                    raise ValueError("product outside table")
                self.rows.append(self.row)
                self.table["rows"].append(self.row)
            elif self.table is not None:
                if self.row["restricted"] or self.row["invalid"]:
                    self.table["restricted"] = True
                else:
                    self.table["notes"].extend(self.row["text"])
            self.row = None


def extract(row):
    def values(field):
        return [clean("".join(parts)) for parts in row[field]]

    if len(row["path"]) != 1:
        raise ValueError("multiple products per row")
    model = values("model")[0]
    specs = values("spec")
    spec = " ".join(specs)
    shops = values("shop")
    text = clean(" ".join(row["text"]))
    compact = text.replace(" ", "")
    notes = [note for note in values("notes") if note]
    result = dict(url=ORIGIN + row["path"][0], model=model, spec=spec,
                  shop=shops[0] if len(shops) == 1 else None, price=None,
                  stock="out" if SOLD.search(text) or SOLD.search(compact) else "unknown")
    if (len(shops) > 1 or (not shops and re.search("店铺|商家|自营|旗舰店", text))
            or shops and (not shops[0] or len(shops[0]) > 100 or re.search(r"[/、,|或]|多店|随机", shops[0]))):
        return dict(result, reason="ambiguous_shop")
    if len(specs) > 1 or len(model) > 300 or len(spec) > 300:
        return dict(result, reason="ambiguous_fields")
    if USED.search(text) or USED.search(compact):
        return dict(result, reason="condition")
    if NON_CARD.search(text) or NON_CARD.search(compact):
        return dict(result, reason="non_desktop_card")
    detected = identify(model,spec)
    field = row.get("brand_scope")
    if (field and detected.get("reason") == "brand" and
            not any(b in model for b in BRANDS) and re.match(r"^(?:GEFORCE RTX|RADEON RX) ",model)):
        detected = identify(field + " " + model, spec)
        result["brand_source"] = "section"
    if field and detected.get("brand") not in (None,field):
        return dict(result, reason="conflicting_brand")
    result.update(detected)
    if "reason" in result:
        return result
    if new_card(compact) or "NEW" in notes or row["new_marked"]:
        result["condition"] = "new_marked"
    if result["stock"] == "out":
        return dict(result, reason="out_of_stock")
    if row["invalid"]:
        return dict(result, reason="invalid_markup")
    if (row["restricted"] or TERMS.search(text) or TERMS.search(compact)
            or any(not ANNOTATION.fullmatch(note) for note in notes)):
        return dict(result, reason="incomparable_terms")
    labels = values("price")
    match = PRICE.fullmatch(labels[0]) if len(labels) == 1 else None
    if not match or len(match[1].replace(",", "")) > 8:
        return dict(result, reason="missing_or_invalid_price")

    price = int(match[1].replace(",", ""))
    bounds = row.get("price_range")
    if bounds and not bounds[0] <= price <= bounds[1]:
        return dict(result, reason="outside_section_range", quoted_price=price)
    return dict(result, price=price)


def category_fields(parser):
    """Infer a missing brand only in a consistent, identified category."""
    links = defaultdict(list)
    for key, parts in parser.navigation:
        links[key].append(clean("".join(parts)).replace(" ", ""))
    for key, group in parser.groups.items():
        if len(group["tables"]) != 1:
            continue
        rows = group["tables"][0]["rows"]
        heading = clean(" ".join(group["labels"]))
        match = re.fullmatch(r"(\S+) (\d+) 款 · ¥([0-9,]+)(?:~([0-9,]+))?",heading)
        if not match or match[1] not in BRANDS:
            continue
        brand, size, low, high = match.groups()
        price_range = (int(low.replace(",", "")), int((high or low).replace(",", "")))
        conflict = (int(size) != len(rows) or price_range[0] > price_range[1]
                    or bool(links.get(key) and links[key] != [brand+size]))
        for row in rows:
            title = clean("".join(row["model"][0])) if row["model"] else ""
            if any(title.startswith(b) and b != brand for b in BRANDS):
                conflict = True
        for row in rows:
            if conflict:
                row["restricted"].append(True)
            else:
                row["brand_scope"] = brand
                row["price_range"] = price_range


def possible_aliases(rows):
    """Flag identical text after removing redundant brand/series prefixes.
    Do not merge records, assume one SKU, or substitute URLs across dates."""
    groups = defaultdict(list)
    for row in rows:
        if row["price"] is None:
            continue
        name = row["model"].removeprefix(row["brand"]).strip()
        name = re.sub(r"^(?:GEFORCE |RADEON )?(?:RTX|RX)\s*(?=\d)", "", name)
        key = (row["brand"],row["chip"],name.replace(" ", ""),row["spec"],
               row["condition"],row["shop"])
        groups[key].append(row)
    return [{"urls":[r["url"] for r in group],
             "distinct_prices":len({r["price"] for r in group})}
            for group in groups.values() if len(group)>1]


def snapshot(raw, observed):
    if len(raw) > LIMIT:
        raise ValueError("oversize archive")
    if observed.endswith("-00:00") or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", observed):
        raise ValueError("expected RFC3339 with offset")
    captured = datetime.fromisoformat(observed).astimezone(CN).date()
    parser = ListParser()
    parser.feed(raw.decode("utf-8"))
    parser.close()
    page = clean(" ".join(parser.page))
    dates = set(re.findall(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)", page))
    if "未税" not in page or "批发渠道" not in page or len(dates) != 1:
        raise ValueError("check wholesale scope and page date")
    day = date.fromisoformat(dates.pop())
    if day > captured:
        raise ValueError("future quote date")
    if not parser.rows or parser.row is not None or parser.table is not None:
        raise ValueError("empty or incomplete GPU list")
    declared = re.search(r"更新\s*([0-9,]+)\s*条显卡渠道报价", page)
    if declared and int(declared[1].replace(",", "")) != len(parser.rows):
        raise ValueError("archive row count mismatch")

    def restricted(text):
        compact = text.replace(" ", "")
        return any(pattern.search(text) or pattern.search(compact)
                   for pattern in (TERMS, USED, SOLD, NON_CARD))

    if parser.chip is not None or parser.scope is not None:
        raise ValueError("unterminated section or category link")
    # A recognized navigation link refers to an independently checked table.
    # Unresolved links and unexpected notes retain page-wide restrictions.
    for key, text in parser.navigation:
        group = parser.groups.get(key)
        raw_count = sum(len(t["rows"]) for t in group["tables"]) if group else 0
        label = clean("".join(text)).replace(" ","")
        header = clean("".join(group["labels"])).replace(" ","") if group else ""
        known_used = (raw_count > 0 and label == "二手充新显卡" + str(raw_count)
                      and header.startswith(label + "款"))
        if not known_used:
            parser.outside.extend(text)
    outside = clean(" ".join(parser.outside))
    page_restricted = restricted(outside)
    page_new = new_card(outside)
    category_fields(parser)
    for table in parser.tables:
        if not table["rows"]:
            continue
        notes = clean(" ".join(table["notes"]))
        if any(marker not in outside and marker not in notes for marker in ("批发渠道", "未税")):
            raise ValueError("missing wholesale scope for table")
        table_restricted = page_restricted or table.get("restricted") or restricted(notes)
        table_new = page_new or new_card(notes)
        for row in table["rows"]:
            if table_restricted:
                row["restricted"].append(True)
            if table_new:
                row["new_marked"].append(True)
    rows = [extract(row) for row in parser.rows]
    counts = Counter(row["url"] for row in rows)
    for row in rows:
        if counts[row["url"]] > 1:
            row.update(price=None, reason="ambiguous_shop_or_duplicate")
    return {**SOURCE, "possible_aliases":possible_aliases(rows),
            "coverage": {"rows": len(rows), "urls": len(counts),
                                   "priced": sum(r["price"] is not None for r in rows)},
            "counts": dict(Counter(r.get("reason", "priced") for r in rows)),
            "observed": observed, "date": day.isoformat(), "sha256": sha256(raw).hexdigest(),
            "lag_days": (captured - day).days, "rows": rows}


def compare(previous, current):
    if any(archive.get(key) != value for archive in (previous, current) for key, value in SOURCE.items()):
        raise ValueError("incompatible source, currency or basis")
    days = (date.fromisoformat(current["date"]) - date.fromisoformat(previous["date"])).days
    if days <= 0 or datetime.fromisoformat(previous["observed"]) >= datetime.fromisoformat(current["observed"]):
        raise ValueError("need increasing local dates")
    groups = defaultdict(lambda: [[], []])
    for i, archive in enumerate((previous, current)):
        for row in archive["rows"]:
            groups[row["url"]][i].append(row)
    items = []
    for url, (old, new) in sorted(groups.items()):
        delta = None
        if len(old) > 1 or len(new) > 1:
            status = "ambiguous_shop_or_duplicate"
        elif not new:
            status = "missing_current"
        elif new[0].get("reason"):
            status = new[0]["reason"]
        elif not old:
            status = "missing_previous"
        elif old[0].get("reason"):
            status = "previous_" + old[0]["reason"]
        elif old[0]["shop"] != new[0]["shop"]:
            status = "shop_changed"
        elif any(old[0][k] != new[0][k] for k in
                 ("model", "spec", "condition", "brand", "chip", "memory_gb", "cooling")):
            status = "variant_changed"
        else:
            delta = new[0]["price"] - old[0]["price"]
            status = "up" if delta > 0 else "down" if delta < 0 else "flat"
        items.append(dict(url=url, previous=old, current=new, status=status, delta=delta))
    counts = Counter(i["status"] for i in items)
    matched = sum(counts[key] for key in ("up", "down", "flat"))
    coverage = current["coverage"]
    return {**SOURCE,
            "days": days, "previous": {k: v for k, v in previous.items() if k not in (*SOURCE, "rows")},
            "current": {k: v for k, v in current.items() if k not in (*SOURCE, "rows")},
            "coverage": {"current_rows": coverage["rows"], "current_urls": coverage["urls"],
                         "current_priced": coverage["priced"],
                         "union_urls": len(items), "matched": matched,
                         "up": counts["up"], "down": counts["down"], "flat": counts["flat"]},
            "counts": dict(counts), "items": items}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", nargs="?", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--previous-at")
    parser.add_argument("--current-at", required=True)
    args = parser.parse_args(argv)

    def read(path, observed):
        if not path.is_file():
            raise ValueError("expected local archive")
        with path.open("rb") as stream:
            return snapshot(stream.read(LIMIT + 1), observed)

    try:
        if bool(args.previous) != bool(args.previous_at):
            parser.error("supply previous and --previous-at together")
        result = read(args.current, args.current_at)
        if args.previous:
            result = compare(read(args.previous, args.previous_at), result)
    except (ValueError, OSError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
