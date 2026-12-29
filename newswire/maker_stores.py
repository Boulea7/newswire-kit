"""Review offline Maxsun partner maps and BIWIN footer links as unpublished leads."""

import argparse
import json
import re
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path

from .brand_store import Page, Rejected, check, content, digest, instant, one, read, unique_object

MAXSUN = "https://www.maxsun.com.cn/shop/dianpu/"
BIWIN = "https://www.biwin.com.cn/article"
SOURCES = {MAXSUN: "0.html", BIWIN: "2.html", BIWIN + "/530": "2.html"}
JD = "https://mall.jd.com/index-"
TMALL = "https://maxsunsm.tmall.com/"
PDD = "https://mobile.yangkeduo.com/mall_page.html"
HP = JD + "1000099341.html"
TRACKING = {"ts", "has_decoration", "msn", "refer_share_id", "refer_share_uin",
            "refer_share_channel", "refer_share_form"}


class StorePage(Page):
    def handle_starttag(self, tag, attrs):
        if tag in {"a", "area", "map", "img", "link"}:
            check(len(attrs) == len(dict(attrs)), "duplicate HTML attribute")
        super().handle_starttag(tag, attrs)


def destination(node):
    href = node.get("href") or ""
    check("onclick" not in node and re.fullmatch(r"[!-~]+", href), "unsafe link")
    base, sep, query = href.partition("?")
    if re.fullmatch(r"https://mall\.jd\.com/index-[1-9][0-9]{0,17}\.html", base):
        check(not sep or query == "from=pc", "unexpected JD parameters")
        return base
    if href == TMALL:
        return href
    check(base == PDD, "unsupported store destination")
    params = {}
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        check(key in TRACKING | {"mall_id"} and key not in params
              and re.fullmatch(r"[a-zA-Z0-9_-]+", value), "invalid mall parameters")
        params[key] = value
    mall = params.get("mall_id", "")
    check(re.fullmatch(r"[1-9][0-9]{0,17}", mall), "invalid mall_id")
    return PDD + "?mall_id=" + mall


def partner_map(root):
    check(content(one(root.iter("title"), "title")) == "铭瑄"
          and content(one(root.iter("h1"), "heading")) == "在线商城", "wrong shop page")
    panel = one(root.findall(".//div[@class='subchannel-content']"), "shop panel")
    image = one(root.findall(".//img[@usemap='#Maphezuo']"), "partner image")
    regions = one(root.findall(".//map[@name='Maphezuo']"), "partner map")
    check(image in panel.iter() and regions in panel.iter()
          and image.get("src") == "http://www.maxsun.com.cn/images/2015/dshezuo_01.jpg",
          "unbound partner map")
    links, boxes = {}, []
    for area in regions.findall("area"):
        coords = area.get("coords") or ""
        check(area.get("shape") == "rect" and re.fullmatch(r"[0-9]{1,3}(,[0-9]{1,3}){3}", coords),
              "invalid area")
        x, y, right, bottom = map(int, coords.split(","))
        check(0 <= x < right <= 940 and 0 <= y < bottom <= 612, "invalid bounds")
        check(all(right <= a or bottom <= b or x >= c or y >= d for a, b, c, d in boxes),
              "overlapping map regions")
        boxes.append((x, y, right, bottom))
        url = destination(area)
        check(url not in links, "duplicate map entry")
        links[url] = coords
    check(links, "empty partner map")
    return links


def extract(url, body):
    check(url in SOURCES, "unsupported source")
    parser = StorePage()
    parser.feed(body.decode("gb18030" if url == MAXSUN else "utf-8"))
    parser.close()
    root = parser.root
    canon = [a.get("href") for a in root.iter("link") if a.get("rel") == "canonical"]
    if url == MAXSUN:
        check(not canon or canon == [url], "wrong canonical")
        return partner_map(root)
    check(canon == [url] and "佰维存储" in content(one(root.iter("title"), "title")),
          "wrong BIWIN page")
    footer = one((n for n in root.iter("div") if "index-footer" in (n.get("class") or "").split()),
                 "footer")
    group = one((n for n in footer.iter("div") if any(content(dt) == "友情链接"
                 for dt in n.findall("dt"))), "footer group")
    link = one((a for a in group.findall("dl/dd/a") if content(a) == "HP惠普"), "HP link")
    check(destination(link) == HP, "changed HP link")
    return {HP: "友情链接 / HP惠普"}


