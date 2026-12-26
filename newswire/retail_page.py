"""Parse a saved public retail product page into an unverified candidate.

This module never treats a listing price as a delivered total. A second,
independent checkout or user-authorized browser observation is required by
``newswire.retail`` before a row can become eligible.
"""

from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import re

MARKETS = {"taobao", "tmall", "jd", "pdd", "douyin"}
BLOCKED = re.compile(r"登录后|请先登录|人机验证|验证码|访问受限|安全验证|登录继续|captcha|sign in|log in", re.I)
OUT = re.compile(r"缺货|无货|售罄|售完|下架|已抢光|out of stock|sold out|unavailable", re.I)
IN = re.compile(r"现货|有货|可购买|立即购买|加入购物车|in stock|available", re.I)
TERM = re.compile(r"会员|专享|补贴|券|优惠|预售|定金|尾款|满减|分期|以旧换新|包邮|运费|含税|税后|搭售|coupon|member|shipping|tax|bundle|pre.?order", re.I)
PRICE = re.compile(r"(?:¥|￥|RMB|CNY)\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,2})?|[0-9]{1,8}(?:\.[0-9]{1,2})?)", re.I)
NUMERIC_PRICE = re.compile(r"(?:price|售价|价格)\s*[=:：]\s*[¥￥]?\s*([0-9]{2,8}(?:\.[0-9]{1,2})?)", re.I)


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.meta = {}
        self.jsonld = []
        self._script = None
        self._buf = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = attrs.get("property") or attrs.get("name") or attrs.get("itemprop")
            if key and attrs.get("content"):
                self.meta[key.casefold()] = attrs["content"].strip()
        elif tag == "script" and (attrs.get("type") or "").casefold() == "application/ld+json":
            self._script = []

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)
        else:
            value = " ".join(data.split())
            if value:
                self.text.append(value)

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            raw = "".join(self._script).strip()
            if raw:
                try:
                    self.jsonld.append(json.loads(raw))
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
    try:
        return round(float(str(value).replace(",", "")) * 100)
    except (TypeError, ValueError):
        return None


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
    price = product.get("offers", {}).get("price") if isinstance(product.get("offers"), dict) else None
    if price is None:
        price = parser.meta.get("product:price:amount")
    if price is None:
        match = PRICE.search(body) or NUMERIC_PRICE.search(body)
        price = match.group(1) if match else None
    list_fen = _fen(price)
    stock_text = " ".join([body, json.dumps(product, ensure_ascii=False)])
    if BLOCKED.search(stock_text):
        stock, status = "unknown", "blocked"
    elif OUT.search(stock_text):
        stock, status = "out_of_stock", "candidate"
    elif IN.search(stock_text):
        stock, status = "in_stock", "candidate"
    else:
        stock, status = "unknown", "candidate"
    reasons = []
    if not title:
        reasons.append("missing_title")
    if not sku:
        reasons.append("missing_sku")
    if list_fen is None:
        reasons.append("missing_listing_price")
    if stock == "unknown":
        reasons.append("stock_unknown")
    if TERM.search(stock_text):
        reasons.append("conditional_terms_present")
    if status == "blocked":
        reasons.append("login_or_challenge")
    evidence = "page-" + sha256(raw).hexdigest()[:24]
    return {
        "platform": platform, "url": url, "observed_at": observed_at,
        "origin": "captured", "source_kind": "public_html", "evidence": evidence,
        "title": title, "sku_id": sku or None, "variant": title or None,
        "pack": 1, "list_fen": list_fen, "stock": stock,
        "price_basis": "listing_only", "delivered_total_fen": None,
        "conditions": sorted(set(x.group(0).casefold() for x in TERM.finditer(stock_text))),
        "reads": [], "status": status, "reasons": reasons,
    }
