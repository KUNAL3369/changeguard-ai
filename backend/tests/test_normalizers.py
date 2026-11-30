import decimal

import pytest

from app.core.normalizers import (
    DateParseError,
    NumericParseError,
    normalize_text,
    parse_date,
    parse_decimal,
)
from app.core.types import DateOrder


@pytest.mark.parametrize(
    ("value", "order", "iso"),
    [
        ("1900-01-01", None, "1900-01-01"),
        ("2100-12-31", None, "2100-12-31"),
        (" 5  January\t2026 ", None, "2026-01-05"),
        ("Sep 5, 2026", None, "2026-09-05"),
        ("03.04.2026", DateOrder.DMY, "2026-04-03"),
        ("03.04.2026", DateOrder.MDY, "2026-03-04"),
    ],
)
def test_parse_date_returns_iso(value: str, order: DateOrder | None, iso: str) -> None:
    assert parse_date(value, date_order=order) == iso


@pytest.mark.parametrize(
    ("value", "order", "kind"),
    [
        ("15/01/2026", None, "ambiguous"),
        ("15/01/2026", DateOrder.MDY, "unparseable"),
        ("", None, "unparseable"),
        ("Sep. 5, 2026", None, "unparseable"),
        ("2026-01-15Z", None, "unparseable"),
    ],
)
def test_parse_date_error_exposes_kind_and_reason(value: str, order: DateOrder | None, kind: str) -> None:
    with pytest.raises(DateParseError) as exc:
        parse_date(value, date_order=order)

    assert exc.value.kind == kind
    assert exc.value.reason == str(exc.value)
    assert exc.value.reason


def test_identical_string_passes_through() -> None:
    assert normalize_text("Acme Ltd.", case_sensitive=True) == "Acme Ltd."


def test_leading_and_trailing_whitespace_is_trimmed() -> None:
    assert normalize_text("  Acme Ltd. \t", case_sensitive=True) == "Acme Ltd."


def test_internal_multiple_spaces_collapse_to_one() -> None:
    assert normalize_text("Acme   Ltd.", case_sensitive=True) == "Acme Ltd."


def test_tabs_newlines_and_nbsp_collapse() -> None:
    raw = "a \t b\n c\u00a0d"

    assert normalize_text(raw, case_sensitive=True) == "a b c d"


def test_whitespace_only_becomes_empty_string() -> None:
    assert normalize_text(" \t\n\u00a0 ", case_sensitive=True) == ""


def test_nfc_composed_and_decomposed_are_equal() -> None:
    composed = "Caf\u00e9"
    decomposed = "Cafe\u0301"

    assert normalize_text(composed, case_sensitive=True) == normalize_text(
        decomposed, case_sensitive=True
    )


def test_case_is_preserved_when_case_sensitive() -> None:
    assert normalize_text("Acme Ltd", case_sensitive=True) == "Acme Ltd"


def test_case_is_folded_when_not_case_sensitive() -> None:
    assert normalize_text("Acme Ltd", case_sensitive=False) == "acme ltd"


def test_casefold_maps_sharp_s_to_double_s() -> None:
    assert normalize_text("Stra\u00dfe", case_sensitive=False) == normalize_text(
        "STRASSE", case_sensitive=False
    )
    assert normalize_text("Stra\u00dfe", case_sensitive=True) != normalize_text(
        "STRASSE", case_sensitive=True
    )


def test_punctuation_is_preserved() -> None:
    assert normalize_text("Acme Ltd.", case_sensitive=True) == "Acme Ltd."


def test_nfkc_is_not_applied() -> None:
    # Full-width "A" would become ASCII "A" under NFKC; NFC keeps it.
    assert normalize_text("\uff21", case_sensitive=True) == "\uff21"


def test_zero_width_space_is_not_removed() -> None:
    # Known limit (documented): zero-width characters are not whitespace.
    assert normalize_text("a\u200bb", case_sensitive=True) == "a\u200bb"


def test_different_dash_characters_stay_distinct() -> None:
    assert normalize_text("a\u2013b", case_sensitive=True) != normalize_text(
        "a-b", case_sensitive=True
    )


def test_normalize_text_is_idempotent() -> None:
    raw = "  Caf\u00e9\u0301 \t Stra\u00dfe\n NBSP\u00a0end  "

    once = normalize_text(raw, case_sensitive=False)
    twice = normalize_text(once, case_sensitive=False)

    assert twice == once


def test_normalize_text_rejects_non_str() -> None:
    with pytest.raises(TypeError, match="expects str"):
        normalize_text(42, case_sensitive=True)  # type: ignore[arg-type]


# --- parse_decimal (T10) ----------------------------------------------------


def test_parse_decimal_int_is_exact() -> None:
    assert parse_decimal(1234) == decimal.Decimal("1234")
    assert parse_decimal(0) == decimal.Decimal(0)


def test_parse_decimal_decimal_passthrough() -> None:
    value = decimal.Decimal("1180.50")

    assert parse_decimal(value) is value


def test_parse_decimal_accepts_us_string_formats() -> None:
    assert parse_decimal("1,180.50") == decimal.Decimal("1180.50")
    assert parse_decimal("1180.5") == decimal.Decimal("1180.5")
    assert parse_decimal("1,000") == decimal.Decimal("1000")
    assert parse_decimal("-1,234.50") == decimal.Decimal("-1234.50")
    assert parse_decimal("+5") == decimal.Decimal("5")
    assert parse_decimal("   42  ") == decimal.Decimal("42")


def test_parse_decimal_rejects_bool() -> None:
    with pytest.raises(NumericParseError, match="bool"):
        parse_decimal(True)


def test_parse_decimal_rejects_float() -> None:
    with pytest.raises(NumericParseError, match="parse_float=Decimal"):
        parse_decimal(10.5)


def test_parse_decimal_rejects_non_finite_decimal() -> None:
    with pytest.raises(NumericParseError, match="NaN and Infinity"):
        parse_decimal(decimal.Decimal("NaN"))
    with pytest.raises(NumericParseError, match="NaN and Infinity"):
        parse_decimal(decimal.Decimal("Infinity"))


def test_parse_decimal_rejects_other_types() -> None:
    for value in (None, [], {}):
        with pytest.raises(NumericParseError, match="unsupported type"):
            parse_decimal(value)


@pytest.mark.parametrize(
    "text",
    [
        "abc",
        "$1,180.50",
        "USD 100",
        "1e3",
        "1E3",
        "1.180,50",
        "(100.00)",
        "12%",
        "NaN",
        "Infinity",
        "-Infinity",
        "1,18,000",
        "1,18",
        "1,000,000,0000",
        "",
        "1 000",
        "1,,000",
        "--5",
        "5.",
        ".5",
    ],
)
def test_parse_decimal_rejects_bad_strings(text: str) -> None:
    with pytest.raises(NumericParseError):
        parse_decimal(text)


def test_parse_decimal_error_carries_short_reason() -> None:
    with pytest.raises(NumericParseError) as excinfo:
        parse_decimal("abc")

    assert excinfo.value.reason
    assert len(excinfo.value.reason) < 200


def test_parse_decimal_result_is_always_finite() -> None:
    parsed = parse_decimal("0.000000000000000000000000001")

    assert parsed.is_finite()
