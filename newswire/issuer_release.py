"""Replay authorized local issuer notices without inferring a publication time."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .files import lines
from .model import parse_time

_CN = timezone(timedelta(hours=8))
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _text(value, pattern, reason):
    _require(isinstance(value, str) and re.fullmatch(pattern, value), reason)
    return value


def _date(value):
    _text(value, r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "invalid_date")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("invalid_date") from None


def _millis(value):
    _require(type(value) is int and 10**12 <= value < 10**13, "invalid_epoch_ms")
    return (_EPOCH + timedelta(milliseconds=value)).astimezone(_CN)


def _display(value):
    _text(value, r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}(?::[0-9]{3})?",
          "invalid_display_time")
    try:
        return datetime.fromisoformat(value[:19] + value[19:].replace(":", ".")).replace(tzinfo=_CN)
    except ValueError:
        raise ValueError("invalid_display_time") from None


def _select(source, response, item_id):
    """Select exactly one matching item. The two ID namespaces are independent."""
    _require(isinstance(response, dict), "invalid_response")
    if source == "cninfo":
        key = "announcementId"
        active = [key for key in ("announcement", "announcements", "classifiedAnnouncements")
                  if response.get(key) not in (None, [])]
        _require(len(active) == 1, "missing_or_ambiguous_container")
        if active[0] == "announcement":
            items = [response["announcement"]]
        elif active[0] == "announcements":
            items = response["announcements"]
        else:
            groups = response.get("classifiedAnnouncements")
            _require(isinstance(groups, list) and all(isinstance(g, list) for g in groups),
                     "invalid_cninfo_list")
            items = [item for group in groups for item in group]
    else:
        key = "art_code"
        data = response.get("data")
        _require(isinstance(data, dict), "invalid_eastmoney_data")
        _require(not ("list" in data and "art_code" in data), "missing_or_ambiguous_container")
        items = data.get("list", [data])
    _require(isinstance(items, list) and all(isinstance(i, dict) for i in items), "invalid_list")
    matches = [i for i in items if i.get(key) == item_id]
    _require(len(matches) == 1, "missing_or_ambiguous_id")
    return matches[0]


def _metadata(source, item):
    stored = displayed = day = None
    if source == "cninfo":
        code = item.get("secCode")
        if item.get("announcementTime") is not None:
            day = _millis(item["announcementTime"]).date().isoformat()
        if item.get("storageTime") is not None:
            stored = _millis(item["storageTime"])
    else:
        _require(not ("codes" in item and "security" in item), "ambiguous_company")
        companies = item.get("codes", item.get("security"))
        _require(isinstance(companies, list) and len(companies) == 1
                 and isinstance(companies[0], dict), "ambiguous_company")
        code = companies[0].get("stock_code" if "codes" in item else "stock")
        if item.get("notice_date") is not None:
            raw = _text(item["notice_date"], r"[0-9]{4}-[0-9]{2}-[0-9]{2}( 00:00:00)?",
                        "invalid_notice_date")
            day = _date(raw[:10])
        if item.get("display_time") is not None:
            displayed = _display(item["display_time"])
    return _text(code, r"[0-9]{6}", "invalid_company"), day, stored, displayed


def _verify_pdf(folder, digest):
    path = folder / (digest + ".pdf")
    _require(not path.is_symlink() and path.is_file(), "missing_local_pdf")
    with path.open("rb") as stream:
        _require(stream.read(5) == b"%PDF-", "invalid_pdf_header")
        stream.seek(0)
        _require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, "pdf_hash_mismatch")


def _observation(row, folder, verified, cutoff):
    status = row.get("http")
    _require(type(status) is int and 100 <= status <= 599, "invalid_http")
    if status != 200:
        raise ValueError(f"http_{status}")
    _require(row.get("observed_at") and row.get("available_at"), "missing_witness_clock")
    observed, available = (parse_time(row[k]) for k in ("observed_at", "available_at"))
    _require(observed <= available, "availability_before_observation")
    _require(available < cutoff, "at_or_after_cutoff")
    source = row.get("source")
    _require(source in ("cninfo", "eastmoney"), "invalid_source")
    pattern = r"[0-9]{1,32}" if source == "cninfo" else r"AN[0-9]{1,32}"
    item_id = _text(row.get("id"), pattern, "invalid_id")
    item = _select(source, row.get("response"), item_id)
    company, day, stored, displayed = _metadata(source, item)
    _require(company == row.get("company"), "company_mismatch")
    number = row.get("notice_number")
    if number is not None:
        _text(number, r"[0-9]{4}-[0-9]{1,8}", "invalid_notice_number")
    signed = row.get("signed_on")
    if signed is not None:
        _date(signed)
    digest = _text(row.get("pdf_sha256"), r"[0-9a-f]{64}", "missing_or_invalid_digest")
    if digest not in verified:
        _verify_pdf(folder, digest)
        verified.add(digest)
    warnings = []
    if day is None:
        warnings.append("missing_notice_date")
    if not (stored or displayed):
        warnings.append("missing_platform_clock")
    if any(t and t > observed for t in (stored, displayed)):
        warnings.append("platform_clock_after_observation")
    return digest, dict(source=source, id=item_id, company=company, notice_number=number,
                        notice_date=day, signed_on=signed,
                        stored_at=stored.isoformat() if stored else None,
                        displayed_at=displayed.isoformat() if displayed else None,
                        observed_at=observed.isoformat(), available_at=available.isoformat(),
                        warnings=warnings)


def replay(rows, pdf_dir, cutoff):
    """Group identical bytes once, preserving discrepancies and all clock roles."""
    stop = parse_time(cutoff)
    groups = defaultdict(list)
    identifiers = defaultdict(set)
    failures = []
    verified = set()
    for n, row in enumerate(rows, 1):
        try:
            _require(isinstance(row, dict), "invalid_record")
            digest, obs = _observation(row, Path(pdf_dir), verified, stop)
        except (OSError, ValueError) as exc:
            reason = "unreadable_pdf" if isinstance(exc, OSError) else str(exc)
            failures.append({"record": n, "reason": reason})
            continue
        groups[digest].append(obs)
        identifiers[obs["source"], obs["id"]].add(digest)
        if obs["notice_number"]:
            identifiers["issuer", obs["company"], obs["notice_number"]].add(digest)

    conflicts = {digest for hashes in identifiers.values() if len(hashes) > 1 for digest in hashes}
    chains = []
    for digest, observations in sorted(groups.items()):
        issues = []
        if digest in conflicts:
            issues.append("multiple_pdfs_for_identifier")
        for key in ("company", "notice_number", "notice_date", "signed_on"):
            if len({o[key] for o in observations if o[key] is not None}) > 1:
                issues.append("conflicting_" + key)
        observations.sort(key=lambda o: (parse_time(o["available_at"]), o["source"], o["id"]))
        chains.append(dict(pdf_sha256=digest, published_at=None, issues=issues,
                           observations=observations))
    return dict(cutoff=stop.isoformat(), chains=chains, failures=failures)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="authorized local NDJSON snapshots")
    parser.add_argument("--pdf-dir", type=Path, required=True, help="local SHA-256 named PDFs")
    parser.add_argument("--cutoff", required=True, help="exclusive timestamp including UTC offset")
    args = parser.parse_args(argv)
    try:
        _require(not args.manifest.is_symlink() and args.manifest.is_file(), "invalid manifest")
        _require(not args.pdf_dir.is_symlink() and args.pdf_dir.is_dir(), "invalid PDF directory")
        report = replay(lines(args.manifest), args.pdf_dir, args.cutoff)
    except (ValueError, OSError) as exc:
        parser.error("unreadable local input" if isinstance(exc, OSError) else str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
