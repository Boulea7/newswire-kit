"""Find measurements left behind when a report was shortened. Never approves a claim."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

_DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")
# A product name (A100, RX 8000), an interface (PCIe x16) or a screen
# resolution (3840 x 2160) is not a speedup. Preserve Gb, GB and sign.
_START = r"(?<![a-zA-Z0-9_.+\-])(?<![0-9],)"
_ARABIC = (
    r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,3}(?:\.[0-9]{1,6})?|"
    r"[0-9]{1,3}(?:\.[0-9]{3}){1,3},[0-9]{1,6}|[0-9]{1,12}(?:[.,][0-9]{1,6})?)"
)
# Mask only separators between complete storage quantities. Leave /s and signs intact.
_STORAGE = rf"(?>{_ARABIC}\s*[TGKM][Bb](?:/s)?)"
_CONFIG = re.compile(_START + _STORAGE + rf"(?:\s*[+/]\s*{_STORAGE})+(?![A-Za-z0-9_/])")
_NUMBER = re.compile(
    _START + rf"(?P<value>[+\-]?(?:{_ARABIC}|"
    r"[一二两三四五六七八九](?:点[零〇一二三四五六七八九]{1,6})?))\s*"
    r"(?P<unit>GBit/s|Gbit/s|Gbps|[TGKM][Bb]/s|[TGKM][Bb]|[Bb]it|"
    r"[kMGT]Hz|[TM]FLOPS?|TOPS|[mk]?W|[mμ]?s|fps|FPS|tok(?:en)?s?/s|"
    r"倍|%|[×xX](?!\s*[0-9])|美元|元|欧元|万[美欧]?元)"
    r"(?![A-Za-z0-9_/])"
)
_UNITS = {
    "GBit/s": "Gb/s", "Gbit/s": "Gb/s", "Gbps": "Gb/s",
    "×": "倍", "x": "倍", "X": "倍", "Bit": "bit", "FPS": "fps",
    "tokens/s": "tok/s", "token/s": "tok/s", "toks/s": "tok/s",
}
_FAMILIES = {
    "memory": {"GB", "TB", "MB", "KB", "Gb", "Tb", "Mb", "Kb", "bit", "Gb/s",
               "GB/s", "MB/s", "TB/s", "Mb/s", "Tb/s"},
    "rate": {"倍", "fps", "tok/s", "s", "ms", "μs"},
    "power": {"W", "mW", "kW"},
}
_PEERS = {unit: key for key, units in _FAMILIES.items() for unit in units}


def _decimal(raw: str, comma_decimal: bool) -> str | None:
    if comma_decimal:
        if re.fullmatch(r"[+\-]?[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]+", raw):
            return raw.replace(".", "").replace(",", ".")
        if ("." in raw and "," in raw) or raw.count(",") > 1 or re.search(r"\.[0-9]{3}$", raw):
            return None
        return raw.replace(",", ".")
    if "," in raw and not re.fullmatch(r"[+\-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?", raw):
        return None
    return raw.replace(",", "")


def _scan(text: str, comma_decimal: bool, warnings: list | None = None,
          note_for: set[str] | None = None) -> dict[str, str]:
    result = {}
    german_note = comma_decimal and note_for is not None
    original = text
    # A compatibility character such as ㎇ can expand. Keep offsets into the input
    # when a review may need to quote an ambiguous spelling.
    offsets = None
    if warnings is not None and not text.isascii():
        parts = [unicodedata.normalize("NFKC", c) for c in text]
        offsets = [i for i, part in enumerate(parts) for _ in part]
        text = "".join(parts)
    else:
        text = unicodedata.normalize("NFKC", text)
    text = text.replace("−", "-")
    text = _CONFIG.sub(lambda m: re.sub(r"\+|/(?!s)", " ", m[0]), text)
    for match in _NUMBER.finditer(text):
        raw, unit = match.groups()
        if raw[0] in "+-" and match.start() and text[match.start() - 1].isdigit():
            continue
        if "点" in raw or raw[-1] in "一二两三四五六七八九":
            if unit != "倍" or (match.start() and text[match.start() - 1] in "十百千万亿点"):
                continue
            raw = raw.translate(_DIGITS).replace("点", ".")
        # German sources use decimal commas. A note may quote them directly
        # or use decimal points. A lone grouping-sized separator in such a note
        # needs corroboration from the source before it can be used.
        decimal_comma = raw.rfind(",") > raw.rfind(".") if german_note else comma_decimal
        number = _decimal(raw, decimal_comma)
        if number is not None:
            value = format(Decimal(number).normalize(), "f")
            if number.startswith("+"):
                value = "+" + value
            unit = _UNITS.get(unit, unit)
            key = value + unit
            ambiguous = german_note and re.fullmatch(r"[+\-]?[1-9][0-9]{0,2}[.,][0-9]{3}", raw)
            if not ambiguous or (key in note_for and number.replace(".", "") + unit not in note_for):
                result[key] = _PEERS.get(unit, unit)
                continue
        if warnings is not None:
            a, b = match.span()
            if offsets is not None:
                a, b = offsets[a], offsets[b - 1] + 1
            warnings.append(dict(raw=original[a:b], reason="ambiguous_number_format"))
    return result


def measures(text: str, *, comma_decimal: bool = False) -> dict[str, str]:
    """Distinct normalized spellings mapped to possible comparison groups."""
    return _scan(text, comma_decimal)


def density(text: str, *, comma_decimal: bool = False) -> int:
    """Rank a comparison without using a hand-built list of model names or companies."""
    groups = list(measures(text, comma_decimal=comma_decimal).values())
    return min(4, max((groups.count(k) for k in set(groups)), default=0))


def compare(note: str, passages: list[dict], *, comma_decimal: bool = False) -> dict:
    """Only return pointers and unit-bearing numbers. Never splice quotations or infer meaning."""
    seen, readings, warnings = set(), [], []
    for passage in passages:
        span = dict(start=passage["start"], end=passage["end"])
        issues = []
        values = _scan(passage["text"], comma_decimal, issues)
        warnings.extend(dict(source="passage", **span, **issue) for issue in issues)
        seen.update(values)
        readings.append((span, values))
    issues = []
    mentions = set(_scan(note, comma_decimal, issues, note_for=seen))
    warnings.extend(dict(source="note", **issue) for issue in issues)
    flags, locations = [], []
    for span, values in readings:
        cited = [n for n in values if n in mentions]
        if not cited:
            continue
        locations.append(dict(**span, values=cited))
        peers = {values[n] for n in cited}
        missing = [n for n in values if values[n] in peers and n not in mentions]
        if missing:
            flags.append(dict(**span, cited=cited, other_in_paragraph=missing))
    return dict(review=flags, not_located=sorted(mentions - seen),
                has_numeric_overlap=bool(locations), locations=locations, number_warnings=warnings)
