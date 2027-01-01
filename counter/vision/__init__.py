"""Offline witness extraction from pre-redacted local media."""

import base64
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess


NAMES = ("selection", "stock", "top", "button")
MARKETS = ("jd", "tmall", "taobao", "pdd", "douyin")
PNG = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE = 32 * 1024**2


class ObservationError(ValueError):
    """Only fixed labels and numeric diagnostics may reach stderr."""

    def __init__(self, stage, **details):
        super().__init__(stage)
        self.details = dict(stage=stage, **details)


def require(condition):
    if not condition:
        raise ValueError("invalid observation")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def regions(boxes):
    require(isinstance(boxes, dict) and set(boxes) == set(NAMES))
    seen = []
    for box in boxes.values():
        require(isinstance(box, list) and len(box) == 4 and all(
            type(v) in (int, float) and 0 <= v <= 1 and math.isfinite(v) for v in box))
        x, y, w, h = box
        require(w > 0 and h > 0 and x+w <= 1 and y+h <= 1)
        for a, b, c, d in seen:
            require(x+w <= a or a+c <= x or y+h <= b or b+d <= y)
        seen.append(box)
    return boxes


def fen(text):
    if not isinstance(text, str):
        return None
    match = re.fullmatch(r"(?:[¥￥] *([0-9.]+)|([0-9.]+) *元)", text.strip())
    if not match:
        return None
    amount = match[1] or match[2]
    if re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?", amount):
        whole, _, fraction = amount.partition(".")
        return int(whole) * 100 + int(fraction.ljust(2, "0")) or None
    return None


def sample(texts, at):
    selection = texts.get("selection", "").strip()
    if (not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9 +()（）×_-]{1,80}", selection)
            or re.search(r"登录|验证|售罄|缺货|无货|抢光|预售|订金|地址|电话|账号|订单|收货|"
                         r"请选择|未选|未知|未确认|http|token|cookie|unknown|^null$|"
                         r"(?:[0-9][ -]*){8}|[a-z0-9_-]{24}", selection, re.I)):
        selection = None
    stock = {"有货": "in_stock", "库存充足": "in_stock", "现货": "in_stock",
             "售罄": "sold_out", "无货": "sold_out", "缺货": "sold_out",
             "已售罄": "sold_out"}.get(texts.get("stock", "").strip(), "unknown")
    return dict(at=at.isoformat(), selection=selection, stock=stock,
                top_fen=fen(texts.get("top")), button_fen=fen(texts.get("button")))


def witness(platform, times, readings):
    require(platform in MARKETS and len(times) == len(readings) == 2)
    gap(times)
    samples = [sample(reading, at) for at, reading in zip(times, readings)]
    if samples[0]["selection"] != samples[1]["selection"]:
        for row in samples:
            row["selection"] = None
    amounts = {row[key] for row in samples for key in ("top_fen", "button_fen")}
    if (len(amounts) != 1 or None in amounts or
            any(row["stock"] != "in_stock" or not row["selection"] for row in samples)):
        for row in samples:
            row["top_fen"] = row["button_fen"] = None
    return dict(v=1, via="ocr", platform=platform, evidence="v-" + secrets.token_hex(12),
                observed_at=samples[1]["at"], samples=samples)


def instant(value):
    require(isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9]:[0-5][0-9]"
        r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])", value))
    time = datetime.fromisoformat(value)
    time.astimezone(UTC)
    return time


def gap(times):
    require(timedelta(milliseconds=800) <= times[1] - times[0] <= timedelta(seconds=30))


@contextmanager
def local(path, limit):
    # Pass an already-open file to the decoder, never its name.
    require(not str(path).startswith("//") and ":" not in str(path))
    require(stat.S_ISREG(path.lstat().st_mode))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        status = os.fstat(f.fileno())
        require(stat.S_ISREG(status.st_mode) and 0 < status.st_size <= limit)
        yield f


def media_path(folder, name):
    require(isinstance(name, str) and name and Path(name).name == name and ":" not in name)
    return folder / name


def image(path):
    with local(path, MAX_IMAGE) as src:
        data = src.read(MAX_IMAGE+1)
    require(len(data) <= MAX_IMAGE and data.startswith((PNG, b"\xff\xd8\xff")))
    return data


