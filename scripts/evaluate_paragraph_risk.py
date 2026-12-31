"""Evaluate both opt-in supplemental reading depths beside the original index."""
import argparse
import json
from hashlib import sha256
from pathlib import Path

from newswire import paragraph_risk as risk
from newswire.paragraph_index import jobs
from scripts import evaluate_paragraph_index as baseline


def compare(source, reference):
    output = {"base": baseline.evaluate(source, reference)}
    for extra in (1, 2):
        packet = risk.index(source, extra=extra)
        ref = {r["id"]: r["selection"] for r in reference}
        counts = {k: {"hits": 0, "total": group["total"], "lead_hits": 0}
                  for k, group in output["base"]["coverage"].items()}
        result = {"coverage": counts, "index_paragraphs": 0, "index_chars": 0, "lead_chars": 0,
                  "index_packet_bytes": len(jobs.compact(packet).encode()), "misses": []}
        for i, doc in enumerate(jobs._documents(source).values(), 1):
            item = packet["documents"][i-1]
            keep = {p["n"] for p in item["paragraphs"]}
            lead = set(range(1, len(keep) + 1))
            result["index_paragraphs"] += len(keep)
            result["index_chars"] += sum(len(p["text"]) for p in item["paragraphs"])
            result["lead_chars"] += sum(len(p["text"]) for p in doc["paragraphs"][:len(keep)])
            missing = {}
            for k, group in counts.items():
                chosen = set(ref[doc["id"]][k])
                group["hits"] += len(chosen & keep)
                group["lead_hits"] += len(chosen & lead)
                if chosen - keep:
                    missing[k] = sorted(chosen - keep)
            if missing:
                result["misses"].append({"position": i, "id": doc["id"], "missing": missing})
        output[str(extra)] = result
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    result = compare(jobs._read(args.source), jobs._read(args.reference))
    result["algorithm_sha256"] = sha256(Path(risk.__file__).read_bytes()).hexdigest()
    result["reference_sha256"] = sha256(args.reference.read_bytes()).hexdigest()
    print(json.dumps(result, indent=2))
