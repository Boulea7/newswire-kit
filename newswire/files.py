"""On-disk interchange. JSON objects are untrusted and cannot silently repeat keys."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .ledger import compact


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return obj


def _constant(_):
    raise ValueError("invalid JSON number")


def decode(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_constant)


def read(path: Path):
    return decode(path.read_text(encoding="utf-8-sig"))


def lines(path: Path):
    output = []
    with path.open(encoding="utf-8-sig") as fp:
        for n, line in enumerate(fp, 1):
            if line.strip():
                try:
                    row = decode(line)
                    if not isinstance(row, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    raise ValueError(f"expected one object at line {n}") from None
                output.append(row)
    return output


def write_text(path: Path, body: str):
    """Replace a single generated artifact without exposing a partial file."""
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(prefix=".", dir=path.parent, delete=False) as fp:
        temp = Path(fp.name)
        try:
            fp.write(body.encode("utf-8"))
            fp.flush()
            os.replace(temp, path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise


def save(path: Path, obj):
    write_text(path, compact(obj) + "\n")


def save_lines(path: Path, rows):
    write_text(path, "".join(compact(row) + "\n" for row in rows))

