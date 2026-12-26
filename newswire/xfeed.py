"""Offline import of authorized, app-only X user timeline exports."""
from __future__ import annotations

import argparse
from datetime import timedelta
from pathlib import Path
import re
import sys
from urllib.parse import urlencode

from . import files, ledger, model

MAX_PAGES = 10
PAGE_SIZE = 50
NUMBER = re.compile("[1-9][0-9]{0,18}")


class Gap(ValueError):
    """Safe diagnostic with no API data."""


def require(condition, reason):
    if not condition:
        raise Gap(reason)


def bounded(path, limit):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit,
            "invalid or oversized input")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "oversized input")
    return raw.decode("utf-8-sig")


def account(path, source):
    accounts = {}
    ids = set()
    for line in bounded(path, 65536).split("\n"):
        if not line.strip():
            continue
        item = files.decode(line)
        require(isinstance(item, dict) and set(item) == {
            "id", "desk", "topic", "family", "entity", "handle", "user_id"
        } and all(isinstance(v, str) for v in item.values()), "invalid account")
        require(item["entity"] in ("organization", "product")
                and NUMBER.fullmatch(item["user_id"])
                and re.fullmatch("[A-Za-z0-9_]{1,15}", item["handle"]), "invalid account")
        model.validate_source(dict(item, url="https://x.com/" + item["handle"],
                                   origin="primary", kind="manual"))
        require(item["id"] not in accounts and item["user_id"] not in ids
                and len(accounts) < 20, "duplicate or excessive accounts")
        accounts[item["id"]] = item
        ids.add(item["user_id"])
    require(source in accounts, "unknown account")
    return accounts[source]


def utc(t):
    return t.isoformat().replace("+00:00", "Z")


def request_url(acct, start, end, token=None):
    params = dict(start_time=utc(start), end_time=utc(end), max_results=PAGE_SIZE,
                  exclude="replies,retweets", expansions="author_id")
    params["post.fields"] = "created_at,withheld,possibly_sensitive,community_id,scopes"
    params["user.fields"] = "protected,withheld,username"
    if token:
        params["pagination_token"] = token
    return f"https://api.x.com/2/users/{acct['user_id']}/tweets?" + urlencode(params)


def public_author(page, acct):
    includes = page.get("includes")
    require(isinstance(includes, dict), "missing author")
    users = includes.get("users")
    require(isinstance(users, list) and len(users) == 1 and isinstance(users[0], dict),
            "ambiguous author")
    user = users[0]
    require(user.get("id") == acct["user_id"] and user.get("protected") is False
            and "withheld" not in user and isinstance(user.get("username"), str)
            and user["username"].lower() == acct["handle"].lower(), "unverified public author")


def observation(post, acct, start, end, observed):
    require(isinstance(post, dict) and isinstance(post.get("id"), str)
            and NUMBER.fullmatch(post["id"]) and post.get("author_id") == acct["user_id"],
            "unexpected post")
    require(not any(k in post for k in ("withheld", "community_id", "scopes",
                                        "in_reply_to_user_id", "in_reply_to_user_id_str"))
            and post.get("possibly_sensitive", False) is False, "restricted post")
    for key in ("referenced_posts", "referenced_tweets"):
        refs = post.get(key, [])
        require(isinstance(refs, list) and all(isinstance(r, dict) and r.get("type") == "quoted"
                                               for r in refs), "unexpected reference")
    published = model.parse_time(post.get("created_at"))
    require(start <= published < end, "post outside window")
    body = post.get("text")
    require(isinstance(body, str) and body.strip(), "invalid post text")
    text = " ".join(body.split()).replace("<", "＜").replace(">", "＞")
    return model.normalize(dict(
        desk=acct["desk"], source=acct["id"], family=acct["family"], topic=acct["topic"],
        origin="primary", mode="backfill", basis="explicit", observed=observed,
        published=utc(published), url=f"https://x.com/{acct['handle']}/status/{post['id']}",
        title=text[:160], text=text[:3000]))


def collect(path, acct, start, end, report):
    token = None
    seen = set()
    rows = {}
    for line in bounded(path, 8 * 1024 * 1024).split("\n"):
        if not line.strip():
            continue
        require(report["pages"] < MAX_PAGES, "page limit")
        require(token or not report["pages"], "extra page")
        envelope = files.decode(line)
        require(isinstance(envelope, dict) and set(envelope) == {"url", "response"}
                and envelope["url"] == request_url(acct, start, end, token), "request mismatch")
        page = envelope["response"]
        require(isinstance(page, dict) and "errors" not in page and "error" not in page
                and "status" not in page and isinstance(page.get("meta"), dict), "API error")
        meta = page["meta"]
        posts = page.get("data", [])
        require(isinstance(posts, list) and len(posts) <= PAGE_SIZE
                and type(meta.get("result_count")) is int
                and meta["result_count"] == len(posts), "inconsistent page count")
        if posts:
            public_author(page, acct)
        for post in posts:
            row = observation(post, acct, start, end, report["observed"])
            require(post["id"] not in rows, "duplicate post")
            rows[post["id"]] = row
        report["pages"] += 1
        token = meta.get("next_token")
        if "next_token" in meta:
            require(isinstance(token, str) and re.fullmatch("[A-Za-z0-9_-]{1,1024}", token)
                    and token not in seen, "invalid pagination")
            seen.add(token)
    require(report["pages"] and token is None, "missing page")
    return list(rows.values())


def run(args):
    acct = account(args.accounts, args.account)
    if args.previous:
        previous = files.decode(bounded(args.previous, 65536))
        require(isinstance(previous, dict) and previous.get("status") == "ok"
                and previous.get("account") == acct and previous.get("version") == 1
                and previous.get("checkpoint") == previous.get("cutoff"), "invalid checkpoint")
        start = model.parse_time(previous.get("checkpoint"))
    else:
        start = model.parse_time(args.start)
    end = model.parse_time(args.cutoff)
    observed = ledger.now()
    require(not start.microsecond and not end.microsecond and start < end <= model.parse_time(observed)
            and start >= model.parse_time("2010-11-06T00:00:00Z")
            and end - start <= timedelta(days=7), "invalid interval")
    if args.plan:
        print(request_url(acct, start, end))
        return 0
    args.out.mkdir(parents=True, exist_ok=False, mode=0o700)
    report = dict(version=1, account=acct, start=utc(start), cutoff=utc(end), observed=observed,
                  phase="increment" if args.previous else "snapshot", pages=0, rows=0,
                  coverage="gap", status="failed", checkpoint=None)
    try:
        rows = collect(args.pages, acct, start, end, report)
        files.save_lines(args.out / "observations.jsonl", rows)
    except (ValueError, OSError, RecursionError) as exc:
        report["reason"] = str(exc) if isinstance(exc, Gap) else "invalid input or output"
    else:
        report.update(status="ok", coverage="export_pages_only", rows=len(rows), checkpoint=utc(end))
    files.save(args.out / "receipt.json", report)
    print(ledger.compact(report))
    return 0 if report["status"] == "ok" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--accounts", required=True, type=Path)
    parser.add_argument("--account", required=True)
    start = parser.add_mutually_exclusive_group(required=True)
    start.add_argument("--start")
    start.add_argument("--previous", type=Path)
    parser.add_argument("--cutoff", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--plan", action="store_true", help="print first GET URL only")
    action.add_argument("--pages", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if bool(args.pages) != bool(args.out):
        parser.error("use --out only together with --pages")
    try:
        return run(args)
    except (ValueError, OSError, RecursionError):
        print("xfeed: check account, interval, previous receipt and new output directory", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
