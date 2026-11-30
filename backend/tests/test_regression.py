from decimal import Decimal, localcontext

import pytest

from app.core.regression import (
    CaseStatus,
    Classification,
    RunCaseResult,
    RunStats,
    classify_field,
    compare_runs,
)
from app.core.types import EvaluatorType, FailureReason, FieldResult, Severity

_SUCCEEDED = CaseStatus.SUCCEEDED
_ERROR = CaseStatus.EXECUTION_ERROR
_MISSING_RESULT = Classification.MISSING_RESULT
_EXECUTION_ERROR = Classification.EXECUTION_ERROR


def _field(
    passed: bool, *, path: str = "total_amount", severity: Severity = Severity.HIGH
) -> FieldResult:
    return FieldResult(
        field_path=path,
        evaluator_type=EvaluatorType.EXACT,
        expected="1200.00",
        actual="1200.00" if passed else "1230.00",
        passed=passed,
        failure_reason=None if passed else FailureReason.VALUE_MISMATCH,
        severity=severity,
        detail=None if passed else "comparison detail",
    )


@pytest.mark.parametrize(
    ("baseline", "candidate", "classification"),
    [
        (True, True, Classification.UNCHANGED_PASS),
        (True, False, Classification.REGRESSION),
        (False, True, Classification.IMPROVED),
        (False, False, Classification.UNCHANGED_FAIL),
    ],
)
def test_classify_field_pass_and_fail_precedence(
    baseline: bool, candidate: bool, classification: Classification
) -> None:
    assert classify_field(
        _field(baseline), _field(candidate), baseline_status=_SUCCEEDED, candidate_status=_SUCCEEDED
    ) is classification


@pytest.mark.parametrize(
    ("baseline", "candidate", "baseline_status", "candidate_status", "classification"),
    [
        (None, _field(True), None, _SUCCEEDED, _MISSING_RESULT),
        (None, None, None, _ERROR, _MISSING_RESULT),
        (None, None, _SUCCEEDED, _ERROR, _MISSING_RESULT),
        (None, None, _ERROR, _SUCCEEDED, _MISSING_RESULT),
        (_field(True), None, _SUCCEEDED, _ERROR, _EXECUTION_ERROR),
        (None, _field(True), _ERROR, _SUCCEEDED, _EXECUTION_ERROR),
    ],
)
def test_classify_field_problem_precedence(
    baseline: FieldResult | None,
    candidate: FieldResult | None,
    baseline_status: CaseStatus | None,
    candidate_status: CaseStatus | None,
    classification: Classification,
) -> None:
    assert classify_field(
        baseline, candidate, baseline_status=baseline_status, candidate_status=candidate_status
    ) is classification


@pytest.mark.parametrize(
    ("old_status", "new_status", "classification", "explanation"),
    [
        (_SUCCEEDED, _ERROR, _EXECUTION_ERROR, "candidate execution failed"),
        (_ERROR, _SUCCEEDED, _EXECUTION_ERROR, "baseline execution failed"),
        (_ERROR, _ERROR, _EXECUTION_ERROR, "baseline execution failed; candidate execution failed"),
        (None, _SUCCEEDED, _MISSING_RESULT, "baseline is missing"),
        (_SUCCEEDED, None, _MISSING_RESULT, "candidate is missing"),
        (None, _ERROR, _MISSING_RESULT, "baseline is missing; candidate execution failed"),
        (_ERROR, None, _MISSING_RESULT, "baseline execution failed; candidate is missing"),
    ],
)
def test_case_problems_compare_only_presence_and_status(
    old_status: CaseStatus | None,
    new_status: CaseStatus | None,
    classification: Classification,
    explanation: str,
) -> None:
    baseline = {"invoice": RunCaseResult(old_status, {})} if old_status is not None else {}
    candidate = {"invoice": RunCaseResult(new_status, {})} if new_status is not None else {}
    (row,) = compare_runs(baseline, candidate).rows

    assert row.case_id == "invoice"
    assert row.field_path == "$case"
    assert row.classification is classification
    assert row.explanation == explanation
    assert row.severity is None
    assert row.baseline_passed is row.candidate_passed is None
    assert row.expected is row.baseline_actual is row.candidate_actual is None
    assert row.baseline_reason is row.candidate_reason is row.candidate_detail is None


