"""Comparison service and persisted regression results (T31)."""

from dataclasses import asdict
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.llm import to_json_safe
from app.api.errors import APIError
from app.core.regression import (
    CaseStatus,
    Classification,
    ComparisonResult,
    ComparisonRow,
    RunCaseResult,
    RunStats,
    compare_runs,
)
from app.core.types import (
    EVALUATOR_VERSION,
    EvaluatorType,
    FailureReason,
    FieldResult,
    Severity,
    ValueState,
)
from app.models.records import (
    CaseResult,
    Comparison,
    DatasetCase,
    EvaluationRun,
    FieldEvaluation,
    Project,
    RegressionResult,
)
from app.services.projects import own_project

COMPARABLE_RUN_STATUSES = frozenset({"COMPLETED", "PARTIAL"})


def _build_run_case_map(
    db: Session, run_id: UUID, pinned_case_ids: list[UUID]
) -> dict[str, RunCaseResult]:
    case_rows = list(
        db.scalars(select(CaseResult).where(CaseResult.run_id == run_id))
    )
    by_case_id = {row.test_case_id: row for row in case_rows}
    succeeded_ids = [row.id for row in case_rows if row.status == "SUCCEEDED"]
    evals_by_case_result: dict[UUID, list[FieldEvaluation]] = {cid: [] for cid in succeeded_ids}
    if succeeded_ids:
        for fe in db.scalars(
            select(FieldEvaluation).where(FieldEvaluation.case_result_id.in_(succeeded_ids))
        ):
            evals_by_case_result[fe.case_result_id].append(fe)

    run_map: dict[str, RunCaseResult] = {}
    for test_case_id in pinned_case_ids:
        row = by_case_id.get(test_case_id)
        if row is None or row.status not in ("SUCCEEDED", "EXECUTION_ERROR"):
            # Missing or non-terminal placeholder is omitted so compare_runs emits MISSING_RESULT
            continue
        if row.status == "EXECUTION_ERROR":
            run_map[str(test_case_id)] = RunCaseResult(
                status=CaseStatus.EXECUTION_ERROR,
                fields={},
            )
            continue

        fields: dict[str, FieldResult] = {}
        for fe in evals_by_case_result.get(row.id, []):
            fields[fe.field_path] = FieldResult(
                field_path=fe.field_path,
                expected=fe.expected_value,
                actual=fe.actual_value,
                evaluator_type=EvaluatorType(fe.evaluator_type),
                passed=fe.passed,
                score=fe.score,
                failure_reason=FailureReason(fe.failure_reason) if fe.failure_reason else None,
                severity=Severity(fe.severity) if fe.severity else Severity.CRITICAL,
                actual_state=ValueState(fe.actual_state),
                detail=fe.detail,
            )
        run_map[str(test_case_id)] = RunCaseResult(
            status=CaseStatus.SUCCEEDED,
            fields=fields,
        )
    return run_map


def _serialize_summary(result: ComparisonResult) -> dict[str, object]:
    return {
        "case_count": len(result.case_ids),
        "baseline": asdict(result.baseline),
        "candidate": asdict(result.candidate),
        "counts": {kind.value: result.counts[kind] for kind in Classification},
        "regressions_by_severity": {
            sev.value: result.regressions_by_severity[sev] for sev in Severity
        },
        "candidate_schema_failures": result.candidate_schema_failures,
        "case_ids": list(result.case_ids),
    }


def _row_details_snapshot(row: ComparisonRow) -> dict[str, object]:
    return {
        "expected": to_json_safe(row.expected),
        "baseline_actual": to_json_safe(row.baseline_actual),
        "candidate_actual": to_json_safe(row.candidate_actual),
        "baseline_reason": row.baseline_reason.value if row.baseline_reason is not None else None,
        "candidate_reason": (
            row.candidate_reason.value if row.candidate_reason is not None else None
        ),
        "candidate_detail": row.candidate_detail,
    }


def reconstruct_comparison_result(
    comparison: Comparison, regression_rows: list[RegressionResult]
) -> ComparisonResult:
    """Reconstruct frozen M2 ComparisonResult losslessly from persisted DB snapshots."""
    summary = comparison.summary
    b_raw = summary["baseline"]
    c_raw = summary["candidate"]
    assert isinstance(b_raw, dict) and isinstance(c_raw, dict)

    baseline_stats = RunStats(
        cases_total=int(b_raw["cases_total"]),
        cases_succeeded=int(b_raw["cases_succeeded"]),
        cases_problem=int(b_raw["cases_problem"]),
        fields_total=int(b_raw["fields_total"]),
        fields_passed=int(b_raw["fields_passed"]),
    )
    candidate_stats = RunStats(
        cases_total=int(c_raw["cases_total"]),
        cases_succeeded=int(c_raw["cases_succeeded"]),
        cases_problem=int(c_raw["cases_problem"]),
        fields_total=int(c_raw["fields_total"]),
        fields_passed=int(c_raw["fields_passed"]),
    )
    counts_raw = summary["counts"]
    sev_raw = summary["regressions_by_severity"]
    assert isinstance(counts_raw, dict) and isinstance(sev_raw, dict)
    counts = {kind: int(counts_raw[kind.value]) for kind in Classification}
    regressions_by_severity = {sev: int(sev_raw[sev.value]) for sev in Severity}
    case_ids_raw = summary.get("case_ids", [])
    assert isinstance(case_ids_raw, list)

    sorted_rows = sorted(regression_rows, key=lambda r: (str(r.test_case_id), r.field_path))
    core_rows = tuple(
        ComparisonRow(
            case_id=str(r.test_case_id),
            field_path=r.field_path,
            classification=Classification(r.classification),
            severity=Severity(r.severity) if r.severity is not None else None,
            baseline_passed=r.baseline_passed,
            candidate_passed=r.candidate_passed,
            expected=r.details.get("expected"),
            baseline_actual=r.details.get("baseline_actual"),
            candidate_actual=r.details.get("candidate_actual"),
            baseline_reason=(
                FailureReason(str(r.details["baseline_reason"]))
                if r.details.get("baseline_reason") is not None
                else None
            ),
            candidate_reason=(
                FailureReason(str(r.details["candidate_reason"]))
                if r.details.get("candidate_reason") is not None
                else None
            ),
            candidate_detail=(
                str(r.details["candidate_detail"])
                if r.details.get("candidate_detail") is not None
                else None
            ),
            explanation=r.explanation,
        )
        for r in sorted_rows
    )
    return ComparisonResult(
        rows=core_rows,
        baseline=baseline_stats,
        candidate=candidate_stats,
        counts=counts,
        regressions_by_severity=regressions_by_severity,
        candidate_schema_failures=int(summary["candidate_schema_failures"]),  # type: ignore[arg-type]
        case_ids=tuple(str(cid) for cid in case_ids_raw),
    )


