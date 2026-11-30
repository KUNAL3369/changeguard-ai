"""Compare deterministic evaluation results across two runs."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, localcontext
from enum import StrEnum

from app.core.case_checks import SCHEMA_FIELD_PATH
from app.core.types import FailureReason, FieldResult, Severity


class CaseStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    EXECUTION_ERROR = "EXECUTION_ERROR"


class Classification(StrEnum):
    IMPROVED = "IMPROVED"
    UNCHANGED_PASS = "UNCHANGED_PASS"
    UNCHANGED_FAIL = "UNCHANGED_FAIL"
    REGRESSION = "REGRESSION"
    EXECUTION_ERROR = "EXECUTION_ERROR"
    MISSING_RESULT = "MISSING_RESULT"


@dataclass(frozen=True, slots=True)
class RunCaseResult:
    status: CaseStatus
    fields: Mapping[str, FieldResult]


@dataclass(frozen=True, slots=True)
class ComparisonRow:
    case_id: str
    field_path: str
    classification: Classification
    severity: Severity | None
    baseline_passed: bool | None
    candidate_passed: bool | None
    expected: object | None
    baseline_actual: object | None
    candidate_actual: object | None
    baseline_reason: FailureReason | None
    candidate_reason: FailureReason | None
    candidate_detail: str | None
    explanation: str


@dataclass(frozen=True, slots=True)
class RunStats:
    cases_total: int
    cases_succeeded: int
    cases_problem: int
    fields_total: int
    fields_passed: int

    def pass_rate_meets(self, threshold: Decimal) -> bool:
        if self.fields_total == 0:
            return False
        total = Decimal(self.fields_total)
        precision = len(threshold.as_tuple().digits) + len(total.as_tuple().digits)
        with localcontext(Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX)):
            return Decimal(self.fields_passed) >= threshold * total


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    rows: tuple[ComparisonRow, ...]
    baseline: RunStats
    candidate: RunStats
    counts: Mapping[Classification, int]
    regressions_by_severity: Mapping[Severity, int]
    candidate_schema_failures: int
    case_ids: tuple[str, ...]


def classify_field(
    baseline: FieldResult | None,
    candidate: FieldResult | None,
    *,
    baseline_status: CaseStatus | None,
    candidate_status: CaseStatus | None,
) -> Classification:
    if (
        baseline_status is None
        or candidate_status is None
        or (baseline_status is CaseStatus.SUCCEEDED and baseline is None)
        or (candidate_status is CaseStatus.SUCCEEDED and candidate is None)
    ):
        return Classification.MISSING_RESULT
    if CaseStatus.EXECUTION_ERROR in (baseline_status, candidate_status):
        return Classification.EXECUTION_ERROR

    if baseline.passed:
        return Classification.UNCHANGED_PASS if candidate.passed else Classification.REGRESSION
    return Classification.IMPROVED if candidate.passed else Classification.UNCHANGED_FAIL


def _case_problem(
    case_id: str, baseline: RunCaseResult | None, candidate: RunCaseResult | None
) -> ComparisonRow:
    classification = (
        Classification.MISSING_RESULT
        if baseline is None or candidate is None
        else Classification.EXECUTION_ERROR
    )
    problems = []
    for name, case in (("baseline", baseline), ("candidate", candidate)):
        if case is None:
            problems.append(f"{name} is missing")
        elif case.status is CaseStatus.EXECUTION_ERROR:
            problems.append(f"{name} execution failed")
    return ComparisonRow(
        case_id=case_id,
        field_path="$case",
        classification=classification,
        severity=None,
        baseline_passed=None,
        candidate_passed=None,
        expected=None,
        baseline_actual=None,
        candidate_actual=None,
        baseline_reason=None,
        candidate_reason=None,
        candidate_detail=None,
        explanation="; ".join(problems),
    )


def _field_row(
    case_id: str, path: str, baseline: FieldResult | None, candidate: FieldResult | None
) -> ComparisonRow:
    classification = classify_field(
        baseline, candidate, baseline_status=CaseStatus.SUCCEEDED, candidate_status=CaseStatus.SUCCEEDED
    )
    result = candidate if candidate is not None else baseline

    def describe(side: str, field: FieldResult | None) -> str:
        if field is None:
            return f"{side} is missing"
        if field.passed:
            return f"{side} passed"
        return f"{side} failed ({field.failure_reason.value})"

    return ComparisonRow(
        case_id=case_id,
        field_path=path,
        classification=classification,
        severity=result.severity,
        baseline_passed=baseline.passed if baseline is not None else None,
        candidate_passed=candidate.passed if candidate is not None else None,
        expected=result.expected,
        baseline_actual=baseline.actual if baseline is not None else None,
        candidate_actual=candidate.actual if candidate is not None else None,
        baseline_reason=baseline.failure_reason if baseline is not None else None,
        candidate_reason=candidate.failure_reason if candidate is not None else None,
        candidate_detail=candidate.detail if candidate is not None else None,
        explanation=f"{describe('baseline', baseline)}, {describe('candidate', candidate)}",
    )


def _run_stats(run: Mapping[str, RunCaseResult], cases_total: int) -> RunStats:
    cases_succeeded = fields_total = fields_passed = 0
    for case in run.values():
        if case.status is CaseStatus.SUCCEEDED:
            cases_succeeded += 1
            fields_total += len(case.fields)
            fields_passed += sum(field.passed for field in case.fields.values())
    return RunStats(
        cases_total, cases_succeeded, cases_total - cases_succeeded, fields_total, fields_passed
    )


def compare_runs(
    baseline: Mapping[str, RunCaseResult], candidate: Mapping[str, RunCaseResult]
) -> ComparisonResult:
    case_ids = tuple(sorted(baseline.keys() | candidate.keys()))
    rows: list[ComparisonRow] = []
    counts = dict.fromkeys(Classification, 0)
    regressions_by_severity = dict.fromkeys(Severity, 0)
    candidate_schema_failures = 0
    for case_id in case_ids:
        old, new = baseline.get(case_id), candidate.get(case_id)
        if new is not None and new.status is CaseStatus.SUCCEEDED:
            schema = new.fields.get(SCHEMA_FIELD_PATH)
            if schema is not None and not schema.passed:
                candidate_schema_failures += 1

        if (
            old is None
            or new is None
            or CaseStatus.EXECUTION_ERROR in (old.status, new.status)
        ):
            row = _case_problem(case_id, old, new)
            rows.append(row)
            counts[row.classification] += 1
            continue

        for path in sorted(old.fields.keys() | new.fields.keys()):
            row = _field_row(case_id, path, old.fields.get(path), new.fields.get(path))
            rows.append(row)
            counts[row.classification] += 1
            if row.classification is Classification.REGRESSION and row.severity is not None:
                regressions_by_severity[row.severity] += 1

    return ComparisonResult(
        rows=tuple(rows),
        baseline=_run_stats(baseline, len(case_ids)),
        candidate=_run_stats(candidate, len(case_ids)),
        counts=counts,
        regressions_by_severity=regressions_by_severity,
        candidate_schema_failures=candidate_schema_failures,
        case_ids=case_ids,
    )