def test_succeeded_cases_with_one_missing_field_emit_only_field_row() -> None:
    good = _field(True)
    result = compare_runs(
        {"invoice": RunCaseResult(_SUCCEEDED, {"total_amount": good})},
        {"invoice": RunCaseResult(_SUCCEEDED, {})},
    )
    (row,) = result.rows

    assert row.field_path == "total_amount"
    assert row.classification is _MISSING_RESULT
    assert row.baseline_passed is True
    assert row.candidate_passed is None
    assert row.severity is good.severity
    assert "candidate is missing" in row.explanation
    assert result.candidate.cases_problem == 0


def test_run_comparison_deterministically_counts_own_cases_and_fields() -> None:
    baseline_fields = {
        "unchanged": _field(False, path="unchanged"),
        "total": _field(True, path="total"),
    }
    candidate_fields = {
        "total": _field(False, path="total", severity=Severity.CRITICAL),
        "unchanged": _field(False, path="unchanged"),
        "$": _field(False, path="$"),
    }
    baseline = {
        "z": RunCaseResult(_SUCCEEDED, baseline_fields),
        "a": RunCaseResult(_ERROR, {"$": _field(False, path="$")}),
    }
    candidate = {
        "z": RunCaseResult(_SUCCEEDED, candidate_fields),
        "b": RunCaseResult(_SUCCEEDED, {"$": _field(True, path="$")}),
    }
    result = compare_runs(baseline, candidate)
    reordered = compare_runs(
        dict(reversed(list(baseline.items()))),
        {
            "b": candidate["b"],
            "z": RunCaseResult(_SUCCEEDED, dict(reversed(list(candidate_fields.items())))),
        },
    )

    assert result == reordered
    assert result.case_ids == ("a", "b", "z")
    assert [(row.case_id, row.field_path) for row in result.rows] == [
        ("a", "$case"),
        ("b", "$case"),
        ("z", "$"),
        ("z", "total"),
        ("z", "unchanged"),
    ]
    assert result.baseline == RunStats(3, 1, 2, 2, 1)
    assert result.candidate == RunStats(3, 2, 1, 4, 1)
    assert result.candidate_schema_failures == 1
    assert result.counts == {
        Classification.IMPROVED: 0,
        Classification.UNCHANGED_PASS: 0,
        Classification.UNCHANGED_FAIL: 1,
        Classification.REGRESSION: 1,
        Classification.EXECUTION_ERROR: 0,
        Classification.MISSING_RESULT: 3,
    }
    assert result.regressions_by_severity == {
        Severity.CRITICAL: 1,
        Severity.HIGH: 0,
        Severity.MEDIUM: 0,
        Severity.LOW: 0,
    }
    regression = result.rows[-2]
    assert regression.severity is Severity.CRITICAL
    assert regression.candidate_detail == "comparison detail"
    assert regression.candidate_reason is FailureReason.VALUE_MISMATCH
    assert regression.baseline_reason is None
    assert all(row.explanation for row in result.rows)


def test_pass_rate_meets_threshold_exactly_and_rejects_zero_fields() -> None:
    threshold = Decimal("0.95")
    assert RunStats(1, 1, 0, 20, 19).pass_rate_meets(threshold)
    assert not RunStats(1, 1, 0, 20, 18).pass_rate_meets(threshold)
    assert not RunStats(0, 0, 0, 0, 0).pass_rate_meets(Decimal("0"))
    with localcontext(prec=1):
        assert not RunStats(1, 1, 0, 20, 19).pass_rate_meets(Decimal("0.950000000000000001"))
