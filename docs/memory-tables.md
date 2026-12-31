# Inspect an archived DRAM and NAND bulletin

Run from the project root with Python 3.10+ and the standard library. Supply the folder from `newswire.bulletin_capture` and the SHA-256 of `integrity.json` recorded independently when it was captured. Keep the folder and its output private.

```sh
python3 -B -m newswire.memory_tables "$FOLDER" --sha256 "$PIN"
python3 -B -m newswire.memory_tables "$FOLDER" --sha256 "$PIN" --table dram_contract --json
python3 -B -m newswire.memory_tables "$FOLDER" --sha256 "$PIN" --cutoff "$DEADLINE" --as-of "$REFERENCE" --max-age-hours 48
```

The index shows each panel's ID, product form, own update time in UTC+08, period if printed, quote count, eTT count and age status. Use an ID from the index with `--table` to see its rows. Both modes validate both pages before printing any output. `--json` keeps the same scope.

## How to read the results

- `within_age` means the panel timestamp falls within the selected age limit. The default is 24 hours relative to archive availability. This is a screening rule chosen for replay. It says nothing about publication schedules or whether a new observation exists today.
- `stale` marks older observations. Historical inspection still shows their rows. Filter on the enclosing table's status before using rows in any time-sensitive analysis.
- `no_quotes` means a known listing has no numeric price table. Its rows are empty and its clock stays null. A broken or empty expected price table fails validation.
- `--cutoff` tightens the capture deadline. Availability must precede both deadlines. `--as-of` sets the age reference at or after availability. It may be later than the acquisition deadline. Use ISO timestamps with offsets. The host clock never selects the replay date.
- The parser reads only the update field in each panel. Notices, other panels, footnotes and response times cannot supply it. A dated heading must match the update month or quarter. Month-only labels retain the printed half and month. They do not acquire a guessed year. Older months remain distinct across year boundaries.
- A table's market is spot, contract or street. The mixed DRAM contract table distinguishes DIMM labels from chip densities per row. The eTT tag requires an explicit label. An absent tag leaves the grade unknown. Retain the original capacity spelling and distinguish Gb from GB.
- Prices and percentage points are decimal strings. Column names preserve daily, weekly and session distinctions. Uncertain changes stay null. Currency and quote unit stay null. No exchange rates, basket totals, transaction prices or retail verification are inferred, including for SSD street observations.

## Validation and limits

Only the English DRAM and NAND price URLs from the capture catalog are accepted together. The optional memory research page is checked for integrity and skipped. There is no network access. A trusted pin detects archive edits but cannot authenticate a publisher or independently verify the collector's clock.

A failed integrity check, late capture, incomplete page, unknown schema, inconsistent period, future panel timestamp or invalid price range exits with code 2. A publisher layout change may require reviewing the parser. Synthetic tests run with `python3 -B -m unittest discover -s tests -p test_memory_tables.py`.
