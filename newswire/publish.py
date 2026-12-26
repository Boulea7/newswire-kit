"""Single-writer public archive, RSS/JSON Feed snapshots and a local SSE server."""

import html
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

_HOME = "https://github.com/Boulea7/newswire-kit"
_TITLE = "Newswire Kit"
_MAX_BYTES = 8 * 1024 * 1024
_MAX_ITEMS = 10_000
_HEARTBEAT = 15
_POLL = 1
_TIMEOUT = 5
_LIFETIME = 900
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_BAD_CHAR = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffe\uffff]")
_SECRET = re.compile(
    r"(?i)(?:bearer\s+|(?:token|password|secret|api[-_]?key|cookie|authorization)\s*[:=]"
    r"|https?://[^/\s]*@|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)[\w-]{10,}"
    r"|AKIA[A-Z0-9]{16}|eyJ[\w-]+\.[\w-]+\.[\w-]+|-----BEGIN [^\n]*PRIVATE KEY)"
)
_STAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])"
)


def _check_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        decoded = unquote(parts.path, errors="strict")
    except ValueError:
        raise ValueError("invalid public URL") from None
    if (
        parts.scheme != "https"
        or len(parts.netloc) > 253
        or not re.fullmatch(
            r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}",
            parts.netloc,
        )
        or parts.netloc.lower().endswith((".local", ".localhost", ".internal", ".lan", ".arpa"))
        or not re.fullmatch(r"(?:[a-zA-Z0-9/_.~+-]|%[a-fA-F0-9]{2})*", parts.path)
        or _BAD_CHAR.search(decoded)
        or _SECRET.search(decoded)
        or re.search(r"(?i)/(?:token|api[-_]?key|password|secret|session)/", decoded)
        or any(c in decoded for c in "\\%?#@;:=")
        or "#" in url
        or (parts.query and not re.fullmatch(r"(?:id|p|page|item|story)=[0-9]{1,20}", parts.query))
        or url.strip() != url
    ):
        raise ValueError("expected a clean public HTTPS URL")


def _public(entry: dict) -> dict:
    result = {}
    for key, limit in (("id", 128), ("title", 512), ("summary", 4096),
                       ("url", 2048), ("published", 40), ("desk", 8)):
        value = entry.get(key)
        if (not isinstance(value, str) or not value.strip() or len(value) > limit
                or _BAD_CHAR.search(value) or _SECRET.search(value)):
            raise ValueError(f"invalid or sensitive public field: {key}")
        result[key] = value
    if not _ID.fullmatch(result["id"]) or result["desk"] not in ("ai", "hardware"):
        raise ValueError("invalid public id or desk")
    _check_url(result["url"])
    stamp = result["published"]
    try:
        if not _STAMP.fullmatch(stamp) or stamp.endswith(("-00:00", "-0000")):
            raise ValueError
        result["published"] = datetime.fromisoformat(stamp).astimezone(UTC).isoformat()
    except (ValueError, OverflowError):
        raise ValueError("expected ISO 8601 timestamp with UTC offset") from None
    return result


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _record(item: dict) -> bytes:
    return _json(dict(item, approved=True)) + b"\n"


def _history(path: Path) -> dict[str, dict]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing or unsafe event archive")
    items = {}
    with path.open("rb") as file:
        data = file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES or data.count(b"\n") > _MAX_ITEMS:
        raise ValueError("event archive exceeds capacity")
    try:
        for line in data.splitlines(keepends=True):
            raw = json.loads(line)
            if not isinstance(raw, dict) or raw.get("approved") is not True:
                raise ValueError
            item = _public(raw)
            if _record(item) != line or item["id"] in items:
                raise ValueError
            items[item["id"]] = item
    except (ValueError, RecursionError):
        raise ValueError("invalid event archive, restore from backup") from None
    return items


def _feeds(items: dict[str, dict]) -> dict[str, bytes]:
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = _TITLE
    ET.SubElement(channel, "link").text = _HOME
    ET.SubElement(channel, "description").text = "AI and hardware news"
    feed = {"version": "https://jsonfeed.org/version/1.1", "title": _TITLE, "items": []}
    by_date = sorted(items.values(), key=lambda i: datetime.fromisoformat(i["published"]), reverse=True)
    for item in by_date:
        node = ET.SubElement(channel, "item")
        ET.SubElement(node, "guid", isPermaLink="false").text = item["id"]
        ET.SubElement(node, "link").text = item["url"]
        ET.SubElement(node, "title").text = item["title"]
        # Many RSS clients treat description as HTML after XML entity decoding.
        ET.SubElement(node, "description").text = html.escape(item["summary"], quote=False)
        ET.SubElement(node, "category").text = item["desk"]
        stamp = datetime.fromisoformat(item["published"])
        ET.SubElement(node, "pubDate").text = format_datetime(stamp, usegmt=True)
        if stamp.microsecond:
            ET.SubElement(node, "{http://purl.org/dc/elements/1.1/}date").text = item["published"]
        feed["items"].append({
            "id": item["id"], "title": item["title"], "url": item["url"],
            "content_text": item["summary"], "date_published": item["published"],
            "tags": [item["desk"]],
        })
    return {"rss.xml": ET.tostring(rss, encoding="utf-8", xml_declaration=True),
            "feed.json": _json(feed) + b"\n"}


