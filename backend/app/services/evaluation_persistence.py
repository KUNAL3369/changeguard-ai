"""Persist deterministic M2 field and case-level evaluations for settled cases (T30)."""

from collections.abc import Mapping
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.adapters.llm import to_json_safe
from app.core.case_checks import SCHEMA_FIELD_PATH
from app.core.case_eval import evaluate_case
from app.core.normalizers import parse_decimal
from app.core.types import (
    EVALUATOR_VERSION,
    DateOrder,
    EvaluatorType,
    FailureReason,
    FieldSpec,
    Severity,
    ValueState,
)
from app.models.records import CaseResult, EvaluationRun, FieldEvaluation
from app.services.case_runner import CaseExecutionInput, CaseRunOutcome


def build_core_field_specs(raw_specs: Mapping[str, object]) -> tuple[FieldSpec, ...]:
    """Reconstruct pure-Python M2 FieldSpec tuples from persisted dataset field_specs JSON."""
    specs: list[FieldSpec] = []
    for path, raw in raw_specs.items():
        if not isinstance(raw, Mapping):
            raise ValueError(f"Invalid field spec for {path!r}")
        evaluator = EvaluatorType(str(raw["evaluator"]))
        severity = Severity(str(raw["severity"]))
        required = bool(raw.get("required", True))
        case_sensitive = bool(raw.get("case_sensitive", True))
        tolerance = (
            parse_decimal(raw["tolerance"]) if "tolerance" in raw and raw["tolerance"] is not None else Decimal("0")
        )
        date_order = (
            DateOrder(str(raw["date_order"]))
            if "date_order" in raw and raw["date_order"] is not None
            else None
        )
        specs.append(
            FieldSpec(
                field_path=path,
                evaluator_type=evaluator,
                severity=severity,
                required=required,
                case_sensitive=case_sensitive,
                tolerance=tolerance,
                date_order=date_order,
            )
        )
    return tuple(specs)


def persist_case_field_evaluations(
    db: Session,
    run: EvaluationRun,
    case_row: CaseResult,
    case_input: CaseExecutionInput,
    outcome: CaseRunOutcome,
) -> None:
    """Evaluate a SUCCEEDED case with M2 core and persist FieldEvaluation rows idempotently."""
    if outcome.status != "SUCCEEDED":
        return

    specs = build_core_field_specs(case_input.field_specs)
    actual_map = outcome.normalized_fields if outcome.parse_error is None and outcome.normalized_fields is not None else {}
    evaluation = evaluate_case(case_input.expected_json, actual_map, specs)

    rows_to_insert: list[dict[str, object]] = []
    for result in evaluation.results:
        ev = outcome.evidence.get(result.field_path)
        ev_json = (
            {"page": ev.page, "quote": ev.quote}
            if ev is not None and (ev.page is not None or ev.quote is not None)
            else None
        )
        ev_verified = ev.verified if ev is not None else None
        rows_to_insert.append(
            {
                "case_result_id": case_row.id,
                "field_path": result.field_path,
                "expected_value": to_json_safe(result.expected),
                "actual_value": to_json_safe(result.actual),
                "actual_state": result.actual_state.value,
                "evaluator_type": result.evaluator_type.value,
                "passed": result.passed,
                "score": result.score,
                "severity": result.severity.value if result.severity is not None else None,
                "failure_reason": (
                    result.failure_reason.value if result.failure_reason is not None else None
                ),
                "detail": result.detail,
                "evidence": ev_json,
                "evidence_verified": ev_verified,
                "evaluator_version": EVALUATOR_VERSION,
            }
        )

    # Record case-level JSON Schema ($) outcome deterministically
    schema_failed = outcome.parse_error is not None or bool(outcome.schema_errors)
    schema_detail: str | None = None
    if outcome.parse_error is not None:
        schema_detail = outcome.parse_error
    elif outcome.schema_errors:
        schema_detail = "; ".join(outcome.schema_errors)

    rows_to_insert.append(
        {
            "case_result_id": case_row.id,
            "field_path": SCHEMA_FIELD_PATH,
            "expected_value": None,
            "actual_value": None,
            "actual_state": ValueState.ABSENT.value,
            "evaluator_type": EvaluatorType.JSON_SCHEMA.value,
            "passed": not schema_failed,
            "score": None,
            "severity": Severity.CRITICAL.value,
            "failure_reason": FailureReason.SCHEMA_INVALID.value if schema_failed else None,
            "detail": schema_detail,
            "evidence": None,
            "evidence_verified": None,
            "evaluator_version": EVALUATOR_VERSION,
        }
    )

    if rows_to_insert:
        stmt = (
            pg_insert(FieldEvaluation)
            .values(rows_to_insert)
            .on_conflict_do_nothing(index_elements=["case_result_id", "field_path"])
        )
        db.execute(stmt)
        # Ensure session sees persisted rows if queried in same transaction
        db.scalars(
            select(FieldEvaluation).where(FieldEvaluation.case_result_id == case_row.id)
        ).all()
