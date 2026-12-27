"""Reconcile one offline promotional claim using integer fen only."""
import argparse
import json
from pathlib import Path

from .model import parse_time

MAX_BYTES = 32768
SCOPE = {"shop", "sku"}
FIXED = ("coupon", "plus", "allowance", "trade_in", "reduction")
RULES = {
    **{kind: {"off_fen"} for kind in FIXED},
    "member_price": {"pack_fen"},
    "percent": {"off_bp", "cap_fen", "rounding"},
    "cross_shop": {"basket_fen", "basket_off_fen", "allocated_fen"},
}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _fields(obj, keys):
    _require(type(obj) is dict and obj.keys() <= keys, "invalid object or unexpected field")
    for key, value in obj.items():
        if value is None:
            continue
        if key.endswith("_fen") or key in ("packs", "pieces", "off_bp"):
            low = int(key in ("packs", "pieces", "off_bp", "pack_fen"))
            high = 10_000 if not key.endswith("_fen") else 10**12
            _require(type(value) is int and low <= value <= high, f"invalid integer {key}")
        elif key in ("limited", "eligible", "stackable", "complete", "uncapped"):
            _require(type(value) is bool, f"invalid flag {key}")
        elif key in SCOPE | {"region", "id"}:
            _require(type(value) is str and 1 <= len(value) <= 96
                     and value.isprintable() and value == value.strip(), f"invalid {key}")
        elif key.endswith("_at"):
            parse_time(value)


def _validate(row):
    _fields(row, SCOPE | {"pack_fen", "packs", "pieces", "region", "shipping_fen", "tax_fen",
                          "limited", "observed_at", "starts_at", "ends_at", "stackable", "complete",
                          "claim", "steps", "presale"})
    claim = row.get("claim")
    if claim is not None:
        _fields(claim, SCOPE | {"amount_fen", "basis"})
        _require(claim.get("basis") in (None, "goods", "order", "piece", "pack", "balance", "deposit"),
                 "invalid claim basis")
    if row.get("presale") is not None:
        _fields(row["presale"], {"paid_fen", "credit_fen", "balance_fen"})
    steps = row.get("steps")
    if steps is None:
        return
    _require(type(steps) is list and len(steps) <= 16, "expected at most 16 steps")
    seen = set()
    for step in steps:
        _require(type(step) is dict and type(step.get("kind")) is str
                 and step["kind"] in RULES, "invalid step kind")
        keys = SCOPE | {"kind", "id", "eligible", "threshold_fen"} | RULES[step["kind"]]
        if step["kind"] == "percent":
            keys.add("uncapped")
        _fields(step, keys)
        _require(not step.get("uncapped") or step.get("cap_fen") is None, "conflicting cap")
        _require(step.get("rounding") in (None, "floor", "half_up"), "invalid rounding")
        _require(step.get("id") and step["id"] not in seen, "missing or duplicate step id")
        seen.add(step["id"])


