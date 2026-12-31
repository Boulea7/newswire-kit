"""Offline replay of sealed GBK ZOL pages. Never resolve a commerce URL."""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

_HOST = r"(?:diy|pc|news)\.zol\.com\.cn"
_SOURCE = re.compile(rf"https://({_HOST})/([0-9]+/[0-9]+(?:_all)?\.html|list\.html|more/[0-9_]+\.shtml)")
_MARKETS = {"pdd": "拼多多", "jd": "京东", "douyin": "抖音", "tmall": "天猫"}
_TERMS = re.compile(
    r"百亿补贴|[0-9.]{1,10}%补贴|补贴|会员|信用卡|支付|限时|限量|数量有限|库存有限|先到先得|"
    r"双1[12]|叠加|[0-9.]{1,10}折(?!叠)券?|(?<![a-zA-Z0-9.-])满?[0-9]{1,8}\s*-\s*[0-9]+(?=\s*平台(?:券|满减|优惠))|"
    r"[01]?[0-9]\.[0-3]?[0-9]\s*-\s*[01]?[0-9]\.[0-3]?[0-9]|"
    r"晒单|京豆|好评|返还|折算|次单|分期|红包|领券|大额券|券后|满减券|立减[0-9.]{1,10}元|下单[0-9]{1,5}件|定金|预售|低至|以旧换新"
)
_FIELDS = {"product-name": "product", "dealer-name": "dealer", "product-price": "label"}
_LINK = re.compile(r'https?://[^\s<>"，。；、（）【】]+')
_SYSTEM = re.compile(r"整机(?!尺寸)|电脑主机|款主机|电竞主机|办公主机|游戏主机")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _read(path, limit=2_000_000):
    _require(not path.is_symlink() and path.is_file(), "missing or unsafe file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit, "file too large")
    return data


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def _json(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def _time(value):
    stamp = datetime.fromisoformat(value)
    _require(stamp.utcoffset() is not None, "timezone required")
    return stamp


def _pages(root):
    _require(":" not in str(root) and not str(root).startswith(("//", "\\")), "local paths only")
    _require(root.is_dir() and not root.is_symlink(), "expected local archive directory")
    seal = _json(_read(root / "integrity.json", 128_000))
    files = seal["files"]
    available = _time(seal["available"])
    _require(isinstance(files, dict), "bad manifest")

    def verified(name):
        raw = _read(root / name)
        _require(sha256(raw).hexdigest() == files[name], "digest mismatch")
        return raw

    intent = _json(verified("intent.json"))
    requests = _json(verified("requests.json"))
    targets = intent["targets"]
    start = _time(intent["started_at"])
    _require(isinstance(targets, list) and 0 < len(targets) <= 100, "bad target count")
    _require(isinstance(requests, list) and len(set(targets)) == len(targets), "bad requests")
    matches = [_SOURCE.fullmatch(url) for url in targets]
    _require(all(matches), "unsupported source")
    expected = {url: f"{i}.html" for i, url in enumerate(targets)}
    for match in matches:
        host = match[1]
        expected[f"https://{host}/robots.txt"] = f"{host}.robots.txt"
    _require(set(files) == {*expected.values(), "requests.json", "intent.json"}, "manifest coverage")
    _require({p.name for p in root.iterdir()} == set(files) | {"integrity.json"}, "unexpected files")
    receipts = {row["url"]: row for row in requests}
    _require(receipts.keys() == expected.keys() and len(receipts) == len(requests), "receipt coverage")
    for url, name in expected.items():
        row = receipts[url]
        html = name.endswith(".html")
        _require(row["status"] == "ok" and row["http"] == 200, "unsuccessful receipt")
        _require(row["mime"] == ("text/html" if html else "text/plain"), "unexpected MIME")
        _require(start <= _time(row["start"]) <= _time(row["end"]) <= available, "bad chronology")
        _require(row["sha256"] == files[name], "receipt mismatch")
        raw = verified(name)
        if html:
            yield {"source": url, "file": name, "sha256": files[name], "received": row["end"],
                   "available": seal["available"]}, raw.decode("gbk")


def _one(query, key):
    values = query.get(key, [])
    _require(len(values) == 1, "missing or ambiguous parameter")
    return values[0]


def _identity(url):
    """Return the literal platform ID. JD opaque links carry no observable SKU."""
    _require(not re.search(r"[\s\\\x00-\x1f]", url), "bad link")
    parts = urlsplit(url)
    _require(parts.scheme == "https" and not parts.fragment, "unsupported link")
    query = parse_qs(parts.query, keep_blank_values=True, max_num_fields=64)
    endpoint = parts.netloc + parts.path
    if endpoint in ("mobile.yangkeduo.com/duo_coupon_landing.html", "mobile.yangkeduo.com/goods.html"):
        market, value = "pdd", _one(query, "goods_id")
    elif endpoint == "haohuo.jinritemai.com/ecommerce/trade/detail/index.html":
        market, value = "douyin", _one(query, "id")
    elif endpoint == "s.click.taobao.com/t":
        _require(set(query) <= {"e", "union_lens"} and _one(query, "e")
                 and ("union_lens" not in query or _one(query, "union_lens")), "unknown commerce link")
        # The short link alone cannot distinguish Taobao from Tmall.
        return "taobao_redirect", None
    elif endpoint == "union-click.jd.com/jdc" and _one(query, "p") and "to" not in query:
        return "jd", None
    else:
        target = _one(query, "to") if endpoint == "union-click.jd.com/sem.php" else url
        match = re.fullmatch(r"https://item\.jd\.com/([0-9]+)\.html", target)
        _require(match, "unknown link")
        market, value = "jd", match[1]
    _require(re.fullmatch("[1-9][0-9]{0,24}", value), "bad ID")
    return market, value


def _clean(chunks):
    return " ".join("".join(chunks).split())


class _Article(HTMLParser):
    """Accept only ordinary paragraphs and structured cards under article-cont."""
    def __init__(self):
        super().__init__()
        self.divs = []
        self.meta = {}
        self.capture = None
        self.body_seen = False
        self.paragraphs = []
        self.cards = []
        self.field = None
        self.links = []
        self.suppressed = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = a.get("class", "").split()
        if tag in {"nav", "aside", "footer", "script", "style", "template", "noscript"}:
            self.suppressed.append(tag)
        if self.suppressed:
            return
        if tag == "h1" or a.get("id") == "pubtime_baidu":
            key = "title" if tag == "h1" else "published"
            _require(key not in self.meta and not self.capture, "ambiguous metadata")
            self.meta[key] = []
            self.capture = tag, key
        parent = self.divs[-1] if self.divs else None
        if tag == "div":
            state = None
            if a.get("id") == "article-content":
                state = "root"
            elif parent == "root" and "article-cont" in classes:
                _require(not self.body_seen, "duplicate body")
                self.body_seen = True
                state = "body"
            elif parent in ("body", "wrapper"):
                if "zol-ec" in classes:
                    market = a.get("data-type")
                    _require((market in _MARKETS or market == "tamll") and f"zol-ec-{market}" in classes, "bad card")
                    # ZOL uses the misspelled token tamll in both attributes.
                    self.cards.append({"platform": "tmall" if market == "tamll" else market, "targets": [], "buy": 0})
                    state = "card"
                elif classes == ["guid-card"]:
                    state = "wrapper"
            self.divs.append(state)
        elif tag == "p":
            self.field = None
            if parent == "body" and (not classes or classes in (["reason"], ["western"], ["note"], ["notice"], ["tips"], ["remark"])):
                self.paragraphs.append([])
                self.field = self.paragraphs[-1]
            elif parent == "card":
                for suffix, key in _FIELDS.items():
                    if "content-dealer_" + suffix in classes:
                        _require(key not in self.cards[-1], "duplicate card field")
                        self.cards[-1][key] = self.field = []
        elif tag == "a" and parent == "card":
            _require(sum(k == "href" for k, _ in attrs) == 1, "ambiguous card link")
            self.cards[-1]["targets"].append(a["href"])
            self.cards[-1]["buy"] += int("content-dealer_buy_link" in classes)
        elif tag == "a" and parent == "body" and self.field is not None:
            self.links.append(a.get("href") or "")

    def handle_endtag(self, tag):
        if self.suppressed:
            if self.suppressed[-1] == tag:
                self.suppressed.pop()
            return
        if self.capture and self.capture[0] == tag:
            self.capture = None
        if tag == "div" and self.divs:
            self.divs.pop()
        if tag in ("p", "div"):
            self.field = None

    def handle_data(self, data):
        if not self.suppressed:
            if self.capture:
                self.meta[self.capture[1]].append(data)
            if self.field is not None:
                self.field.append(data)

    def result(self):
        _require(self.body_seen and "body" not in self.divs and not self.capture, "missing or open body")
        title = _clean(self.meta["title"])
        stamp = _clean(self.meta["published"])
        _require(title and len(title) <= 300 and not _LINK.search(title), "invalid title")
        datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        body = "\n".join(map(_clean, self.paragraphs))
        _require(body or self.cards, "empty article")
        mentions = [k for k, label in _MARKETS.items() if label in title or label in body]
        cards = []
        for record in self.cards:
            market = record["platform"]
            targets = record["targets"]
            _require(record["buy"] == 1 and len(set(targets)) == 1, "ambiguous purchase link")
            platform, value = _identity(targets[0])
            dealer = _clean(record["dealer"]).removeprefix("[经销商]").strip()
            product = _clean(record["product"])
            _require(len(product) <= 500 and not _LINK.search(product), "invalid product")
            label = _clean(record["label"]).removeprefix("[产品售价]").strip()
            if platform == "taobao_redirect" and market == "tmall":
                platform = "tmall"
            _require(platform == market and dealer in (_MARKETS[market], _MARKETS[market] + "商城"),
                     "inconsistent card")
            _require(product and re.fullmatch(r"[￥¥]?[0-9]+(?:\.[0-9]+)?元", label), "bad card fields")
            cards.append(dict(platform=market, product_id=value, product=product, card_label=label))

        identities = {}
        rejected = 0
        for link in self.links + _LINK.findall(body):
            if not any(host in link for host in ("yangkeduo.com", "jinritemai.com", "jd.com", "taobao.com", "tmall.com")):
                continue
            try:
                platform, value = _identity(link)
                _require(platform in _MARKETS, "ambiguous merchant in body")
            except ValueError:
                rejected += 1
                continue
            identities[platform, value] = dict(platform=platform, product_id=value)
        kinds = {k for k, _ in identities} | {c["platform"] for c in cards}
        conflicts = len(kinds) > 1 or bool(kinds and set(mentions) - kinds)
        product_keys = set(identities) | {(c["platform"], c["product_id"]) for c in cards}
        subject = title + "\n" + (" ".join(c["product"] for c in cards) if cards else body)
        restricted = re.search(r"整机(?:专享|限定|套餐|套装|购买|搭售|价格|下单|报价|优惠)|(?:限|搭配购买|购买|需购|随|仅供)整机", body)
        return dict(kind="platform_conflict" if conflicts else "purchase_card" if cards else "body_only",
                    title=title, published_local=stamp, mentions=mentions, cards=cards,
                    body_links=list(identities.values()), rejected_links=rejected,
                    system=bool(_SYSTEM.search(subject) or restricted),
                    multiple_products=len(product_keys) > 1 or len(cards) > 1,
                    condition_terms=list(dict.fromkeys(_TERMS.findall(title + "\n" + body))))


def replay(root: Path):
    rows = []
    for row, text in _pages(root):
        path = _SOURCE.fullmatch(row["source"])[2]
        if path == "list.html" or path.startswith("more/"):
            row.update(kind="listing")
        else:
            parser = _Article()
            parser.feed(text)
            parser.close()
            row.update(parser.result())
        rows.append(dict(row, evidence="historical_media_only", verified_retail=False))
    return rows


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archives", nargs="+", type=Path, help="local sealed directory")
    args = cli.parse_args(argv)
    try:
        rows = [row for root in args.archives for row in replay(root)]
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, AssertionError,
            OverflowError, IndexError):
        cli.error("invalid local archive, receipt or article structure")
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
