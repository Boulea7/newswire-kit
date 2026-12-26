"""Audit a local pre-submit receipt, including blocked and incomplete attempts."""
import argparse
from collections import Counter
import json
from pathlib import Path

from . import files, witness
from .model import parse_time

FAILURES = {"login", "challenge", "sold_out", "unclear", "personal", "mismatch", "incomplete"}


def _check(ok):
    if not ok:
        raise ValueError("invalid checkout receipt or inconsistent price breakdown")


def _validate(entry, catalog, practice):
    _check(isinstance(entry, dict) and entry.keys() == {"witness", "review", "failure", "parts"})
    w, r, reason, parts = (entry[k] for k in ("witness", "review", "failure", "parts"))
    _check(isinstance(w, dict) and w.keys() == witness.CAPTURE | {"product"})
    _check(w["via"] == "manual" and type(w["v"]) is int and w["v"] == 2)
    _check(isinstance(r, dict) and isinstance(r.get("watch"), str) and r["watch"] in catalog)
    product = catalog[r["watch"]]
    _check(witness._same_product(w["product"], product) and witness._same_product(r.get("product"), product))
    _check(w["platform"] == product["platform"] and w["evidence"] == r.get("evidence"))
    prefix = "practice-" if practice else "manual-"
    _check(witness._id(w["evidence"]) and w["evidence"].startswith(prefix))
    observed = parse_time(w["observed_at"])
    _check(parse_time(r.get("checked_at")) >= observed)
    _check(isinstance(w["samples"], list) and len(w["samples"]) <= 2)
    for s in w["samples"]:
        _check(isinstance(s, dict) and s.keys() == witness.SAMPLE and parse_time(s["at"]) <= observed)
        _check(s["selection"] == product["selection"] and s["stock"] in ("in_stock", "sold_out", "unknown"))
        _check(all(v is None or witness._positive(v) for v in (s["button_fen"], s["top_fen"])))
    if reason is not None:
        _check(isinstance(reason, str) and reason in FAILURES and parts is None)
        _check(r.keys() == {"watch", "evidence", "product", "checked_at", "approved"}
               and r["approved"] is False)
        return
    _check(r.keys() == witness.CHECKS and r["approved"] is True and r["origin"] == "captured"
           and r["condition_source"] == "checkout")
    _check(all(witness._text(r[k]) for k in ("member", "coupon", "subsidy")))
    _check(isinstance(parts, dict) and parts.keys() == {"goods_fen", "discount_fen"})
    goods, discount, fee = parts["goods_fen"], parts["discount_fen"], r["shipping_fen"]
    _check(witness._positive(goods) and type(discount) is int and 0 <= discount < goods)
    _check(type(fee) is int and fee >= 0 and goods - discount + fee == r["confirmed_total_fen"])
    conditional = any(r[k] != "none" for k in ("member", "coupon", "subsidy"))
    _check(not discount or conditional)
    _check(conditional == bool(r["starts_at"] or r["ends_at"]))
    if conditional:
        _check(parse_time(r["starts_at"]) < parse_time(r["ends_at"]))


def report(batch, cutoff):
    """Keep failed attempts on the timeline so an old low cannot carry forward."""
    _check(isinstance(batch, dict) and batch.keys() == {"schema", "watchlist", "practice", "entries"})
    _check(batch["schema"] == "checkout-v1" and isinstance(batch["watchlist"], list) and batch["watchlist"])
    _check(isinstance(batch["entries"], list) and batch["entries"])
    catalog = witness.catalog(batch["watchlist"])
    practice = any(witness._practice(row) for row in catalog.values())
    _check(batch["practice"] is practice)
    rows, reviews, failures = [], [], Counter()
    notes = {}
    stop = parse_time(cutoff)
    for entry in batch["entries"]:
        _validate(entry, catalog, practice)
        rows.append(entry["witness"])
        reviews.append(entry["review"])
        if entry["failure"] and parse_time(entry["review"]["checked_at"]) < stop:
            failures[entry["failure"]] += 1
            key = entry["review"]["watch"], parse_time(entry["witness"]["observed_at"])
            notes[key] = entry["failure"]
    result = witness.board(rows, reviews, batch["watchlist"], cutoff=cutoff)
    for group in result["groups"]:
        for sample in group["samples"]:
            if sample["observed"] and sample["status"] != "conflicting_observations":
                reason = notes.get((sample["watch"], parse_time(sample["observed"])))
                if reason:
                    sample["failure"] = reason
    result["failures_before_cutoff"] = dict(failures)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        with args.receipt.open("rb") as fp:
            data = fp.read(16_777_217)
        _check(len(data) < 16_777_217)
        out = report(files.decode(data.decode("utf-8-sig")), args.cutoff)
        if args.out.exists() or args.out.is_symlink():
            parser.error("choose a new output path")
        files.save(args.out, out)
        print(json.dumps({k: out[k] for k in ("scope", "status", "failures_before_cutoff")}))
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
