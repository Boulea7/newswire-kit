"""Compare incremental coverage and actual compact UTF-8 packet costs offline."""
import argparse
import json
from hashlib import sha256
from pathlib import Path

from newswire import paragraph_limits as limits
from scripts import evaluate_paragraph_index as baseline

jobs = limits.jobs


def _measure(packet, refs, originals, protected):
    counts = {k: {"hits": 0, "total": 0} for k in ("core", "mechanism", "limit")}
    chars = text_bytes = paragraphs = flagged = 0
    misses = []
    gained = []
    jobs._require(list(originals) == [d["id"] for d in packet["documents"]], "document mismatch")
    for i, d in enumerate(packet["documents"], 1):
        rows = d["paragraphs"]
        ident = d["id"]
        original = originals[ident]["paragraphs"]
        keep = {p["n"] for p in rows}
        jobs._require(protected[ident] <= keep and rows == [p for p in original if p["n"] in keep]
                      and d["missing_context"] == [p["n"] for p in original if p["n"] not in keep],
                      "dropped or changed evidence")
        paragraphs += len(rows)
        chars += sum(len(p["text"]) for p in rows)
        text_bytes += sum(len(p["text"].encode()) for p in rows)
        flagged += sum(str(n) in d.get("limit_cues", {}) for n in d["missing_context"])
        for k, group in counts.items():
            chosen = set(refs[ident][k])
            group["hits"] += len(chosen & keep)
            group["total"] += len(chosen)
            for output, ns in ((misses, chosen - keep), (gained, (chosen & keep) - protected[ident])):
                if ns:
                    output.append({"position": i, "id": ident, "field": k, "n": sorted(ns)})
    return {"coverage": counts, "index_paragraphs": paragraphs, "index_chars": chars,
            "text_bytes": text_bytes, "index_packet_bytes": len(jobs.compact(packet).encode()),
            "flagged_unread": flagged, "gained": gained, "misses": misses}


def compare(source, reference, max_bytes=None):
    base = baseline.evaluate(source, reference)
    packet = limits.risk.index(source, extra=2)
    docs = jobs._documents(source)
    refs = {r["id"]: r["selection"] for r in reference}
    protected = {d["id"]: {p["n"] for p in d["paragraphs"]} for d in packet["documents"]}
    results = {"algorithm_sha256": sha256(Path(limits.__file__).read_bytes()).hexdigest(),
               "reference_digest": jobs._digest(reference), "extra_text_bytes_per_doc": max_bytes,
               **{k: v for k, v in base.items() if k.startswith("full_") or k in ("source_sha256", "documents")},
               "extra2": _measure(packet, refs, docs, protected)}
    for depth in range(3):
        packet = limits.index(source, depth=depth, max_bytes=max_bytes)
        results[f"depth{depth}"] = _measure(packet, refs, docs, protected)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--extra-text-bytes-per-doc", type=int)
    args = parser.parse_args()
    print(json.dumps(compare(jobs._read(args.source), jobs._read(args.reference),
                             args.extra_text_bytes_per_doc), indent=2))
