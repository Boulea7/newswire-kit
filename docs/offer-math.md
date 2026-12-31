# Offline offer arithmetic

Run from the package root with a local, immutable archive. Supply the lowercase SHA-256
of the exact bytes of `integrity.json` from a trusted external record. A digest
computed from the current directory alone cannot establish provenance.

```sh
python3 -B -m newswire.offer_math "$OFFER_ARCHIVE" --pin "$OFFER_PIN"
```

The command uses the same private archive verifier and article parser as
`zol_promos.replay`. Keep the modules together and rerun tests after parser changes.
No commerce link is opened. The default is to abort on any malformed article.
With `--isolate` or `analyze(root, pin, isolate=True)`, an unsupported article structure
produces only its filename and `unsupported_article` status. Archive, receipt, hash
and encoding errors always abort the entire report.

## Reading the JSON

Ordinary article paragraphs are numbered from one, including empty paragraphs.
The report omits source text and product IDs. `observations` are lexical candidates
only. Conditions are markers from money-bearing paragraphs. Recognized historical
comparisons following a single-item rate are excluded and flagged by `history_excluded`.

`compared` means a body calculation was possible. Every amount is in integer fen.

- `explicit_cut` checks `body_gap_fen = start - cut - claim`. The promotional price,
  reduction and advertised payable or low price must be explicit. Savings may follow
  the claim. A subsidy percentage beside an amount contributes no extra reduction.
- `single_rate` uses an explicit original price as the base. The gap is that price
  times the stated single-item payment fraction, minus the advertised price.
  Fractional fen cause abstention. There is no rounding or inferred cash discount.
- `unit=kit` treats a matching two-module memory kit as one order unit. Both
  descriptions must agree on total capacity, module size, count, DDR generation,
  speed and latency. The paragraph must name a kit. No per-module price is derived.

`card_gap_fen` is the displayed card amount minus the promotional or original base.
Read `card_relation` alongside this difference. A card can equal the base (`start`),
the advertised final amount (`claim`), `both`, or `neither`. A final-price card
can have a nonzero base difference.

The check requires one card, one money paragraph and an explicit single-unit offer.
Local attribution requires a brand, matching model markers and compatible capacity
labels. Separated GPU model numbers, suffixes, DDR speed and latency are checked.
A repeated capacity alone is insufficient. A match does not prove a retail SKU.
If the title and paragraph identify a model and variant but the card cannot be
matched, `identity_unknown` allows only body arithmetic. No card gap is reported.
Price equality never identifies a product. `unresolved`, `unattributed`, `invalid_card`
and `listing` pages have no computed differences.

The narrow grammar deliberately skips many offers. Language matching is heuristic.
A gap may reflect omitted terms, timing or variants. Neither agreement nor a gap
establishes retail availability, an invoice price, a completed sale or deception.

## Tests

```sh
python3 -B -m unittest discover -s tests -p test_offer_math.py
```

Synthetic tests run by default. To include an offline regression, export
`OFFER_ARCHIVE`, `OFFER_PIN` and `OFFER_COUNTS` before running the same command.
The comma-separated counts are pages, body comparisons, nonzero body gaps and
nonzero card-to-base gaps. The first count includes listing pages. The last count
includes cards equal to the advertised final price when the base differs.
Keep archives and pins private.
