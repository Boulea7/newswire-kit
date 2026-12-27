"""Replay one public CPU, RAM and drive list with a separate clock per section."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re

from .dealer_table import HOST, check, content, document, field, fields, pages, parse_time, text, value

LIST = HOST + "/index/pathway"
SECTIONS = {"amd-cpu": ("AMD CPU 报价", "cpu"), "intel-cpu": ("Intel CPU 报价", "cpu"),
            "memory": ("内存报价", "memory"), "disk": ("硬盘报价", "disk")}
CELLS = ["td-model", "td-price", "td-stock", "td-detail", "td-toggle"]


def clean(s):
    return " ".join((s or "").split())


def marker(tag):
    # A comparison with an unspecified previous quote has no usable date.
    raw, state, label = tag.get("data-diff"), tag.get("data-state"), tag.get("title", "")
    if state == "none":
        check(raw is None and label.startswith("暂无改价记录"), "ambiguous no-history marker")
        return None
    if state == "flat":
        check(raw == "0" and label.startswith("近期价格无变动"), "ambiguous flat marker")
        return 0
    check(re.fullmatch(r"-?[1-9][0-9]{0,6}", raw or ""), "missing period difference")
    delta = int(raw)
    check(state == ("up" if delta > 0 else "down") and
          re.match(rf"较上期 {re.escape(f'{delta:+d}')} 元(?:，|$)", label), "inconsistent period marker")
    return delta


def parse_row(row, section, group):
    cells = row.findall("td")
    check([c.get("class") for c in cells] == CELLS, "changed cells")
    m, price, stock, detail, _ = cells
    check([x.tag for x in m] in (["text", "div"], ["text", "span", "div"]), "ambiguous model")
    model = clean(m[0].text)
    spec = field(m, "td-spec")
    desc = content(spec)
    check(model and desc and clean(spec.get("title")) == desc == clean(row.get("data-spec")),
          "missing or inconsistent specification")
    check(m[-1] is spec, "ambiguous specification")
    badge = None
    if len(m) == 3:
        badge = text(m, "q-tag")
        check((section == "memory" and badge in {"DDR3", "DDR4", "DDR5"} and
               desc.startswith(badge+" · ")) or
              (section == "disk" and badge in {"M.2", "SATA"} and
               ("SATA" if badge == "M.2" else "M.2") not in desc.upper()), "conflicting badge")
    amount = value(content(price))
    for node in (m, price, field(detail, "btn-copy")):
        check(clean(node.get("data-copy-nospec")) == f"{model} 单价:¥{amount}" and
              clean(node.get("data-copy")) == f"{model} {desc} 单价:¥{amount}", "copy mismatch")
    kind = SECTIONS[section][1]
    tag = field(price, "pt-tag")
    code = tag.get("data-id", "")
    check(tag.get("data-cat") == kind and re.fullmatch(r"[1-9][0-9]{0,11}", code),
          "invalid product ID")
    href = field(detail, "btn-detail").get("href")
    check(href == f"/index/pathway/{kind}Detail?id={code}", "different product")
    label = text(stock, "q-stock")
    check(label in {"充足", "少量", "订货"} and content(stock) == label, "unknown stock label")
    package = None
    if kind == "cpu":
        package = "散片" if group.endswith("散片") else "原盒" if group.endswith("原盒") else None
        formats = [x for x in desc.split(" · ") if x in {"散片", "盒装", "原盒"}]
        check(package and formats == ["散片" if package == "散片" else "盒装"] and
              group.lower().startswith(section.split("-")[0]),
              "processor packaging or supplier mismatch")
    return dict(id=kind+"/"+code, group=group, section=section, model=model, specification=desc, badge=badge,
                package=package, currency="CNY", unit_cny=amount, tax_included=None,
                stock_label=label, url=HOST+href, marker=tag.get("data-state"),
                marker_cny=marker(tag), comparison_date=None, day_change_cny=None,
                detail_checked=False, available_to_order=None, checkout_cny=None)


def parse_list(data):
    root = document(data)
    check(data.rstrip().lower().endswith(b"</html>"), "incomplete page")
    clocks, records = {}, {}
    tables = 0
    for section in fields(root, "q-section"):
        key = (section.get("id") or "").removeprefix("q-section-")
        check(key in SECTIONS and key not in clocks, "unknown or duplicate section")
        header = field(section, "q-section-header")
        label = text(header, "q-time")
        check(content(header).replace(" ", "") == (SECTIONS[key][0]+label).replace(" ", ""),
              "mismatched section heading")
        match = re.fullmatch(r"更新 (\d{4}-\d\d-\d\d \d\d:\d\d)", label)
        check(match, "missing section update clock")
        datetime.strptime(match[1], "%Y-%m-%d %H:%M")
        clocks[key] = match[1]
        pending = None
        seen = set()
        for node in section:
            classes = (node.get("class") or "").split()
            if "q-group-title" in classes:
                group = content(node)
                check(group and not pending and group not in seen, "ambiguous group")
                pending = group
            elif "q-table" in classes:
                tables += 1
                check(node.tag == "table", "unexpected layout")
                if "q-pad" in classes:
                    check(not pending and not content(node) and not fields(node, "pt-tag"), "nonempty spacer")
                    continue
                check(pending and [content(x) for x in node.iter("th")] ==
                      ["型号", "单价", "库存", "详情"], "unknown price column or group")
                rows = node.findall("tbody/tr")
                check(rows and len(rows) == len(list(node.iter("tr"))) - 1, "partial group")
                for row in rows:
                    entry = parse_row(row, key, pending)
                    check(entry["id"] not in records, "duplicate product")
                    entry["update_label"] = clocks[key]
                    records[entry["id"]] = entry
                seen.add(pending)
                pending = None
        check(seen and not pending, "section incomplete")
    check(set(clocks) == set(SECTIONS) and tables == len(fields(root, "q-table")) and
          len(records) == len(fields(root, "pt-tag")) == len(fields(root, "btn-detail")),
          "partial list or orphan quote")
    return dict(kind="dealer_pathway", list_url=LIST, update_labels=clocks, update_timezone=None,
                rows=list(records.values()))


def confirm_detail(entry, data):
    """Compare the seller's fields, retaining the separate observation time."""
    root = document(data)
    check(data.rstrip().lower().endswith(b"</html>"), "incomplete detail")
    check(text(root, "product-title") == entry["model"], "another product")
    check(text(root, "price-label") == "单价" and value(text(root, "price-value")) == entry["unit_cny"],
          "different detail price")
    pairs = [(text(x, "pl"), text(x, "pv")) for x in fields(root, "param-item")]
    params = dict(pairs)
    check(len(params) == len(pairs) and params.get("库存状态") == entry["stock_label"],
          "ambiguous properties or different stock label")
    spec = entry["specification"].split(" · ")

    def require(key):
        check(params.get(key), f"missing {key}")
        return params[key]

    if entry["package"]:
        expected = [require("插槽"), require("核心数")+"核"+require("线程数")+"线程", require("主频"),
                    "睿频"+require("睿频"), require("缓存"), require("功耗"),
                    "散片" if entry["package"] == "散片" else "盒装"]
        check(require("包装") == expected[-1], "packaging conflict")
        if require("核显") == "无":
            expected.append("无核显")
    elif entry["section"] == "memory":
        expected = [require(x) for x in ("内存代数", "容量", "频率")]
        for key in ("颗粒", "颜色"):
            if key in params:
                descriptor = require(key)
                if descriptor not in entry["model"]:
                    expected.append(descriptor)
    else:
        expected = [require(x) for x in ("类型", "容量", "接口")]
        if "协议" in params:
            expected.append(require("协议"))
        if "颗粒" in params:
            expected.append(require("颗粒").removesuffix("颗粒")+"颗粒")
        if "速度/转速" in params:
            expected.append(require("速度/转速"))
    check(spec == expected, "specification differs or unsupported variant")


