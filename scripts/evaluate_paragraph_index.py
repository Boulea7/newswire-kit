"""Compare frozen paragraph choices to an offline reference. No model calls."""
import argparse
import json
from hashlib import sha256
from pathlib import Path

from newswire.paragraph_index import index, jobs


def evaluate(source, reference):
    packet = index(source)
    docs = jobs._documents(source)
    refs = {r["id"]: r for r in reference}
    jobs._require(len(refs) == len(reference) and refs.keys() == docs.keys(), "reference mismatch")
    counts = {k: {"hits": 0, "total": 0, "lead_hits": 0} for k in ("core", "mechanism", "limit")}
    full = {"review_only": True, "source_sha256": packet["source_sha256"], "documents": list(docs.values())}
    summary = {"source_sha256": packet["source_sha256"], "documents": len(docs), "coverage": counts,
               "full_chars": 0, "index_chars": 0, "lead_chars": 0, "full_paragraphs": 0, "index_paragraphs": 0,
               "full_packet_bytes": len(jobs.compact(full).encode()),
               "index_packet_bytes": len(jobs.compact(packet).encode()), "misses": []}
    for i, doc in enumerate(packet["documents"], 1):
        original, ref = docs[doc["id"]], refs[doc["id"]]
        selected = jobs._selected(original, ref["selection"], False)
        jobs._require(ref["count"] == doc["count"] and
                      all(ref["text"][str(p["n"])] == p["text"] for p in selected["paragraphs"]),
                      "reference evidence mismatch")
        keep = {p["n"] for p in doc["paragraphs"]}
        lead = set(range(1, len(keep) + 1))
        summary["full_paragraphs"] += doc["count"]
        summary["index_paragraphs"] += len(keep)
        for name, rows in (("full", original["paragraphs"]), ("index", doc["paragraphs"]),
                           ("lead", original["paragraphs"][:len(keep)])):
            summary[name + "_chars"] += sum(len(p["text"]) for p in rows)
        missing = {}
        for k, group in counts.items():
            chosen = set(ref["selection"][k])
            group["hits"] += len(keep & chosen)
            group["total"] += len(chosen)
            group["lead_hits"] += len(lead & chosen)
            if chosen - keep:
                missing[k] = sorted(chosen - keep)
        if missing:
            summary["misses"].append({"position": i, "id": doc["id"], "missing": missing})
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    result = evaluate(jobs._read(args.source), jobs._read(args.reference))
    result["algorithm_sha256"] = sha256((Path(__file__).resolve().parents[1] /
                                         "newswire/paragraph_index.py").read_bytes()).hexdigest()
    result["reference_sha256"] = sha256(args.reference.read_bytes()).hexdigest()
    print(json.dumps(result, indent=2))