def _discount(step, current, packs, index):
    """Return the discount, or an explanation if the step is indeterminate."""
    kind = step["kind"]
    missing = sorted(k for k in RULES[kind] | {"threshold_fen"} if step.get(k) is None)
    if step.get("uncapped"):
        missing.remove("cap_fen")
    if missing:
        return None, "missing_" + "_".join(missing)
    if kind == "cross_shop":
        basket, total, share = step["basket_fen"], step["basket_off_fen"], step["allocated_fen"]
        if basket < step["threshold_fen"]:
            return None, "below_threshold"
        if not (current <= basket and share <= total <= basket and total - share <= basket - current):
            return None, "inconsistent_allocation"
        return share, None
    if current < step["threshold_fen"]:
        return None, "below_threshold"
    if kind == "member_price":
        if index:
            return None, "member_price_must_be_first"
        return current - step["pack_fen"] * packs, None
    if kind == "percent":
        offset = 5000 if step["rounding"] == "half_up" else 0
        cap = current if step.get("uncapped") else step["cap_fen"]
        return min(cap, (current * step["off_bp"] + offset) // 10000), None
    return step["off_fen"], None


def check(row):
    """Report arithmetic separately from applicability. No checkout inference."""
    _validate(row)
    claim = row.get("claim") or {}
    steps = row.get("steps") or []
    reasons = []
    trace = []
    result = {"scope": "arithmetic_only", "status": "unverifiable", "reasons": reasons,
              "trace": trace, "basis": claim.get("basis"), "claimed_fen": claim.get("amount_fen"),
              "expected_fen": None, "delta_fen": None}

    def compare(expected, multiplier=1):
        if expected is None or claim.get("amount_fen") is None:
            return
        delta = expected - claim["amount_fen"] * multiplier
        result.update(expected_fen=expected, multiplier=multiplier, delta_fen=delta)
        if not reasons:
            result["status"] = "conflict" if delta or result.get("balance_delta_fen") else "reconciled"

    for key in ("shop", "sku", "packs", "pieces", "pack_fen", "region", "shipping_fen",
                "tax_fen", "limited", "steps"):
        if row.get(key) is None:
            reasons.append("missing_" + key)
    for key in ("basis", "amount_fen"):
        if claim.get(key) is None:
            reasons.append("missing_claim_" + key)
    if row.get("complete") is not True:
        reasons.append("terms_incomplete")
    for label, obj in [("claim", claim)] + [(s["id"], s) for s in steps]:
        for key in ("shop", "sku"):
            if obj.get(key) is None or obj[key] != row.get(key):
                reasons.append(f"{label}.{key}_unconfirmed")
    times = [row.get(k) for k in ("starts_at", "ends_at")]
    if row.get("limited") or any(times):
        if not all(times) or not row.get("observed_at") or row.get("limited") is not True:
            reasons.append("window_unconfirmed")
        elif not parse_time(times[0]) <= parse_time(row["observed_at"]) < parse_time(times[1]):
            reasons.append("outside_window")
    presale = row.get("presale")
    if len(steps) + int(presale is not None) > 1 and row.get("stackable") is not True:
        reasons.append("stacking_unconfirmed")
    for step in steps:
        if step.get("eligible") is not True:
            reasons.append(step["id"] + ".eligibility_unconfirmed")

    if row.get("pack_fen") is None or row.get("packs") is None or row.get("steps") is None:
        return result
    current = row["pack_fen"] * row["packs"]
    result["base_fen"] = current
    for i, step in enumerate(steps):
        off, error = _discount(step, current, row["packs"], i)
        if error or not 0 <= off <= current:
            reasons.append(step["id"] + "." + (error or "invalid_discount"))
            return result
        current -= off
        trace.append({"id": step["id"], "kind": step["kind"], "off_fen": off, "remaining_fen": current})

    paid = balance = None
    if presale is not None:
        paid, credit = presale.get("paid_fen"), presale.get("credit_fen")
        if paid is None or credit is None or not 0 < paid <= credit <= current:
            reasons.append("deposit_terms_unconfirmed")
            return result
        balance = current - credit
        current = paid + balance
        result.update(paid_fen=paid, balance_fen=balance)
        if presale.get("balance_fen") is not None:
            result["balance_delta_fen"] = balance - presale["balance_fen"]
    result["goods_fen"] = current
    basis = claim.get("basis")
    if basis in ("balance", "deposit"):
        if presale is None:
            reasons.append("missing_presale")
        compare(balance if basis == "balance" else paid)
    elif basis == "order":
        if row.get("shipping_fen") is not None and row.get("tax_fen") is not None:
            compare(current + row["shipping_fen"] + row["tax_fen"])
    elif basis == "piece":
        if row.get("pieces") is not None:
            compare(current, row["packs"] * row["pieces"])
    elif basis in ("goods", "pack"):
        compare(current, row["packs"] if basis == "pack" else 1)
    return result


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("input", type=Path, help="one UTF-8 JSON object, at most 32 KiB")
    args = parser.parse_args(argv)
    try:
        with args.input.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        _require(len(raw) <= MAX_BYTES, "input too large")
        result = check(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
