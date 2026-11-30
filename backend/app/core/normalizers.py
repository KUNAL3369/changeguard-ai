"""Pure text, amount, and date normalization helpers for the evaluators.

Pure Python: no I/O, no clock, no float, no environment access.
Text normalization steps (in order): NFC -> whitespace trim/collapse ->
optional casefold.
NFKC is deliberately NOT used: compatibility folding can change meaning
(e.g. full-width or ligature characters) and the dataset must control
what is equivalent.
"""

import decimal
import re
import unicodedata
from datetime import date
from typing import Literal

from app.core.types import DateOrder


class NumericParseError(ValueError):
    """A value could not be parsed as a finite decimal amount.

    Subclasses ``ValueError`` so callers that only care that parsing failed
    can catch either. ``reason`` is a short, stable, human-readable cause.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class DateParseError(ValueError):
    def __init__(self, kind: Literal["ambiguous", "unparseable"], reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


# US format only: optional sign, digits with optional 3-digit thousands
# grouping, "." as decimal separator. Grouping must be exact: "1,180.50" and
# "1,000,000" match, while "1000,000", "1,18,000", "1,18" and "1.180,50" do not.
# A decimal point must be followed by at least one digit, so "5." and ".5" are
# rejected (no trailing or bare decimal point).
_AMOUNT_RE = re.compile(
    r"(?P<sign>[+-]?)"
    r"(?P<number>[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)"
    r"(?:\.(?P<frac>[0-9]+))?"
)

_ISO_DATE_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_DAY_NAME_DATE_RE = re.compile(r"([0-9]{1,2}) ([a-z]+) ([0-9]{4})")
_NAME_DAY_DATE_RE = re.compile(r"([a-z]+) ([0-9]{1,2}), ([0-9]{4})")
_NUMERIC_DATE_RE = re.compile(r"([0-9]{1,2})([/.-])([0-9]{1,2})\2([0-9]{4})")
_MONTHS = {
    spelling: number
    for number, spellings in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for spelling in spellings
}


def normalize_text(value: str, *, case_sensitive: bool) -> str:
    """Return the normalized form of ``value``.

    1. ``unicodedata.normalize("NFC", value)`` -- composed vs decomposed
       Unicode becomes one canonical sequence.
    2. ``" ".join(value.split())`` -- trims and collapses every Unicode
       whitespace run (spaces, tabs, newlines, NBSP) to a single space.
    3. If ``case_sensitive`` is false, apply ``casefold()`` last so that
       case folding runs on the already-canonical string (e.g. "Stra\\u00dfe"
       and "STRASSE" both become "strasse").

    Punctuation, dashes and zero-width characters are NOT touched: they are
    significant differences between expected and actual output. The function
    is idempotent: applying it twice equals applying it once.
    """
    if not isinstance(value, str):
        raise TypeError(f"normalize_text expects str, got {type(value).__name__}")
    normalized = unicodedata.normalize("NFC", value)
    normalized = " ".join(normalized.split())
    if not case_sensitive:
        normalized = normalized.casefold()
    return normalized


def parse_decimal(value: object) -> decimal.Decimal:
    """Return ``value`` as a finite ``decimal.Decimal``.

    Accepted: ``int`` (never ``bool``), finite ``decimal.Decimal``, and
    ``str`` in US format (surrounding whitespace trimmed, optional sign,
    optional 3-digit thousands grouping, "." as decimal separator).

    Rejected with :class:`NumericParseError`: ``bool``, ``float`` (a float
    means the model JSON was not parsed with ``parse_float=Decimal``),
    any other type, and strings carrying currency symbols/codes, exponent
    notation, European grouping (``1.180,50``), accounting negatives
    (``(100.00)``), percent signs, ``NaN``/``Infinity``, empty strings or
    misplaced/mis-grouped commas. The result is always finite: this
    function never returns NaN or Infinity.
    """
    if isinstance(value, bool):
        raise NumericParseError("bool is not a numeric amount")
    if isinstance(value, float):
        raise NumericParseError(
            "float is not allowed; parse model JSON with parse_float=Decimal"
        )
    if isinstance(value, int):
        return decimal.Decimal(value)
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            raise NumericParseError("NaN and Infinity are not valid amounts")
        return value
    if not isinstance(value, str):
        raise NumericParseError(f"unsupported type {type(value).__name__}")

    match = _AMOUNT_RE.fullmatch(value.strip())
    if match is None:
        raise NumericParseError(
            "expected a decimal amount in US format "
            "(digits, optional ,XXX grouping, '.' as decimal separator)"
        )
    digits = match.group("number").replace(",", "")
    if match.group("frac") is not None:
        digits = f"{digits}.{match.group('frac')}"
    parsed = decimal.Decimal(f"{match.group('sign')}{digits}")
    if not parsed.is_finite():  # defensive; digit-only input cannot be non-finite
        raise NumericParseError("NaN and Infinity are not valid amounts")
    return parsed


def parse_date(value: str, *, date_order: DateOrder | None) -> str:
    """Parse a supported date format and return its canonical ISO date."""
    text = " ".join(value.split())
    named_text = text.lower()
    if match := _ISO_DATE_RE.fullmatch(text):
        year, month, day = map(int, match.groups())
    elif match := _DAY_NAME_DATE_RE.fullmatch(named_text):
        day_text, month_name, year_text = match.groups()
        year, month, day = int(year_text), _MONTHS.get(month_name, 0), int(day_text)
    elif match := _NAME_DAY_DATE_RE.fullmatch(named_text):
        month_name, day_text, year_text = match.groups()
        year, month, day = int(year_text), _MONTHS.get(month_name, 0), int(day_text)
    elif match := _NUMERIC_DATE_RE.fullmatch(text):
        if date_order is None:
            raise DateParseError("ambiguous", "numeric date requires an explicit date order")
        first, _, second, year_text = match.groups()
        day_text, month_text = (first, second) if date_order is DateOrder.DMY else (second, first)
        year, month, day = int(year_text), int(month_text), int(day_text)
    else:
        raise DateParseError("unparseable", "unsupported date format")

    if not 1900 <= year <= 2100:
        raise DateParseError("unparseable", "date year must be between 1900 and 2100")
    try:
        return date(year, month, day).isoformat()
    except ValueError as exc:
        raise DateParseError("unparseable", "invalid calendar date") from exc
