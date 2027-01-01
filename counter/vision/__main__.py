import argparse
import json
from pathlib import Path
import subprocess
import sys

from . import ObservationError, local, observe, recognize, regions, unique


def report(**fields):
    print(json.dumps(fields), file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="离线识别已授权、已脱敏的截图或视频")
    parser.add_argument("--jobs", required=True, type=Path)
    parser.add_argument("--regions", required=True, type=Path)
    args = parser.parse_args()
    failed = False
    command = ["nice", "-n", "19", "/usr/bin/swift", str(Path(__file__).with_name("Read.swift"))]
    with local(args.regions, 4096) as config:
        boxes = regions(json.load(config, object_pairs_hook=unique))
    with local(args.jobs, 1024**2) as jobs, subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        for number, line in enumerate(jobs, 1):
            try:
                job = json.loads(line, object_pairs_hook=unique)
                row, location = observe(job, args.jobs.parent,
                                        lambda data: recognize(proc, boxes, data))
            except (ValueError, OSError, OverflowError, RecursionError, subprocess.SubprocessError) as exc:
                failed = True
                details = exc.details if isinstance(exc, ObservationError) else {"stage": "job"}
                report(line=number, status="invalid_input_or_decode_failed", **details)
                if proc.poll() is not None:
                    break
                continue
            print(json.dumps(row, ensure_ascii=False), flush=True)
            status = "uncertain" if row["samples"][0]["top_fen"] is None else "candidate"
            report(line=number, evidence=row["evidence"], status=status, **location)
    if proc.returncode:
        report(status="vision_unavailable", code=proc.returncode)
        return 2
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, OverflowError, RecursionError):
        report(status="invalid_config_or_runtime")
        sys.exit(2)
