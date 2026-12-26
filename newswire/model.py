"""The local evidence boundary. Values outside the schema never enter a packet."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

DESKS = ("ai", "hardware")
ORIGINS = ("primary", "report", "community", "retail", "aggregator")
KINDS = ("rss", "atom", "jsonfeed", "github", "sse", "manual")
BASIS = ("explicit", "date", "unknown", "assumed")
TOKEN = re.compile(r"[a-z][a-z0-9._-]{0,47}")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
CLOCK = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
SECRET = re.compile(r"token|secret|passwd|password|authorization|cookie|^auth$|session|signature|(?:api|access)[_-]?key|^sign$|^sig$|credential|x-amz-|webhook", re.I)


def parse_time(value: str) -> datetime:
    if not isinstance(value, str) or not CLOCK.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("expected timestamp with a known UTC offset")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (OverflowError, ValueError) as exc:
        raise ValueError("invalid calendar timestamp") from exc


def public_url(url: str) -> str:
    """Syntactic guard for citations. Fetch has its own network checks."""
    if (not isinstance(url, str) or not 9 <= len(url) <= 4096 or CONTROL.search(url)
            or re.search(r"[\s\\<>\"\x60]", url) or re.search(r"%(?![a-fA-F0-9]{2})", url)):
        raise ValueError("unsafe URL")
    try:
        p = urlsplit(url)
        host = (p.hostname or "").encode("idna").decode("ascii").lower()
        port = p.port
    except (UnicodeError, ValueError) as exc:
        raise ValueError("invalid URL authority") from exc
    labels = host.split(".")
    if (p.scheme != "https" or p.username is not None or p.password is not None
            or p.netloc.endswith(":") or port not in (None, 443, 9443)
            or len(host) > 253 or len(labels) < 2 or not labels[-1][0:1].isalpha()
            or any(not LABEL.fullmatch(s) for s in labels)
            or labels[-1] in {"local", "internal", "lan", "localhost", "home", "arpa", "onion"}
            or "localhost" in labels):
        raise ValueError("public HTTPS DNS URL required")
    if CONTROL.search(unquote(url)) or "\\" in unquote(url) or "/webhook/" in unquote(p.path).lower():
        raise ValueError("unsafe path")
    for key, _ in parse_qsl(p.query + "&" + p.fragment, keep_blank_values=True, max_num_fields=80):
        if SECRET.search(key):
            raise ValueError("private URL parameters are not allowed")
    netloc = host + (":9443" if port == 9443 else "")
    return urlunsplit(("https", netloc, p.path or "/", p.query, p.fragment))


def _choice(data, key, choices):
    if not isinstance(data.get(key), str) or data[key] not in choices:
        raise ValueError(f"invalid {key}")
    return data[key]


def _name(data, key):
    if not isinstance(data.get(key), str) or not TOKEN.fullmatch(data[key]):
        raise ValueError(f"invalid {key}")
    return data[key]


def _plain(value, key, limit, required=True):
    if not isinstance(value, str) or CONTROL.search(value) or len(value) > limit:
        raise ValueError(f"invalid {key}")
    result = " ".join(value.split())
    if required and not result:
        raise ValueError(f"missing {key}")
    result.encode("utf-8")
    return result


def _common(data):
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    return dict(desk=_choice(data, "desk", DESKS), topic=_name(data, "topic"),
                family=_name(data, "family"), origin=_choice(data, "origin", ORIGINS),
                url=public_url(data.get("url")))


def validate_source(source: dict) -> dict:
    item = _common(source)
    item.update(id=_name(source, "id"), kind=_choice(source, "kind", KINDS))
    for key in ("name", "note"):
        if key in source:
            item[key] = _plain(source[key], key, 480)
    return item


def normalize(record: dict) -> dict:
    row = _common(record)
    row.update(source=_name(record, "source"), mode=_choice(record, "mode", ("captured", "backfill")),
               basis=_choice(record, "basis", BASIS), title=_plain(record.get("title"), "title", 300),
               text=_plain(record.get("text", ""), "text", 3000, False),
               observed=parse_time(record.get("observed")).isoformat())
    value = record.get("published")
    if row["basis"] in ("assumed", "explicit"):
        value = parse_time(value).isoformat()
    elif row["basis"] == "date":
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid publication date")
    elif value is not None:
        raise ValueError("unknown time must be null")
    row["published"] = value
    # Repeated observations of the same version share a key. Never allow a
    # backfill to replace a real-time sighting or rewrite the first receipt.
    version = {k: v for k, v in row.items() if k != "observed"}
    raw = json.dumps(version, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    row["id"] = hashlib.sha256(raw.encode()).hexdigest()[:20]
    if "id" in record and record["id"] != row["id"]:
        raise ValueError("observation ID does not match its contents")
    return row
