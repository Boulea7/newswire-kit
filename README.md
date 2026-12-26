# newswire-kit

Evidence-first collection, replay, and local retail observation tools for a daily news desk.

## Quick start

Requires Python 3.11 or newer.

```sh
python -m unittest discover -s tests
python -m newswire --help
python -m newswire alerts examples/alerts.ndjson --watchlist examples/watchlist.ndjson --cutoff 2026-01-02T00:00:00+08:00 --out run/alerts
python -m newswire panel examples/alerts.ndjson --watchlist examples/watchlist.ndjson --cutoff 2026-01-02T00:00:00+08:00 --reserve 4 --limit 6 --out run/panel
# 可选的本机 RSS / JSON Feed / SSE
python -m newswire serve run/public --port 8876
```

`collect` only uses approved public registries. HTTP 401, 403, and 429 pause a host and leave a receipt. `work` is offline by default.

The local counter supports a user signed in to their own browser or app. It records store, region, SKU, stock, and two independent delivered-total readings in memory. It does not read cookies, place orders, claim coupons, or infer a price. Alerts create a queue for manual checking.

Wholesale pages carry separate basis, currency, tax, stock, date, and duplicate-candidate fields. A retail minimum requires the same product, region, full option, and two valid observations.

The repository contains no accounts, cookies, tokens, private pages, or real orders.

The loopback feed server is documented in [`docs/serve.md`](docs/serve.md). It is intentionally not a public relay.

- 每日来源时钟与失败回执：[docs/source-manifest.md](docs/source-manifest.md)