def review(folder, cutoff, details=()):
    stop = parse_time(cutoff)
    captured = pages(folder, stop, pathway=True)
    check(LIST in captured, "no pathway list")
    data, receipt = captured.pop(LIST)
    report = parse_list(data)
    by_url = {r["url"]: r for r in report["rows"]}
    documents = {u: v for u, v in captured.items() if u.startswith(LIST+"/")}
    for detail in details:
        received = pages(detail, stop, pathway=True)
        check(received, "empty detail folder")
        for url, evidence in received.items():
            check(url in by_url and url not in documents, "unrelated or duplicate detail")
            documents[url] = evidence
    for url, (page, evidence) in documents.items():
        check(url in by_url, "unlinked detail")
        entry = by_url[url]
        confirm_detail(entry, page)
        entry.update(detail_checked=True, detail_receipt=evidence)
    report.update(receipt=receipt, cutoff=cutoff, sections=dict(Counter(r["section"] for r in report["rows"])),
                  matched_details=len(documents),
                  note="通路单价。各栏更新标签未列时区。上期日期、税费和成交条件均未知。订货不计现货。")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--detail", action="append", type=Path, default=[])
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args(argv)
    try:
        report = review(args.folder, args.cutoff, args.detail)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError) as exc:
        print(json.dumps({"error": type(exc).__name__, "rows": []}))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