def create_comparison(
    db: Session,
    owner: UUID,
    project_id: UUID,
    *,
    baseline_run_id: UUID,
    candidate_run_id: UUID,
) -> tuple[Comparison, bool]:
    if baseline_run_id == candidate_run_id:
        raise APIError(
            422, "invalid_comparison", "Baseline and candidate runs must be distinct"
        )

    own_project(db, owner, project_id, writing=True)

    existing = db.scalar(
        select(Comparison).where(
            Comparison.project_id == project_id,
            Comparison.baseline_run_id == baseline_run_id,
            Comparison.candidate_run_id == candidate_run_id,
        )
    )
    if existing is not None:
        return existing, False

    baseline_run = db.scalar(
        select(EvaluationRun).where(
            EvaluationRun.id == baseline_run_id,
            EvaluationRun.project_id == project_id,
        )
    )
    candidate_run = db.scalar(
        select(EvaluationRun).where(
            EvaluationRun.id == candidate_run_id,
            EvaluationRun.project_id == project_id,
        )
    )
    if baseline_run is None or candidate_run is None:
        raise APIError(404, "not_found", "Evaluation run not found")

    if (
        baseline_run.status not in COMPARABLE_RUN_STATUSES
        or candidate_run.status not in COMPARABLE_RUN_STATUSES
    ):
        raise APIError(
            422,
            "run_not_comparable",
            "Only COMPLETED or PARTIAL runs can be compared",
        )

    if baseline_run.dataset_version_id != candidate_run.dataset_version_id:
        raise APIError(
            422,
            "dataset_mismatch",
            "Baseline and candidate runs must use the same dataset version",
        )

    pinned_case_ids = list(
        db.scalars(
            select(DatasetCase.test_case_id)
            .where(
                DatasetCase.dataset_version_id == baseline_run.dataset_version_id,
                DatasetCase.project_id == project_id,
            )
            .order_by(DatasetCase.test_case_id)
        )
    )
    baseline_map = _build_run_case_map(db, baseline_run.id, pinned_case_ids)
    candidate_map = _build_run_case_map(db, candidate_run.id, pinned_case_ids)
    core_result = compare_runs(baseline_map, candidate_map)

    comparison = Comparison(
        project_id=project_id,
        baseline_run_id=baseline_run.id,
        candidate_run_id=candidate_run.id,
        dataset_version_id=baseline_run.dataset_version_id,
        status="COMPLETED",
        evaluator_version=EVALUATOR_VERSION,
        summary=_serialize_summary(core_result),
    )
    db.add(comparison)
    db.flush()

    db.add_all(
        [
            RegressionResult(
                comparison_id=comparison.id,
                test_case_id=UUID(row.case_id),
                field_path=row.field_path,
                baseline_passed=row.baseline_passed,
                candidate_passed=row.candidate_passed,
                classification=row.classification.value,
                severity=row.severity.value if row.severity is not None else None,
                explanation=row.explanation,
                details=_row_details_snapshot(row),
            )
            for row in core_result.rows
        ]
    )
    db.commit()
    db.refresh(comparison)
    return comparison, True


def retrieve_comparison(db: Session, owner: UUID, comparison_id: UUID) -> Comparison:
    row = db.scalar(
        select(Comparison)
        .join(Project)
        .where(Comparison.id == comparison_id, Project.owner_id == owner)
    )
    if row is None:
        raise APIError(404, "not_found", "Comparison not found")
    return row


def list_regressions(
    db: Session,
    owner: UUID,
    comparison_id: UUID,
    *,
    limit: int,
    offset: int,
    severity: Severity | None = None,
    field: str | None = None,
    classification: Classification | None = None,
    test_case: UUID | None = None,
) -> tuple[list[RegressionResult], int]:
    retrieve_comparison(db, owner, comparison_id)
    criteria = [RegressionResult.comparison_id == comparison_id]
    if severity is not None:
        criteria.append(RegressionResult.severity == severity.value)
    if field is not None:
        criteria.append(RegressionResult.field_path == field)
    if classification is not None:
        criteria.append(RegressionResult.classification == classification.value)
    if test_case is not None:
        criteria.append(RegressionResult.test_case_id == test_case)

    rows = list(
        db.scalars(
            select(RegressionResult)
            .where(*criteria)
            .order_by(RegressionResult.test_case_id, RegressionResult.field_path)
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(
        select(func.count()).select_from(RegressionResult).where(*criteria)
    )
    return rows, total
