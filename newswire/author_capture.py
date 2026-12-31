"""One anonymous, bounded capture of the public Hub model list. No model files."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import fetch, quote_http, release_watch
from .files import decode, write_text
from .model import parse_time

ROOT = "https://huggingface.co"
ENDPOINT = ROOT + "/api/models"
RULES = ROOT + "/robots.txt"


def now():
    return datetime.now(timezone.utc)


def plan(owners):
    if not isinstance(owners, (tuple, list)) or not 1 <= len(owners) <= 40:
        raise ValueError("provide between 1 and 40 public authors")
    links = [ENDPOINT + "?" + quote_http.author_query(author) for author in owners]
    if len({name.lower() for name in owners}) != len(links):
        raise ValueError("duplicate author")
    return links


def capture(directory, owners, cutoff):
    links = plan(owners)
    deadline = parse_time(cutoff)
    start = now()
    if not 0 < (deadline - start).total_seconds() <= 86400:
        raise ValueError("cutoff must be ahead and within 24 hours")
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    pins, requests = {}, []

    def save(name, data):
        raw = data if isinstance(data, bytes) else (json.dumps(data, ensure_ascii=False, sort_keys=True,
                                                              separators=(",", ":")) + "\n").encode()
        with (directory / name).open("xb") as handle:
            handle.write(raw)
        pins[name] = hashlib.sha256(raw).hexdigest()

    save("intent.json", dict(kind="hub_public_author_metadata_v1", targets=links,
                             started_at=start.isoformat(), cutoff=cutoff))

    def get(url, filename, owner=None):
        begin = now()
        if begin >= deadline:
            raise ValueError("cutoff before request")
        record = dict(url=url, start=begin.isoformat(), status="incomplete")
        requests.append(record)
        try:
            raw, mime, server = quote_http._get_checked(ENDPOINT if owner else RULES, model_author=owner)
            record.update(http=200, mime=mime, server_date=server[:64])
            if now() >= deadline:
                raise ValueError("past cutoff")
            if owner is None:
                if mime != "text/plain":
                    raise ValueError("unexpected policy format")
                result = quote_http.rules(raw)
            else:
                if mime != "application/json":
                    raise ValueError("expected JSON")
                rows = decode(raw.decode("utf-8"))
                if not isinstance(rows, list) or len(rows) > 15:
                    raise ValueError("unexpected response shape")
                for item in rows:
                    release_watch._row(item, owner, now())
                result = None
            save(filename, raw)
            record.update(status="ok", sha256=pins[filename])
            return result
        except fetch.FetchError as exc:
            record.update(http=exc.status, retry_after=exc.retry_after)
            raise
        finally:
            record.update(end=now().isoformat())

    failure = None
    try:
        policy, delay = get(RULES, "huggingface.co.robots.txt")
        for i, (link, owner) in enumerate(zip(links, owners, strict=True)):
            if not policy.can_fetch(quote_http.BOT, link):
                raise ValueError("disallowed by robots")
            wait = max(delay, 5)
            if (deadline - now()).total_seconds() <= wait:
                raise ValueError("insufficient time before cutoff")
            time.sleep(wait)
            get(link, f"{i}.html", owner)
    except (OSError, ValueError, http.client.HTTPException, fetch.FetchError, RecursionError) as exc:
        failure = type(exc).__name__
        if requests and requests[-1]["status"] == "incomplete":
            requests[-1]["status"] = "failed"
        # Do not continue on the same host after any error or unrecognised response.
    save("requests.json", requests)
    ready = now()
    manifest = dict(files=pins, available=ready.isoformat(), failure=failure)
    write_text(directory / "integrity.json", json.dumps(manifest, sort_keys=True) + "\n")
    result = release_watch.inspect([directory], cutoff, limit=1)
    return dict(complete=not failure and not result["issues"] and len(result["pages"]) == len(owners),
                owners=len(owners), validated=len(result["pages"]), observed=result["observed"],
                available=ready.isoformat(), failure=failure,
                failed_http=next((r["http"] for r in requests if r.get("http", 200) != 200), None),
                manifest_sha256=hashlib.sha256((directory / "integrity.json").read_bytes()).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("authors", nargs="+")
    parser.add_argument("--live", type=Path, help="new local receipt directory, alone enables network access")
    parser.add_argument("--cutoff", help="exclusive, ISO 8601 with UTC offset")
    args = parser.parse_args(argv)
    try:
        if args.live is None:
            print(json.dumps(dict(mode="plan", policy=RULES, targets=plan(args.authors)), indent=2))
            return
        if args.cutoff is None:
            parser.error("--live requires --cutoff")
        result = capture(args.live, args.authors, args.cutoff)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))
    if not result["complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
