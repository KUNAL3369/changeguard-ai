from decimal import Decimal

import pytest

from app.core import case_eval
from app.core.case_eval import evaluate_case
from app.core.types import EvaluatorType, FieldSpec, RuleSpec, Severity, ValueState


def _field(
    path: str, evaluator: EvaluatorType = EvaluatorType.EXACT, *, required: bool = True
) -> FieldSpec:
    return FieldSpec(path, evaluator, Severity.MEDIUM, required=required)


def test_case_preserves_field_order_and_counts_mixed_results() -> None:
    expected = {"first": "A", "second": "B", "expected_extra": "ignored"}
    actual = {"first": "A", "second": "changed", "actual_extra": "ignored"}
    result = evaluate_case(expected, actual, [_field("second"), _field("first")])

    assert [entry.field_path for entry in result.results] == ["second", "first"]
    assert [entry.passed for entry in result.results] == [False, True]
    assert (result.passed_count, result.failed_count, result.all_passed) == (1, 1, False)


def test_case_distinguishes_missing_null_and_present_values() -> None:
    expected = {"missing": None, "null": None, "present": 0}
    actual = {"null": None, "present": 0}
    result = evaluate_case(
        expected,
        actual,
        [_field("missing", required=False), _field("null", required=False), _field("present")],
    )

    assert [item.actual_state for item in result.results] == [
        ValueState.ABSENT,
        ValueState.NULL,
        ValueState.PRESENT,
    ]
    assert (result.passed_count, result.failed_count, result.all_passed) == (3, 0, True)


def test_case_requires_expected_key() -> None:
    with pytest.raises(ValueError, match="no expected value"):
        evaluate_case({}, {}, [_field("invoice_number")])


@pytest.mark.parametrize("path", ["nested.field", "$x"])
def test_case_rejects_unsupported_paths(path: str) -> None:
    with pytest.raises(ValueError, match="unsupported field path"):
        evaluate_case({path: None}, {}, [_field(path)])


def test_case_rejects_duplicate_specs() -> None:
    spec = _field("invoice_number")
    with pytest.raises(ValueError, match="duplicate field path"):
        evaluate_case({"invoice_number": "1"}, {}, [spec, spec])


@pytest.mark.parametrize("evaluator", [EvaluatorType.JSON_SCHEMA, EvaluatorType.CUSTOM_RULE])
def test_case_rejects_case_level_field_specs(evaluator: EvaluatorType) -> None:
    with pytest.raises(ValueError, match="case-level checks"):
        evaluate_case({"total_amount": None}, {}, [_field("total_amount", evaluator)])


@pytest.mark.parametrize("invalid", [None, [], "invoice"])
def test_case_requires_expected_and_actual_mappings(invalid: object) -> None:
    with pytest.raises(TypeError, match="expected and actual must be mappings"):
        evaluate_case({}, invalid, [])
    with pytest.raises(TypeError, match="expected and actual must be mappings"):
        evaluate_case(invalid, {}, [])


def test_case_propagates_unimplemented_evaluator(monkeypatch: pytest.MonkeyPatch) -> None:
    def unimplemented(*args: object, **kwargs: object) -> None:
        raise NotImplementedError("unsupported evaluator")

    monkeypatch.setattr(case_eval, "evaluate_field", unimplemented)
    with pytest.raises(NotImplementedError, match="unsupported evaluator"):
        evaluate_case({"number": "1"}, {"number": "1"}, [_field("number")])


def test_invoice_runs_all_fields_schema_and_rule_in_order() -> None:
    expected = {
        "invoice_number": "INV-1042",
        "vendor_name": "Northstar Supplies",
        "invoice_date": "2026-01-15",
        "currency": "USD",
        "subtotal": "1000.00",
        "tax_amount": "180.00",
        "total_amount": "1180.00",
    }
    actual = {**expected, "vendor_name": "  northstar supplies ", "invoice_date": "15 Jan 2026"}
    specs = [
        FieldSpec("invoice_number", EvaluatorType.EXACT, Severity.CRITICAL),
        FieldSpec(
            "vendor_name", EvaluatorType.NORMALIZED_STRING, Severity.HIGH, case_sensitive=False
        ),
        FieldSpec("invoice_date", EvaluatorType.DATE, Severity.HIGH),
        FieldSpec("currency", EvaluatorType.EXACT, Severity.HIGH),
        FieldSpec("subtotal", EvaluatorType.NUMERIC, Severity.HIGH),
        FieldSpec("tax_amount", EvaluatorType.NUMERIC, Severity.HIGH, required=False),
        FieldSpec("total_amount", EvaluatorType.NUMERIC, Severity.CRITICAL),
    ]
    rule = RuleSpec("subtotal_plus_tax_equals_total", Decimal("0.02"), Severity.HIGH)
    schema = {"type": "object", "required": list(expected)}

    def run(values: dict[str, object]) -> case_eval.CaseEvaluation:
        return evaluate_case(expected, values, specs, schema=schema, rules=[rule])

    clean = run(actual)
    assert clean == run(actual)
    assert clean.all_passed
    assert clean.passed_count == 9
    assert [item.field_path for item in clean.results] == [
        *expected,
        "$",
        "$rule:subtotal_plus_tax_equals_total",
    ]

    changed = run({**actual, "total_amount": "1185.00"})
    failed = [item for item in changed.results if not item.passed]
    assert [item.field_path for item in failed] == [
        "total_amount",
        "$rule:subtotal_plus_tax_equals_total",
    ]
    assert sum(item.severity is Severity.CRITICAL for item in failed) == 1
    assert changed.failed_count == 2
