"""Pure text/amount normalization helpers for the evaluators (decision O8).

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


class NumericParseError(ValueError):
    """A value could not be parsed as a finite decimal amount.

    Subclasses ``ValueError`` so callers that only care that parsing failed
    can catch either. ``reason`` is a short, stable, human-readable cause.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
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
