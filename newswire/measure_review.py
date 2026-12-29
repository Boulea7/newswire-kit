"""Find measurements left behind when a report was shortened. Never approves a claim."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

_DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")
# A product name (A100, RX 8000), an interface (PCIe x16) or a screen
# resolution (3840 x 2160) is not a speedup. Preserve Gb, GB and sign.
_NUMBER = re.compile(
    r"(?<![a-zA-Z0-9_.+\-])(?<![0-9],)(?P<value>[+\-]?(?:"
    r"[0-9]{1,3}(?:,[0-9]{3}){1,3}(?:\.[0-9]{1,6})?|[0-9]{1,12}(?:[.,][0-9]{1,6})?|"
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


def measures(text: str, *, comma_decimal: bool = False) -> dict[str, str]:
    """Distinct normalized spellings mapped to possible comparison groups."""
    result = {}
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    for match in _NUMBER.finditer(text):
        raw, unit = match.groups()
        if raw[0] in "+-" and match.start() and text[match.start()-1].isdigit():
            continue
        if "点" in raw or raw[-1] in "一二两三四五六七八九":
            if unit != "倍" or (match.start() and text[match.start()-1] in "十百千万亿点"):
                continue
            raw = raw.translate(_DIGITS).replace("点", ".")
        if "," in raw:
            if not comma_decimal:
                if not re.fullmatch(r"[+\-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?", raw):
                    continue
                raw = raw.replace(",", "")
            else:
                if "." in raw or raw.count(",") != 1:
                    continue
                raw = raw.replace(",", ".")
        elif comma_decimal and re.search(r"\.[0-9]{3}$", raw):
            continue  # ambiguous decimal or thousands grouping
        value = format(Decimal(raw).normalize(), "f")
        if raw.startswith("+"):
            value = "+" + value
        unit = _UNITS.get(unit, unit)
        result[value + unit] = _PEERS.get(unit, unit)
    return result


def density(text: str, *, comma_decimal: bool = False) -> int:
    """Rank a comparison without using a hand-built list of model names or companies."""
    groups = list(measures(text, comma_decimal=comma_decimal).values())
    return min(4, max((groups.count(k) for k in set(groups)), default=0))


def compare(note: str, passages: list[dict], *, comma_decimal: bool = False) -> dict:
    """Only return pointers and unit-bearing numbers. Never splice quotations or infer meaning."""
    mentions = set(measures(note))
    seen, flags = set(), []
    for passage in passages:
        values = measures(passage["text"], comma_decimal=comma_decimal)
        seen.update(values)
        cited = [n for n in values if n in mentions]
        peers = {values[n] for n in cited}
        missing = [n for n in values if values[n] in peers and n not in mentions]
        if missing:
            flags.append(dict(start=passage["start"], end=passage["end"],
                              cited=cited, other_in_paragraph=missing))
    return dict(review=flags, not_located=sorted(mentions - seen),
                has_numeric_overlap=bool(mentions & seen))