def checked_targets(folder, log, limit):
    """Tie a page to its slot in a sealed capture, accepting old hand exports as leads only."""
    if not any((folder / n).exists() for n in ("intent.json", "integrity.json")):
        return None, None, None
    manifest = read(folder, "integrity.json")
    meta = json.loads(manifest, object_pairs_hook=unique_object)
    raw = read(folder, "intent.json")
    intent = json.loads(raw, object_pairs_hook=unique_object)
    check(isinstance(meta, dict) and isinstance(intent, dict), "invalid archive")
    files, targets = meta.get("files"), intent.get("targets")
    check(isinstance(files, dict) and files.get("requests.json") == digest(log)
          and files.get("intent.json") == digest(raw), "archive digest mismatch")
    check(isinstance(targets, list) and all(isinstance(x, str) for x in targets)
          and len(set(targets)) == len(targets), "invalid intent targets")
    start, finish = instant(intent.get("started_at")), instant(meta.get("available"))
    check(start <= finish <= limit, "batch unavailable by cutoff or in future")
    return targets, files, (start, finish, digest(manifest))


def inspect_page(folder, row, limit, name, files, bounds):
    status = row.get("http")
    check(type(status) is int and 100 <= status <= 599, "invalid HTTP status")
    check(status == 200, f"HTTP {status}")
    check(row.get("status") == "ok" and row.get("mime") == "text/html"
          and row.get("final_url", row["url"]) == row["url"], "unexpected response")
    start, end = instant(row.get("start")), instant(row.get("end"))
    check(start <= end <= limit, "invalid time, future or after cutoff")
    server = parsedate_to_datetime(row["server_date"])
    check(server.tzinfo and format_datetime(server, usegmt=True) == row["server_date"]
          and start.replace(microsecond=0) <= server <= end, "server clock mismatch")
    if bounds:
        check(bounds[0] <= start <= end <= bounds[1], "request outside batch")
        check(files.get(name) == row.get("sha256") and row.get("sha256"), "page not pinned")
    body = read(folder, name)
    check(digest(body) == row.get("sha256"), "page digest mismatch")
    return name, extract(row["url"], body)


def review(folders, cutoff):
    limit = min(instant(cutoff), datetime.now(timezone.utc))
    sources, seeds, failures = [], {}, []
    for batch, folder in enumerate(folders, 1):
        raw = read(folder, "requests.json")
        rows = json.loads(raw, object_pairs_hook=unique_object)
        check(isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get("url"), str)
              for r in rows), "invalid request log")
        selected = [r for r in rows if r["url"] in SOURCES]
        targets, files, bounds = checked_targets(folder, raw, limit)
        if targets is not None:
            check([r["url"] for r in selected] == [url for url in targets if url in SOURCES],
                  "intent/request mismatch")
        slots = [f"{targets.index(r['url'])}.html" if targets else SOURCES[r["url"]] for r in selected]
        check(selected and len(set(slots)) == len(selected),
              "missing or ambiguous page receipts")
        for row, slot in zip(selected, slots, strict=True):
            url = row["url"]
            try:
                name, links = inspect_page(folder, row, limit, slot, files, bounds)
            except (ValueError, TypeError, KeyError, OSError, OverflowError, IndexError) as exc:
                reason = str(exc) if isinstance(exc, Rejected) else "invalid page or response metadata"
                failures.append(dict(batch=batch, url=url, reason=reason))
                continue
            sources.append(dict(batch=batch, file=name, url=url, observed_at=row["end"],
                                sha256=row["sha256"], log_sha256=digest(raw),
                                evidence="铭瑄 / Maphezuo" if url == MAXSUN else "佰维 / 页脚"))
            if bounds:
                sources[-1].update(manifest_sha256=bounds[2], available=bounds[1].isoformat())
            for target, locator in links.items():
                seeds.setdefault(target, []).append([len(sources), locator])
    return dict(publishable=False, scope="仅厂商网页外链，店铺归属、自营、商品和价格均未核实",
                cutoff=cutoff, sources=sources, seeds=seeds, failures=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path, help="offline receipt directories")
    parser.add_argument("--cutoff", required=True, help="ISO 8601 timestamp with UTC offset")
    args = parser.parse_args()
    try:
        result = review(args.folders, args.cutoff)
    except (ValueError, TypeError, OSError, OverflowError) as exc:
        reason = str(exc) if isinstance(exc, Rejected) else "invalid receipt"
        result = dict(publishable=False, sources=[], seeds={}, failures=[dict(reason=reason)])
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return int(bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
