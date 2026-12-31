"""Rebuild a separate, explicitly partial ZOL archive after one decoder failed."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

from . import bulletin_capture as capture, zol_promos as zol


def recover(root, out, intent_pin, requests_pin):
    """No network. Keep the time and failure of the original run. No backdating."""
    ok = zol._require
    ok(root.is_dir() and not root.is_symlink() and not (root/"integrity.json").exists(),
       "expected an unfinished bulletin capture")
    ok(not out.exists() and not out.is_symlink() and not out.resolve().is_relative_to(root.resolve()),
       "need a fresh, separate output directory")

    def load(name, pin):
        data = zol._read(root/name, 128_000)
        ok(sha256(data).hexdigest() == pin, "invalid input digest")
        return zol._json(data)

    plan = load("intent.json", intent_pin)
    logs = load("requests.json", requests_pin)
    targets, kind = capture.plan(plan["targets"])
    ok(kind == plan["kind"] == "zol" and isinstance(logs, list), "expected a ZOL receipt")
    begin = zol._time(plan["started_at"])
    end = capture.now()
    deadline = zol._time(plan["cutoff"])
    ok(begin < end < deadline and (deadline-begin).total_seconds() <= 86400, "deadline passed")
    ok(plan["transport"] in {"curl", "python"}, "unknown transport")
    pages, accepted, hosts, payloads = [], [], {}, {}
    previous = begin
    for record in logs:
        url = record["url"]
        ok(previous <= zol._time(record["start"]) <= zol._time(record["end"]) <= end, "bad clock")
        previous = zol._time(record["end"])
        if record["status"] != "ok":
            ok(record is logs[-1] and record["status"] == "failed" and record["http"] == 200
               and record["reason"] == "UnicodeDecodeError" and url == targets[len(pages)],
               "only a final decoding failure is eligible")
            break
        expected_host = urlsplit(targets[len(pages)]).hostname
        html = expected_host in hosts
        if html:
            ok(url == targets[len(pages)], "not a consecutive prefix")
            name = f"{len(pages)}.html"
            pages.append(url)
        else:
            ok(url == f"https://{expected_host}/robots.txt", "missing policy")
            name = expected_host+".robots.txt"
        data = zol._read(root/name, capture.MAX)
        ok(sha256(data).hexdigest() == record["sha256"] and record["http"] == 200, "changed receipt")
        ok(record["mime"] == ("text/html" if html else "text/plain"), "bad type")
        if html:
            ok(hosts[expected_host].can_fetch(capture.http.BOT, url), "disallowed by policy")
            capture.validate_page(data, kind)
        else:
            hosts[expected_host] = capture.http.rules(data)[0]
        accepted.append(record)
        payloads[name] = data
    else:
        raise ValueError("missing decoder failure")
    ok(pages and {f.name for f in root.iterdir()} == set(payloads) | {"requests.json", "intent.json"},
       "unexpected files or empty prefix")
    provenance = dict(partial=True, source_intent=intent_pin, source_requests=requests_pin,
                      skipped=targets[len(pages):], reason="UnicodeDecodeError",
                      received_until=previous.isoformat())
    # A policy requested for the failed article's host might have no retained page.
    needed = {urlsplit(p).hostname for p in pages}
    payloads = {k: v for k, v in payloads.items() if k.endswith(".html")
                or k.removesuffix(".robots.txt") in needed}
    accepted = [r for r in accepted if urlsplit(r["url"]).hostname in needed]
    out.mkdir(mode=0o700, parents=True)
    pins = {}

    def put(name, data):
        if not isinstance(data, bytes):
            data = (json.dumps(data, sort_keys=True) + "\n").encode()
        with (out/name).open("xb") as h:
            h.write(data)
        pins[name] = sha256(data).hexdigest()
    for name, data in payloads.items():
        put(name, data)
    put("intent.json", dict(plan, targets=pages, recovery=provenance))
    put("requests.json", accepted)
    now = capture.now()
    ok(end <= now < deadline, "deadline passed during write")
    put("integrity.json", dict(files=pins.copy(), available=now.isoformat(), recovery=provenance))
    ok(len(list(zol._pages(out))) == len(pages), "replay mismatch")
    return dict(partial=True, pages=len(pages), skipped=len(targets)-len(pages),
                available=now.isoformat(), sha256=pins["integrity.json"], verified_retail=False)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("--intent-pin", required=True)
    cli.add_argument("--requests-pin", required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args(argv)
    try:
        result = recover(args.input, args.out, args.intent_pin, args.requests_pin)
    except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, RecursionError):
        cli.error("invalid archives, hashes, deadline or receipt type")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
