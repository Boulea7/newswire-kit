"""Parse a saved public retail product page into an unverified candidate.

This module never treats a listing price as a delivered total. A second,
independent checkout or user-authorized browser observation is required by
``newswire.retail`` before a row can become eligible.
"""

from hashlib import sha256
from html.parser import HTMLParser
import json
import re
from unicodedata import normalize

MARKETS = {"taobao", "tmall", "jd", "pdd", "douyin"}
BLOCKED = re.compile(r"登录后|请先登录|人机验证|验证码|访问受限|安全验证|登录继续|captcha|sign in|log in", re.I)
FOREIGN = re.compile(
    r"美元|美金|日[元圆币]|日本?円|港[币元]|欧元|英镑|新台币|台[币幣]|韩元|澳元|加元|[円$€£₩]|"
    r"(?<![A-Z])(?:USD|JPY|HKD|EUR|GBP|TWD|KRW|AUD|CAD|SGD|YEN)(?![A-Z])", re.I)
ZERO = re.compile(r"(?:库存(?:量)?|可售数量|(?<![a-z])stock)\s*(?:为|[:=])?\s*(?:零|0+(?![\d.]))|"
                  r"(?:剩余|仅剩)\s*0\s*(?:件|台|个|套|张)|(?<![\d.])0\s*件?\s*库存", re.I)
REGION_LIMIT = re.compile(r"(?:不支持|不能|无法|不可|不予|不|暂停|暂未开通)\s*(?:配送|发货|送达|寄送)|"
                          r"配送范围外|不在配送范围|超出配送范围|限售地区|不可售")
OUT = re.compile(r"无库存|没有库存|库存不足|断货|缺货|无货|售罄|售完|下架|已抢光|没有货|无现货|不支持购买|不可购买|无法购买|"
                 r"\b(?:out[ _-]*of[ _-]*stock|sold[ _-]*out|unavailable|discontinued|not available|not in stock)\b", re.I)
WAIT = re.compile(r"预售|预定|预订|预约|到货通知|有货通知|非现货|待补货|暂不可用|"
                  r"\b(?:pre[ _-]*order|pre[ _-]*sale|back[ _-]*order|notify me)\b", re.I)
IN = re.compile(r"现货|有货|\bin[ _-]*stock\b", re.I)
PARTIAL = re.compile(r"[订定]金|尾款|首付|月供|月付|每期|分期|[0-9]{1,3}\s*期|元\s*/\s*月|deposit|instal{1,2}ment|monthly", re.I)
MULTI = re.compile(r"(?:[2-9]|[1-9][0-9]{1,4}|[二两三四五六七八九十])\s*(?:件|台|张|套)\s*(?:及?以上|起|价|装|合计)|起购|起批|起订")
TERM = re.compile(r"会员|专享|补贴|券|优惠|预售|满减|满\s*¥?\s*[0-9]|仅限|团购|拼团|PLUS价|以旧换新|包邮|运费|含税|税后|搭售|"
                  r"coupon|member|shipping|tax|bundle|pre.?order|" + PARTIAL.pattern + "|" + MULTI.pattern, re.I)
# Capture the whole numeric token before validating it. A prefix of a malformed
# amount (or just the first three digits of a four-digit price) is never a price.
PRICE = re.compile(r"(?:(?:price|售价|价格)\s*[=:：]\s*[¥￥]?|¥|￥|RMB|CNY)\s*([0-9][0-9,.]*)", re.I)
AMOUNT = re.compile(r"(?:[0-9]{1,8}|[0-9]{1,3}(?:,[0-9]{3}){1,2})(?:\.[0-9]{1,2})?")
RANGE = re.compile(r"\s*(?:[-~～至—]\s*[¥￥]?[0-9]|起|万|[eE][+-]?[0-9])")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.meta = {}
        self.currencies = []
        self.availability = []
        self.jsonld = []
        self._script = None
        self._skip = None
        self.disabled_purchase = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self._skip:
            return
        if attrs.get("data-currency"):
            self.currencies.append(attrs["data-currency"])
        if tag in ("style", "template", "noscript") or (
                tag == "button" and ("disabled" in attrs or attrs.get("aria-disabled") == "true")):
            self._skip = tag
        elif tag == "meta":
            key = attrs.get("property") or attrs.get("name") or attrs.get("itemprop")
            if key and attrs.get("content"):
                key = key.casefold()
                value = attrs["content"].strip()
                self.meta[key] = value
                if key in ("product:price:currency", "og:price:currency", "pricecurrency"):
                    self.currencies.append(value)
                if key in ("product:availability", "availability"):
                    self.availability.append(value)
        elif tag == "script" and (attrs.get("type") or "").casefold() == "application/ld+json":
            self._script = []
        elif tag == "script":
            self._skip = tag

    def handle_data(self, data):
        if self._skip:
            if self._skip == "button":
                if OUT.search(data) or ZERO.search(normalize("NFKC", data)):
                    self.text.append("缺货")
                if REGION_LIMIT.search(data) or IN.search(data) or re.search("购买|加入购物车", data):
                    self.disabled_purchase = True
            return
        if self._script is not None:
            self._script.append(data)
        else:
            value = " ".join(data.split())
            if value:
                self.text.append(value)

    def handle_endtag(self, tag):
        if self._skip:
            if self._skip == tag:
                self._skip = None
            return
        if tag == "script" and self._script is not None:
            raw = "".join(self._script).strip()
            if raw:
                try:
                    self.jsonld.append(json.loads(raw, parse_float=str))
                except (TypeError, ValueError):
                    pass
            self._script = None


