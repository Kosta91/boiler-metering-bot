"""Parsing of stoker messages like "2a-40" and normalization of boiler/house names."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

# Boilers and houses are created by an administrator and identified by a short
# name. Names are compared in a canonical form: no spaces, upper case, Latin
# letters transliterated to Cyrillic, so "2a", "2A", "2а" and "2А" are the same.
_TRANSLIT = str.maketrans(
    {
        "A": "А", "B": "Б", "V": "В", "G": "Г", "D": "Д", "E": "Е", "Z": "З",
        "I": "И", "K": "К", "L": "Л", "M": "М", "N": "Н", "O": "О", "P": "П",
        "R": "Р", "S": "С", "T": "Т", "U": "У", "F": "Ф", "H": "Х", "C": "Ц",
    }
)
MAX_CODE_LENGTH = 8
# Digits and Cyrillic capital letters (Russian and Ukrainian alphabets)
_CODE_RE = re.compile(r"^[0-9А-ЯЁІЇЄҐ]{1,%d}$" % MAX_CODE_LENGTH)

# <boiler><separator><kg>[unit]; the separator is a dash of any kind, ":", "="
# or a space. The boiler name may have a space before its letter ("2 a-40").
# Unit is optional: "kg" or its Cyrillic spelling.
_LOAD_RE = re.compile(
    r"^\s*([^\W_]+(?:\s*[^\W\d_]+)?)\s*(?:[-‐-―:=]|\s)\s*"
    r"(\d+(?:[.,]\d+)?)\s*(?:kg|кг)?\.?\s*$",
    re.IGNORECASE,
)


class ParseError(ValueError):
    """Raised with a machine-readable reason; texts are resolved by the caller."""

    FORMAT = "format"
    BOILER = "boiler"
    AMOUNT = "amount"
    TOO_MUCH = "too_much"

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class ParsedLoad:
    # Canonical boiler name; whether such a boiler exists is checked by the caller
    boiler_code: str
    kg: Decimal


def normalize_code(raw: str) -> str | None:
    """Return the canonical name of a boiler or a house, or None if it is invalid."""
    code = re.sub(r"\s+", "", raw).upper().translate(_TRANSLIT)
    return code if _CODE_RE.match(code) else None


def parse_kg(raw: str, max_kg: Decimal) -> Decimal:
    """Parse a positive weight with at most one decimal place kept."""
    cleaned = raw.strip().lower().replace(",", ".")
    cleaned = re.sub(r"\s*(kg|кг)\.?$", "", cleaned)
    try:
        kg = Decimal(cleaned)
    except InvalidOperation:
        raise ParseError(ParseError.AMOUNT, raw) from None
    if not kg.is_finite() or kg <= 0:
        raise ParseError(ParseError.AMOUNT, raw)
    kg = kg.quantize(Decimal("0.1"))
    if kg <= 0:
        raise ParseError(ParseError.AMOUNT, raw)
    if kg > max_kg:
        raise ParseError(ParseError.TOO_MUCH, str(max_kg))
    return kg


def parse_load(text: str, max_kg: Decimal) -> ParsedLoad:
    match = _LOAD_RE.match(text)
    if not match:
        raise ParseError(ParseError.FORMAT)
    code = normalize_code(match.group(1))
    if code is None:
        raise ParseError(ParseError.BOILER, match.group(1).strip())
    return ParsedLoad(boiler_code=code, kg=parse_kg(match.group(2), max_kg))