def video(path, marks):
    require(isinstance(marks, list) and len(marks) == 2 and all(
        type(m) is int and 0 <= m <= 3_600_000 for m in marks))
    require(800 <= marks[1] - marks[0] <= 30000)
    a, b = [mark * 1000 for mark in marks]
    # Show source frame numbers before filtering. Preserve the original timeline.
    select = (f"settb=AVTB,showinfo=checksum=0,select='between(pts,{a},{a+100000})"
              f"*isnan(prev_selected_pts)+between(pts,{b},{b+100000})*lt(prev_selected_pts,{b})'")
    command = ["nice", "-n", "19", "ffmpeg", "-nostdin", "-hide_banner", "-nostats",
               "-xerror", "-copyts", "-filter_threads", "1", "-threads", "1",
               "-protocol_whitelist", "fd", "-f", "mov", "-enable_drefs", "0",
               "-fd", "0", "-i", "fd:", "-map", "0:V:0", "-an", "-sn", "-dn",
               "-vf", select, "-frames:v", "2", "-fps_mode", "passthrough",
               "-threads", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"]
    with local(path, 8 * 1024**3) as src:
        env = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
        proc = subprocess.run(command, stdin=src, capture_output=True, env=env,
                              timeout=180, check=True)
    positions = []
    previous = -1
    for n, pts in re.findall(rb"(?m)^\[Parsed_showinfo_\d+ @ [^]]+\] +n: *(\d+) +pts: *(-?\d+) ",
                             proc.stderr):
        index, stamp = int(n), int(pts)
        require(index == previous + 1 and (previous < 0 or stamp > last))
        previous, last = index, stamp
        target = marks[len(positions)] * 1000
        if stamp >= target:
            require(stamp <= target + 100000)
            positions.append((index, stamp))
            if len(positions) == 2:
                break
    require(len(positions) == 2)
    end = b"\x00\x00\x00\x00IEND\xaeB`\x82"
    chunks = proc.stdout.split(end)
    require(len(chunks) == 3 and not chunks[-1] and all(
        data.startswith(PNG) and len(data) <= MAX_IMAGE for data in chunks[:2]))
    return [data+end for data in chunks[:2]], positions


def observe(job, folder, reader):
    require(isinstance(job, dict) and job.get("platform") in MARKETS)
    if "images" in job:
        require(set(job) == {"platform", "images", "times"} and all(
            isinstance(job[k], list) and len(job[k]) == 2 for k in ("images", "times")))
        times = [instant(t) for t in job["times"]]
        gap(times)
        try:
            data = [image(media_path(folder, name)) for name in job["images"]]
        except (ValueError, OSError) as exc:
            raise ObservationError("image_input") from exc
        if data[0] == data[1]:
            raise ObservationError("duplicate_images")
        location = {"images": [1, 2]}
    else:
        require(set(job) == {"platform", "video", "start", "pts_ms"})
        start = instant(job["start"])
        try:
            data, positions = video(media_path(folder, job["video"]), job["pts_ms"])
        except subprocess.TimeoutExpired as exc:
            raise ObservationError("ffmpeg_timeout") from exc
        except subprocess.CalledProcessError as exc:
            raise ObservationError("ffmpeg", code=exc.returncode) from exc
        except (ValueError, OSError) as exc:
            raise ObservationError("video_input_or_output") from exc
        times = [start + timedelta(microseconds=stamp) for _, stamp in positions]
        gap(times)
        location = {"frames": [n for n, _ in positions], "pts_us": [t for _, t in positions]}
    readings = []
    for index, frame in enumerate(data, 1):
        try:
            readings.append(reader(frame))
        except ObservationError as exc:
            exc.details["sample"] = index
            raise
    first, second = readings
    require(first and second)
    if first["width"] != second["width"] or first["height"] != second["height"]:
        raise ObservationError("dimension_mismatch")
    return witness(job["platform"], times, [first["texts"], second["texts"]]), location


def recognize(proc, boxes, data):
    message = {"image": base64.b64encode(data).decode("ascii"), "regions": boxes}
    try:
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
    except OSError as exc:
        raise ObservationError("swift_pipe") from exc
    if not line:
        raise ObservationError("swift_eof")
    try:
        result = json.loads(line, object_pairs_hook=unique)
        require(isinstance(result, dict))
        if "stage" in result:
            require(result["stage"] in ("image_decode", "region", "vision_request",
                                        "swift_decode", "swift_encode"))
            require(result.get("region") in (*NAMES, None))
            require(type(result.get("code", 0)) is int)
            require(result.keys() <= {"stage", "region", "code"})
        else:
            require(type(result.get("width")) is int and type(result.get("height")) is int)
            require(isinstance(result.get("texts"), dict) and all(
                key in NAMES and isinstance(value, str) for key, value in result["texts"].items()))
    except (ValueError, RecursionError) as exc:
        raise ObservationError("swift_protocol") from exc
    if "stage" in result:
        raise ObservationError(**result)
    return result
