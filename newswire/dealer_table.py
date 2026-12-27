"""Replay public graphics-card dealer quotes. No remote calls or checkout actions."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime, format_datetime
import json
from pathlib import Path
import re

from . import files
from .brand_store import Page, check, content, digest, one, read
from .model import parse_time

HOST = "https://www.jinyingpc.com"
LIST = HOST + "/index/gcard"
DETAIL = LIST + "/detail?id="
MAX_HTML = 4_000_000
HEAD = ["图片", "显卡型号", "规格摘要", "别名", "单价", "含税单价", "库存状态", "活动&备注", "操作"]


def fields(node, css):
    return [el for el in node.iter() if css in (el.get("class") or "").split()]


def field(node, css):
    return one(fields(node, css), css)


def text(node, css):
    return content(field(node, css))


def value(label):
    check(re.fullmatch(r"¥[1-9][0-9]{0,6}", label), "missing or ambiguous CNY amount")
    return int(label[1:])


def document(data):
    check(0 < len(data) <= MAX_HTML, "empty or oversize HTML")
    parser = Page()
    parser.feed(data.decode("utf-8"))
    parser.close()
    return parser.root


def parse_list(data):
    root = document(data)
    stamp = text(root, "update-time")
    m = re.fullmatch(r"报价更新时间[：:]\s*(\d{4}-\d\d-\d\d \d\d:\d\d)", stamp)
    check(m, "missing list clock")
    datetime.strptime(m[1], "%Y-%m-%d %H:%M")
    counts = {content(n) for n in fields(root, "mt-count")}
    total = re.fullmatch(r"共\s*(\d+)\s*条", one(counts, "list count"))
    check(total, "missing list count")
    table = field(root, "param-table")
    headers = [content(th).removesuffix("↕").strip() for th in table.iter("th")]
    check(headers == HEAD, "unexpected columns")
    records = {}
    for row in table.iter("tr"):
        if not fields(row, "model-col") or not row.findall("td"):
            continue
        cells = row.findall("td")
        check(len(cells) == len(HEAD), "ambiguous row")
        model = field(row, "model-col")
        name = content(model)
        check(name and name == model.get("data-model"), "model mismatch")
        desc = field(row, "spec-sum-col").get("data-summary")
        specs = (desc or "").split(" / ")
        check(len(specs) >= 3 and all(specs[:3]), "missing specification")
        check(re.fullmatch(r"[1-9]\d{0,2}G", specs[1]), "unknown capacity")
        stock = text(cells[6], "stock-status")
        note = content(cells[7])
        amount, taxed = value(content(cells[4])), value(content(cells[5]))
        check(str(amount) == model.get("data-price") and taxed >= amount, "price mismatch")
        link = field(cells[8], "btn-detail").get("href") or ""
        target = re.fullmatch(r"/index/gcard/detail\?id=([1-9]\d{0,11})", link)
        check(target, "missing product ID")
        key = target[1]
        tag = field(cells[4], "pt-tag")
        check(tag.get("data-id") == key and tag.get("data-cat") == "gcard", "product link mismatch")
        check(key not in records, "duplicate product ID")
        check(stock and note, "stock or notes missing")
        records[key] = dict(id=key, model=name, gpu=specs[0], gb=int(specs[1][:-1]),
                            memory=specs[2], specification=desc, stock_label=stock,
                            unit_cny=amount, tax_included_cny=taxed, notes=None if note == "-" else note,
                            url=HOST+link, detail_checked=False, available_to_order=None,
                            checkout_cny=None)
    check(records and len(records) == int(total[1]), "partial or empty results")
    return dict(kind="dealer_table", list_url=LIST, update_label=m[1], update_timezone=None,
                rows=list(records.values()))


def confirm_detail(entry, data):
    root = document(data)
    label = [content(n) for n in fields(root, "price-label")]
    amounts = [value(content(n)) for n in fields(root, "price-value")]
    check(label == ["单价", "含税单价"] and amounts == [entry["unit_cny"], entry["tax_included_cny"]],
          "list/detail price mismatch")
    check(text(root, "product-title") == entry["model"], "detail model mismatch")
    expected = {"GPU型号": entry["gpu"], "显存容量": str(entry["gb"])+"G",
                "显存类型": entry["memory"], "库存状态": entry["stock_label"]}
    params = [(text(n, "pl"), text(n, "pv")) for n in fields(root, "param-item")]
    for k, v in expected.items():
        check([b for a, b in params if a == k] == [v], "detail specification or stock mismatch")


def pages(folder, stop, *, pathway=False):
    """Bind original HTML to the local observation, receipt and server clocks."""
    check(folder.is_dir() and not folder.is_symlink(), "invalid receipt folder")
    raw = read(folder, "requests.json")
    receipt = files.decode(read(folder, "integrity.json"))
    hashes = receipt["files"]
    available = parse_time(receipt["available"])
    check(available < stop and available <= datetime.now(timezone.utc), "receipt too late")
    check(digest(raw) == hashes["requests.json"], "unbound request log")
    log = files.decode(raw)
    check(isinstance(log, list), "invalid request log")
    prev, count = None, 0
    results = {}
    for i, row in enumerate(log):
        start, end = parse_time(row["start"]), parse_time(row["end"])
        check((prev is None or prev <= start) and start <= end <= available, "receipt chronology")
        prev = end
        url = row["url"]
        if i == 0 and url == HOST+"/robots.txt" and row["http"] == 404:
            continue
        check(url in (LIST, HOST+"/index/pathway") or re.fullmatch(re.escape(DETAIL)+r"[1-9]\d{0,11}", url)
              or (pathway and re.fullmatch(re.escape(HOST)+r"/index/pathway/(cpu|memory|disk)Detail\?id=[1-9]\d{0,11}", url)),
              "unsupported entry URL")
        check(url not in results and row["http"] == 200 and row["mime"] == "text/html"
              and row["status"] == "ok", "duplicate or failed response")
        clock = parsedate_to_datetime(row["server_date"])
        check(clock.tzinfo is not None and format_datetime(clock, usegmt=True) == row["server_date"]
              and start.replace(microsecond=0) <= clock <= end, "HTTP date")
        name = f"{count}.html"
        count += 1
        buf = read(folder, name)
        check(digest(buf) == hashes[name] == row["sha256"], "unbound response")
        results[url] = (buf, dict(observed_at=row["end"], available_at=receipt["available"],
                                  sha256=row["sha256"], file=name))
    check(set(hashes) == {"requests.json", *(f"{i}.html" for i in range(count))}, "unpaired file")
    return results


def review(folder, cutoff, details=()):
    stop = parse_time(cutoff)
    source = pages(folder, stop)
    check(LIST in source, "missing list")
    html, witness = source.pop(LIST)
    report = parse_list(html)
    # Reject a clock that would still be in the future even in UTC+14.
    earliest = datetime.fromisoformat(report["update_label"]).replace(tzinfo=timezone(timedelta(hours=14)))
    check(earliest <= parse_time(witness["observed_at"]), "future date label")
    by_url = {row["url"]:row for row in report["rows"]}
    for d in details:
        for url, item in pages(d, stop).items():
            check(url not in source and url != LIST, "repeated input")
            source[url] = item
    for url, (data, proof) in source.items():
        if url == HOST+"/index/pathway":
            continue  # Different price fields. Not a second graphics-card table.
        check(url in by_url, "detail not on list")
        row = by_url[url]
        confirm_detail(row, data)
        row.update(detail_checked=True, detail_receipt=proof)
    counts = Counter(r["stock_label"] for r in report["rows"])
    report.update(receipt=witness, cutoff=cutoff, stock_labels=dict(counts),
                  note="店家报价。页面时间未写时区。库存标签不能证明可购，未核实到手价。")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--detail", action="append", type=Path, default=[])
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args(argv)
    try:
        result = review(args.folder, args.cutoff, args.detail)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError) as exc:
        print(json.dumps({"error": type(exc).__name__, "rows": []}))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
