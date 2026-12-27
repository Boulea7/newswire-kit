"""Narrow manual product evidence against official tables. No inference of merchant SKU or paid price."""
import argparse
import json
from pathlib import Path

INTEL = ("https://www.intel.com/content/www/us/en/products/sku/236778/"
         "intel-core-i5-processor-14600kf-24m-cache-up-to-5-30-ghz/ordering.html")
HERA = ("https://www.predatorstorage.com/wp-content/uploads/2026/08/"
        "predator-hera-ddr5-rgb-memory-specifications.pdf#page=3")
TABLES = {
    "i5-14600KF": {
        "source": INTEL,
        "locator": "Ordering and Spec Information",
        "shared": {"processor": "14600KF", "spec_code": "SRN42", "stepping": "B0"},
        "choices": [
            {"part": "CM8071504821014", "packaging": "TRAY"},
            {"part": "BX8071514600KF", "packaging": "BOX"},
            {"part": "BXC8071514600KF", "packaging": "BOX"},
        ],
    },
    "Hera-48-6000-CL28": {
        "source": HERA,
        "locator": "p. 3 / 24GBx2pcs / 6000 / CL28-36-36-72",
        "shared": {"range": "HERA", "total_gb": "48", "modules": "2", "module_gb": "24",
                   "mt_s": "6000", "latency": "CL28", "timing": "CL28-36-36-72"},
        "choices": [
            {"part": "BL.9BWWR.663", "model": "HERA-48GB-6000-1R8-V1", "color": "BLACK"},
            {"part": "BL.9BWWR.664", "model": "HERA-48GB-6000-1R8-V2", "color": "SILVER"},
        ],
    },
}


def narrow(table, observed):
    """Use only singular facts transcribed from one selected option, never search defaults."""
    spec = TABLES[table]
    rows = [dict(spec["shared"], **row) for row in spec["choices"]]
    if not isinstance(observed, dict) or not observed or not observed.keys() <= rows[0].keys():
        raise ValueError("unknown or missing observation field")
    if not all(isinstance(v, str) and 0 < len(v.strip()) <= 100 and v.isascii() for v in observed.values()):
        raise ValueError("expected short, nonempty ASCII labels")
    facts = {k:v.strip().upper() for k, v in observed.items()}
    matches = [row for row in rows if all(row[k] == v for k, v in facts.items())]
    varying = [key for key in rows[0] if len({row[key] for row in matches}) > 1]
    if not matches:
        status = "outside_table_or_conflict"
    elif len(matches) > 1:
        status = "ambiguous"
    elif "part" not in facts:
        status = "part_not_observed"
    else:
        status = "catalog_part_only"
    return dict(table=table, state=status, candidates=[r["part"] for r in matches],
                varying=varying, part=facts.get("part") if status == "catalog_part_only" else None,
                source=spec["source"], locator=spec["locator"], sku=None, checkout_fen=None)


def unique(pairs):
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError("multiple values for one field")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", choices=sorted(TABLES))
    parser.add_argument("observation", type=Path, help="Local JSON with the fields of ONE option.")
    args = parser.parse_args()
    data = json.loads(args.observation.read_text(encoding="utf-8"), object_pairs_hook=unique)
    print(json.dumps(narrow(args.table, data), ensure_ascii=False))


if __name__ == "__main__":
    main()