def _walk_json(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _first_product(parsed):
    for value in parsed.jsonld:
        for obj in _walk_json(value):
            kind = obj.get("@type") or obj.get("type")
            kinds = kind if isinstance(kind, list) else [kind]
            if any(str(x).casefold() == "product" for x in kinds):
                return obj
    return {}


def _fen(value):
    text = str(value).strip()
    if not AMOUNT.fullmatch(text):
        return None
    whole, _, fraction = text.replace(",", "").partition(".")
    amount = int(whole) * 100 + int(fraction.ljust(2, "0"))
    return amount if 0 < amount <= 100_000_000 else None


def _body_price(body):
    amounts = set()
    for match in PRICE.finditer(body):
        if RANGE.match(body, match.end()):
            return None
        amounts.add(_fen(match.group(1)))
    return amounts.pop() if len(amounts) == 1 else None


def parse_public_page(html: str | bytes, *, platform: str, url: str, observed_at: str) -> dict:
    """Return a candidate observation and explicit reasons for missing fields."""
    if platform not in MARKETS:
        raise ValueError("unsupported retail platform")
    raw = html.encode() if isinstance(html, str) else bytes(html)
    parser = _Page()
    parser.feed(raw.decode("utf-8", "replace"))
    product = _first_product(parser)
    body = " ".join(parser.text)
    title = str(product.get("name") or parser.meta.get("og:title") or parser.meta.get("title") or "").strip()
    sku = str(product.get("sku") or product.get("mpn") or product.get("productID") or "").strip()
    if not sku:
        sku = parser.meta.get("product:retailer_item_id", "").strip()
    offers = product.get("offers")
    if isinstance(offers, list) and len(offers) == 1:
        offers = offers[0]
    offer = offers if isinstance(offers, dict) else {}
    price = offer.get("price", parser.meta.get("product:price:amount"))
    list_fen = _fen(price) if price is not None else _body_price(body)
    reasons = []
    currencies = [*parser.currencies, offer.get("priceCurrency"), product.get("priceCurrency")]
    # A CNY declaration cannot cancel contradictory visible or metadata evidence.
    if (any(c is not None and str(c).strip().upper() not in ("CNY", "RMB") for c in currencies)
            or FOREIGN.search(normalize("NFKC", body))):
        list_fen = None
        reasons.append("unsupported_currency")
    stock_text = normalize("NFKC", " ".join([body, *parser.availability, str(offer.get("availability", ""))]))
    level = offer.get("inventoryLevel")
    if isinstance(level, dict):
        level = level.get("value")
    zero_stock = ZERO.search(stock_text) or re.fullmatch(r"0+(?:\.0+)?", str(level).strip())
    if BLOCKED.search(body):
        stock, status, list_fen = "unknown", "blocked", None
    elif isinstance(offers, list) or offer.get("@type") == "AggregateOffer":
        stock, status, list_fen = "unknown", "candidate", None
        reasons.append("ambiguous_offer")
    elif OUT.search(stock_text) or zero_stock:
        stock, status = "out_of_stock", "candidate"
    elif REGION_LIMIT.search(stock_text):
        stock, status = "unknown", "candidate"
        reasons.append("delivery_restricted")
    elif WAIT.search(stock_text) or parser.disabled_purchase:
        stock, status = "unknown", "candidate"
    elif IN.search(stock_text):
        stock, status = "in_stock", "candidate"
    else:
        stock, status = "unknown", "candidate"
    terms_text = normalize("NFKC", " ".join([title, stock_text, json.dumps(product, ensure_ascii=False)]))
    multi = MULTI.search(terms_text)
    if multi or PARTIAL.search(terms_text):
        list_fen = None
        reasons.append("ambiguous_price_basis")
    if stock == "out_of_stock":
        reasons.append("out_of_stock")
    if not title:
        reasons.append("missing_title")
    if not sku:
        reasons.append("missing_sku")
    if list_fen is None:
        reasons.append("missing_listing_price")
    if stock == "unknown":
        reasons.append("stock_unknown")
    if TERM.search(terms_text):
        reasons.append("conditional_terms_present")
    if status == "blocked":
        reasons.append("login_or_challenge")
    evidence = "page-" + sha256(raw).hexdigest()[:24]
    return {
        "platform": platform, "url": url, "observed_at": observed_at,
        "origin": "captured", "source_kind": "public_html", "evidence": evidence,
        "title": title, "sku_id": sku or None, "variant": title or None,
        "pack": None if multi else 1, "list_fen": list_fen, "stock": stock,
        "price_basis": "listing_only", "delivered_total_fen": None,
        "conditions": sorted(set(x.group(0).casefold() for x in TERM.finditer(terms_text))),
        "reads": [], "status": status, "reasons": reasons,
    }
