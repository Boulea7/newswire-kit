"""Small fixed set of anonymous quote pages. Reject redirects and non-public responses."""
import re
import ssl
from urllib.robotparser import RobotFileParser

from . import article, fetch

BOT = "newswire-kit/1.0"
MAX_BYTES = 1_000_000
SLUG = re.compile(r"rtx-[345][0-9]{3}(?:-ti|-super|-d|-v2){0,2}(?:-[1-9][0-9]?gb)?")
GPU = "https://cdgpu.cn"
MEMORY = "https://www.chinaflashmarket.com"
CHANNEL = {"ram": MEMORY + "/price/ddrchannel", "ssd": MEMORY + "/price/ssdchannel"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def rules(raw):
    text = raw.decode("utf-8-sig")
    require(re.search(r"(?im)^user-agent\s*:", text) and "<" not in text
            and len(raw) <= 500_000 and not article._GATE.search(text), "bad robots policy")
    for raw_line in text.splitlines():
        name, _, value = raw_line.partition("#")[0].partition(":")
        name, value = name.strip().lower(), value.strip()
        if name == "crawl-delay":
            require(value.isascii() and value.isdecimal(), "unsupported delay")
        if name == "request-rate":
            require(re.fullmatch(r"[1-9][0-9]*/[1-9][0-9]*", value), "unsupported request rate")
    bot = RobotFileParser()
    bot.parse(text.splitlines())
    rate = bot.request_rate(BOT)
    delay = max(3, bot.crawl_delay(BOT) or 0)
    if rate:
        require(rate.requests > 0, "bad rate")
        delay = max(delay, rate.seconds)
    require(delay <= 60, "policy delay exceeds session limit")
    return bot, delay


def get(url):
    prefix = GPU + "/market/"
    if url in (MEMORY + "/robots.txt", *CHANNEL.values()):
        origin = MEMORY
    else:
        require(url in (prefix, GPU + "/robots.txt") or (
            url.startswith(prefix) and url.endswith("/") and SLUG.fullmatch(url[len(prefix):-1])
        ), "invalid public table")
        origin = GPU
    host = origin[8:]
    budget = fetch._Budget(20)
    conn = fetch._Connection(host, 443, timeout=budget.remaining(), context=ssl.create_default_context())
    conn.budget = budget
    conn.proxy = fetch._proxy(host, frozenset({host}))
    if conn.proxy:
        conn.set_tunnel(host, 443, headers={"Host": host + ":443"})
    try:
        conn.request("GET", url[len(origin):], headers={
            "User-Agent": BOT, "Accept-Encoding": "gzip", "Connection": "close",
        })
        with conn.getresponse() as res:
            if res.status != 200:
                raise fetch.FetchError("stopped", res.status, fetch._retry(res.getheader("Retry-After")))
            mime = res.getheader("Content-Type", "").split(";")[0].lower().strip()
            require(mime == ("text/plain" if url == origin + "/robots.txt" else "text/html"), "invalid content type")
            return fetch._body(res, MAX_BYTES, False, None, budget)[0]
    finally:
        conn.close()


def _get_checked(url, *, result_query=None, model_author=None):
    """One bounded retrieval after the caller validates its fixed catalog and access rules."""
    host, port, path = fetch._target(url)
    if model_author is not None:
        require(result_query is None and url == "https://huggingface.co/api/models",
                "wrong author endpoint")
        path += "?" + author_query(model_author)
    if result_query is not None:
        require(url == "https://rmperday.com/deals"
                and re.fullmatch(r"category=(?:gpu|cpu|ssd|memory)(?:&[a-z_]{1,15}=[A-Za-z0-9+]{1,24}){1,8}",
                                 result_query), "bad result query")
        path += "?" + result_query
    budget = fetch._Budget(18)
    connection = fetch._Connection(host, port, timeout=budget.remaining(), context=ssl.create_default_context())
    connection.budget = budget
    connection.proxy = fetch._proxy(host, frozenset({host}))
    if connection.proxy:
        connection.set_tunnel(host, port, headers={"Host": host + ":443"})
    try:
        connection.request("GET", path, headers={
            "User-Agent": BOT, "Accept-Encoding": "gzip", "Connection": "close",
        })
        with connection.getresponse() as response:
            if response.status != 200:
                raise fetch.FetchError("stopped", response.status, fetch._retry(response.getheader("Retry-After")))
            mime = response.getheader("Content-Type", "").partition(";")[0].lower().strip()
            server = response.getheader("Date", "")
            # The public change viewer includes highlighted markup. This exception
            # applies to revision HTML only, never to a model or file endpoint.
            diff = (host == "huggingface.co" and mime == "text/html"
                    and re.fullmatch(r"/[\w.-]{1,96}/[\w.-]{1,96}/commit/[a-f0-9]{40}", path, re.ASCII))
            raw, _ = fetch._body(response, 4_000_000 if diff else MAX_BYTES, False, None, budget)
            return raw, mime, server
    finally:
        connection.close()


def author_query(author):
    """A fixed Hub query. Do not relax the general-purpose feed URL allowlist."""
    require(isinstance(author, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", author)
            and ".." not in author and not author.endswith("."), "invalid Hub author")
    fields = ("createdAt", "lastModified", "sha", "gated", "private", "disabled", "pipeline_tag", "safetensors")
    return (f"author={author}&sort=lastModified&direction=-1&limit=15&"
            + "&".join("expand=" + field for field in fields))