def _replace(path: Path, data: bytes) -> None:
    if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            file.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def export(entries: list[dict], directory: Path) -> dict:
    """Validate the whole batch before committing. Only one writer per directory."""
    archive = directory / "events.ndjson"
    if archive.exists() or archive.is_symlink():
        items = _history(archive)
    elif any((directory / name).exists() for name in ("feed.json", "rss.xml")):
        raise ValueError("cannot recover history from feed snapshots")
    else:
        items = {}
    before = len(items)
    size = sum(len(_record(i)) for i in items.values())
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("expected an entry object")
        if entry.get("approved") is not True:
            continue
        item = _public(entry)
        key = item["id"]
        if key in items:
            if items[key] != item:
                raise ValueError("published id reused with different content")
            continue
        size += len(_record(item))
        if size > _MAX_BYTES or len(items) >= _MAX_ITEMS:
            raise ValueError("event archive at capacity, archive before continuing")
        items[key] = item
    feeds = _feeds(items)
    directory.mkdir(parents=True, exist_ok=True)
    for name in feeds:
        target = directory / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError("expected regular feed files")
    # The log is authoritative. Re-exporting an empty batch repairs stale snapshots.
    _replace(archive, b"".join(_record(i) for i in items.values()))
    for name, data in feeds.items():
        _replace(directory / name, data)
    added = len(items) - before
    return {"added": added, "total": len(items), "skipped": len(entries) - added}


class _Snapshot(NamedTuple):
    feeds: dict[str, bytes]
    positions: dict[str, int]
    frames: tuple[bytes, ...]


class _Server(ThreadingHTTPServer):
    def __init__(self, directory: Path, host: str, port: int):
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("only IPv4 loopback is supported")
        self.archive = directory / "events.ndjson"
        self.workers = threading.BoundedSemaphore(16)
        self.streams = threading.BoundedSemaphore(12)
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.version = None
        super().__init__(("127.0.0.1", port), _Handler)

    def snapshot(self) -> _Snapshot:
        # Render only validated records. Never serve arbitrary files from the directory.
        with self.lock:
            stat = self.archive.lstat()
            version = stat.st_ino, stat.st_size, stat.st_mtime_ns
            if version != self.version:
                items = _history(self.archive)
                frames = {
                    key: b"id: " + key.encode() + b"\ndata: " + _json(item) + b"\n\n"
                    for key, item in items.items()
                }
                self.current = _Snapshot(
                    _feeds(items),
                    {key: idx for idx, key in enumerate(frames, start=1)},
                    tuple(frames.values()),
                )
                self.version = version
            return self.current

    def process_request(self, request, client_address):
        request.settimeout(_TIMEOUT)
        if not self.workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.workers.release()

    def server_close(self):
        self.stopping.set()
        super().server_close()


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, format, *args):
        pass  # Never log arbitrary URL parameters or request headers.

    def _reply(self, status, content_type, data=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("X-Content-Type-Options", "nosniff")
        if data is not None:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        try:
            self._get()
        except OSError:
            pass  # Peer disconnected or a write exceeded the socket timeout.

    def _get(self):
        if self.path not in ("/healthz", "/feed.json", "/rss.xml", "/events"):
            return self._reply(404, "text/plain", b"Not found\n")
        try:
            snapshot = self.server.snapshot()
        except (OSError, ValueError):
            return self._reply(503, "text/plain", b"Archive unavailable\n")
        if self.path == "/healthz":
            return self._reply(200, "application/json", b'{"ok":true}\n')
        if self.path != "/events":
            mime = "application/feed+json" if self.path == "/feed.json" else "application/rss+xml"
            return self._reply(200, mime, snapshot.feeds[self.path[1:]])
        cursor = self.headers.get("Last-Event-ID", "")
        if (cursor and not _ID.fullmatch(cursor)) or len(self.headers.get_all("Last-Event-ID", [])) > 1:
            return self._reply(400, "text/plain", b"Bad cursor\n")
        if not self.server.streams.acquire(blocking=False):
            return self._reply(503, "text/plain", b"Stream capacity reached\n")
        try:
            del snapshot
            self._stream(cursor)
        finally:
            self.server.streams.release()

    def _stream(self, cursor):
        self._reply(200, "text/event-stream")
        self.wfile.write(b"retry: 3000\n\n")
        deadline = time.monotonic() + _LIFETIME
        heartbeat = time.monotonic() + _HEARTBEAT
        while not self.server.stopping.is_set():
            try:
                snapshot = self.server.snapshot()
            except (OSError, ValueError):
                return
            start = snapshot.positions.get(cursor, 0)
            for index in range(start, len(snapshot.frames)):
                if time.monotonic() >= deadline or self.server.stopping.is_set():
                    return
                self.wfile.write(snapshot.frames[index])
            if snapshot.frames:
                cursor = next(reversed(snapshot.positions))
            del snapshot
            now = time.monotonic()
            if now >= deadline:
                return
            if now >= heartbeat:
                self.wfile.write(b": heartbeat\n\n")
                heartbeat = now + _HEARTBEAT
            self.server.stopping.wait(min(_POLL, heartbeat - now, deadline - now))


def serve(directory: Path, host: str = "127.0.0.1", port: int = 8876) -> None:
    """Serve the dedicated export directory on loopback until interrupted."""
    with _Server(directory, host, port) as server:
        server.serve_forever()
