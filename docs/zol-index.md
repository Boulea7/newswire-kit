# Offline ZOL promotion discovery

Run from the package root with one or more local ZOL archives sealed by
`bulletin_capture`. The default output is a single compact JSON object.

```sh
python3 -m newswire.zol_index sealed-lists --limit 6
python3 -m newswire.zol_index sealed-lists --urls
python3 -m unittest discover -s tests -p test_zol_index.py
```

The limit is 1 through 12 and defaults to 12. The URL mode prints one
selected article per line and prints nothing for an empty selection.
Pass reviewed URLs as separate arguments to `python3 -m newswire.bulletin_capture`
to preview a separate collection plan. The index never makes requests or
follows pagination, ads, product links or redirects.

## How to read a result

- `listings` records each observed list's source URL, SHA-256, archive
  availability and count of structurally accepted headline links before
  topic selection. Each candidate's zero-based `listing` points into this array.
  Availability refers to the seal. List dates, including relative dates,
  play no role in publication dating or ordering.
- `candidates` includes the displayed title, a literal HTTPS article URL,
  a component guess, a model or specification hint and a promotion signal.
  `headline_amount` means the headline contains a currency expression
  after common discount phrases are removed. `promotion` includes markdowns
  such as 直降. `summary_hint` means the description supplied the clue.
  Amounts may refer to savings, conditions or other products. No price is
  extracted. The evidence remains `listing_only` and `verified_retail` is false.
- Check the separately sealed article with `newswire.zol_promos` for its
  publication metadata, product, platform and terms. A headline cannot
  establish the destination's contents, retail availability or checkout price.

## Selection and coverage

The reader reuses `zol_promos._pages` for receipt, chronology, digest, file
coverage and GBK checks. It consumes all archives before output. A missing
declared page or bad receipt invalidates the run. At least one list must be
present. Only supplied pages contribute. Uncaptured pagination and changed
markup can leave gaps, and an empty result does not establish an absence of
offers.

Only main `ul.content-list > li > div.info-mod > div.info-head > a`
headlines qualify. The parser accepts full HTTPS, scheme-relative and
root-relative article links on the existing ZOL allowlist. It rejects
query strings, fragments, userinfo, ports, numbered continuations and
ambiguous headline links. It screens for media and editorial roundups.
A bare article and its `_all` variant share one key on the same host.
The better-ranked observed link wins, preferring the bare form on ties.
Articles already present in the supplied archives are excluded. No missing
variant or continuation is synthesized.

Within a component, model or capacity hints rank first, followed by headline
amounts, promotion wording and summary hints in that order. Ties preserve
input order for equally ranked URL forms. Each core category gets one slot
per round. Displays, input devices and external storage join after two rounds.
This is a heuristic shortlist and may miss unfamiliar models or include
non-promotional articles.
