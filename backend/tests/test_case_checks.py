from collections import UserDict
from decimal import Decimal

import pytest

from app.core.case_checks import check_rule, validate_schema
from app.core.types import EvaluatorType, FailureReason, RuleSpec, Severity, ValueState

_SCHEMA = {
    "type": "object",
    "properties": {"total_amount": {"type": "string"}},
    "required": ["total_amount"],
    "additionalProperties": False,
}
_RULE_NAME = "subtotal_plus_tax_equals_total"


def test_valid_schema_result_is_case_level() -> None:
    outcome = validate_schema(UserDict(total_amount="1180.00"), _SCHEMA, severity=Severity.HIGH)

    assert outcome.passed
    assert outcome.field_path == "$"
    assert outcome.evaluator_type is EvaluatorType.JSON_SCHEMA
    assert outcome.severity is Severity.HIGH
    assert outcome.actual_state is ValueState.ABSENT
    assert outcome.expected is outcome.actual is outcome.failure_reason is outcome.detail is None


@pytest.mark.parametrize(
    ("output", "path", "message"),
    [
        ({"total_amount": 1180}, "$.total_amount", "is not of type"),
        ({}, "$", "required property"),
        ({"total_amount": "1180.00", "extra": True}, "$", "Additional properties"),
    ],
)
def test_schema_failure_records_path_and_message(
    output: dict[str, object], path: str, message: str
) -> None:
    outcome = validate_schema(output, _SCHEMA, severity=Severity.CRITICAL)

    assert not outcome.passed
    assert outcome.failure_reason is FailureReason.SCHEMA_INVALID
    assert outcome.detail.startswith(f"{path}: ")
    assert message in outcome.detail


def test_schema_errors_are_sorted_and_limited_to_five() -> None:
    fields = "fedcba"
    schema = {"type": "object", "properties": {field: {"type": "string"} for field in fields}}
    output = dict.fromkeys(fields, 1)
    first = validate_schema(output, schema, severity=Severity.CRITICAL)
    second = validate_schema(dict(reversed(list(output.items()))), schema, severity=Severity.CRITICAL)

    assert first == second
    assert [error.split(": ", 1)[0] for error in first.detail.split("; ")] == [
        "$.a",
        "$.b",
        "$.c",
        "$.d",
        "$.e",
    ]


def test_invalid_schema_raises_value_error() -> None:
    with pytest.raises(ValueError, match="invalid JSON schema"):
        validate_schema({}, {"type": "no-such-type"}, severity=Severity.CRITICAL)


@pytest.mark.parametrize("keyword", ["$ref", "$dynamicRef"])
def test_external_schema_reference_is_rejected_even_in_unused_subschema(keyword: str) -> None:
    schema = {"$defs": {"amount": {"allOf": [{keyword: "http://example.com/x.json"}]}}}

    with pytest.raises(ValueError, match="must be a local fragment"):
        validate_schema({}, schema, severity=Severity.CRITICAL)


def test_local_schema_reference_works() -> None:
    schema = {
        "$defs": {"amount": {"type": "string"}},
        "properties": {"total_amount": {"$ref": "#/$defs/amount"}},
    }
    assert validate_schema({"total_amount": "1180.00"}, schema, severity=Severity.CRITICAL).passed


def test_schema_requires_mapping_output() -> None:
    with pytest.raises(TypeError, match="output must be a Mapping"):
        validate_schema([], _SCHEMA, severity=Severity.CRITICAL)


@pytest.mark.parametrize(
    "output",
    [
        {"subtotal": "1000.00", "tax_amount": "180.00", "total_amount": "1180.00"},
        {"subtotal": "1000.00", "total_amount": "1000.00"},
        {"subtotal": "1000.00", "tax_amount": None, "total_amount": "1000.00"},
        {"subtotal": "1,000.00", "tax_amount": "180.00", "total_amount": "1,180.02"},
    ],
)
def test_subtotal_rule_passes_for_valid_amounts(output: dict[str, object]) -> None:
    result = check_rule(output, RuleSpec(_RULE_NAME, Decimal("0.02"), Severity.HIGH))

    assert result.passed
    assert result.field_path == f"$rule:{_RULE_NAME}"
    assert result.evaluator_type is EvaluatorType.CUSTOM_RULE
    assert result.severity is Severity.HIGH
    assert result.actual_state is ValueState.ABSENT
    assert result.expected is result.actual is result.failure_reason is result.detail is None


def test_subtotal_rule_rejects_difference_just_above_tolerance() -> None:
    result = check_rule(
        {"subtotal": "1000.00", "tax_amount": "180.00", "total_amount": "1180.0201"},
        RuleSpec(_RULE_NAME, Decimal("0.02"), Severity.HIGH),
    )

    assert not result.passed
    assert result.failure_reason is FailureReason.RULE_FAILED
    assert result.detail == "subtotal + tax != total (difference 0.0201)"


@pytest.mark.parametrize(
    ("output", "field"),
    [
        ({"total_amount": "1180.00"}, "subtotal"),
        ({"subtotal": None, "total_amount": "1180.00"}, "subtotal"),
        ({"subtotal": "1000.00"}, "total_amount"),
        ({"subtotal": "1000.00", "total_amount": "abc"}, "total_amount"),
        ({"subtotal": "1000.00", "tax_amount": "abc", "total_amount": "1180.00"}, "tax_amount"),
        ({"subtotal": 1000.00, "total_amount": "1000.00"}, "subtotal"),
    ],
)
def test_subtotal_rule_identifies_unavailable_input(output: dict[str, object], field: str) -> None:
    result = check_rule(output, RuleSpec(_RULE_NAME, Decimal("0"), Severity.HIGH))

    assert not result.passed
    assert result.failure_reason is FailureReason.INPUTS_UNAVAILABLE
    assert field in result.detail


def test_unknown_rule_raises_value_error() -> None:
    with pytest.raises(ValueError, match="unknown business rule"):
        check_rule({}, RuleSpec("unknown", Decimal("0"), Severity.HIGH))
