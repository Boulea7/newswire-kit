"""Plan or record a single, bounded set of anonymous publisher pages."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

from . import quote_http as http, zol_promos as zol, fetch as wire

MARKET = "https://www.trendforce.com"
TABLES = {
    "dram": MARKET + "/price/dram/dram_spot",
    "flash": MARKET + "/price/flash/flash_spot",
    "reports": MARKET + "/research/memory-storage",
}
MAX = 1_000_000


def now():
    return datetime.now(timezone.utc)


def plan(items):
    http.require(isinstance(items, list) and 1 <= len(items) <= 12, "provide 1..12 targets")
    targets = [TABLES.get(v, v) for v in items]
    http.require(len(targets) == len(set(targets)), "duplicate page")
    markets = all(u in TABLES.values() for u in targets)
    if not markets:
        http.require(all(zol._SOURCE.fullmatch(u) for u in targets), "invalid or mixed catalog")
    return targets, "market" if markets else "zol"


def system_get(url):
    """Optional, explicit native certificate store. No redirects, config file or credentials."""
    binary = shutil.which("curl")
    http.require(binary, "curl unavailable")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "body"
        result = subprocess.run([
            binary, "-q", "--silent", "--fail", "--proto", "=https",
            "--max-time", "18", "--max-filesize", str(MAX), "--user-agent", http.BOT,
            "--output", str(path), "--write-out", "%{http_code}\n%{ssl_verify_result}\n%{content_type}\n",
            "--url", url
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            timeout=20, check=False)
        meta = result.stdout.decode("ascii").splitlines()
        status = int(meta[0]) if meta and re.fullmatch("[1-5][0-9]{2}", meta[0]) else None
        if status and status != 200:
            raise wire.FetchError("HTTP " + str(status), status)
        http.require(meta[:2] == ["200", "0"] and len(meta) == 3 and result.returncode == 0,
                     "system transport failed (HTTP " + (meta[0][:3] if meta else "unknown") + ")")
        http.require(0 < path.stat().st_size <= MAX, "bad response size")
        return path.read_bytes(), meta[2].split(";")[0].strip().lower(), ""


def validate_page(raw, catalog):
    text = raw.decode("gbk" if catalog == "zol" else "utf-8-sig")
    http.require(re.search(r"<(?:html|!doctype\s+html)\b", text, re.I)
                 and not re.search(r"(?is)<title[^>]*>[^<]*(?:captcha|登录验证|安全验证|"
                                   r"just a moment|access denied|访问受限|人机验证)", text),
                 "unexpected page")
    http.require(("中关村在线" in text if catalog == "zol" else "TrendForce" in text),
                 "unknown publisher")


def capture(folder, items, cutoff, transport="python"):
    targets, catalog = plan(items)
    stop = datetime.fromisoformat(cutoff)
    start = now()
    http.require(stop.utcoffset() is not None and 0 < (stop-start).total_seconds() <= 86400,
                 "provide a future cutoff with UTC offset, within 24 hours")
    http.require(transport in ("python", "curl"), "bad transport")
    fetch = http._get_checked if transport == "python" else system_get
    folder.mkdir(parents=True, mode=0o700)
    receipts, hashes = [], {}

    def put(name, data):
        if not isinstance(data, bytes):
            data = (json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n").encode()
        with (folder/name).open("xb") as f:
            f.write(data)
        hashes[name] = sha256(data).hexdigest()

    put("intent.json", dict(targets=targets, kind=catalog, transport=transport,
                            started_at=start.isoformat(), cutoff=cutoff))

    def read(url, filename, policy):
        began = now()
        http.require((stop-began).total_seconds() > 20, "insufficient time before cutoff")
        record = dict(url=url, start=began.isoformat(), status="failed")
        receipts.append(record)
        try:
            raw, mime, date = fetch(url)
            record["http"] = 200
            record["end"] = now().isoformat()
            http.require(now() < stop, "late response")
            http.require(mime == ("text/plain" if policy else "text/html")
                         and 0 < len(raw) <= MAX, "bad response type or size")
            if policy:
                result = http.rules(raw)
            else:
                validate_page(raw, catalog)
                result = None
            put(filename, raw)
            record.update(http=200, status="ok", mime=mime, server_date=date, sha256=hashes[filename])
            return result
        except wire.FetchError as error:
            record.update(http=error.status, retry_after=error.retry_after, reason="fetch")
            raise
        except (OSError, ValueError, HTTPException, subprocess.SubprocessError) as error:
            record["reason"] = type(error).__name__
            raise
        finally:
            record.setdefault("end", now().isoformat())

    policies, last = {}, {}
    try:
        for i, url in enumerate(targets):
            host = urlsplit(url).hostname
            if host not in policies:
                policies[host] = read(f"https://{host}/robots.txt", f"{host}.robots.txt", True)
                last[host] = time.monotonic()
            policy, delay = policies[host]
            http.require(policy.can_fetch(http.BOT, url), "robots disallow")
            pause = max(0, last[host] + max(5, delay) - time.monotonic())
            http.require((stop-now()).total_seconds() > pause+20, "insufficient time before cutoff")
            time.sleep(pause)
            read(url, f"{i}.html", False)
            last[host] = time.monotonic()
    finally:
        put("requests.json", receipts)
    ready = now()
    http.require(ready < stop, "cutoff reached")
    put("integrity.json", dict(files=hashes.copy(), available=ready.isoformat()))
    return dict(catalog=catalog, pages=len(targets), sha256=hashes["integrity.json"],
                available=ready.isoformat(), verified_retail=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", nargs="+", help="dram, flash, reports, or ZOL URLs in a separate batch")
    parser.add_argument("--cutoff", help="exclusive ISO time with UTC offset")
    parser.add_argument("--live", type=Path, help="new private directory for one live collection")
    parser.add_argument("--transport", choices=["python", "curl"], default="python")
    args = parser.parse_args(argv)
    try:
        if args.live:
            http.require(args.cutoff, "--live requires --cutoff")
            payload = capture(args.live, args.targets, args.cutoff, args.transport)
        else:
            http.require(args.cutoff is None, "use --cutoff only with --live")
            targets, kind = plan(args.targets)
            payload = dict(catalog=kind, online=False, targets=targets,
                           max_requests=len(targets) + len({urlsplit(u).hostname for u in targets}))
    except (OSError, ValueError, wire.FetchError, HTTPException, subprocess.SubprocessError) as exc:
        parser.error(str(exc)[:160])
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
