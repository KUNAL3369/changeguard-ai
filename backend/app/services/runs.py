"""Service layer for asynchronous evaluation run creation and result queries (T28)."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.config import APP_VERSION
from app.core.types import EVALUATOR_VERSION
from app.models.records import (
    CaseResult,
    DatasetCase,
    DatasetVersion,
    EvaluationRun,
    FieldEvaluation,
    Project,
    WorkflowVersion,
)
from app.services.projects import own_project
from app.services.workflows import validate_extraction_schema, validate_workflow_config


def create_run(
    db: Session,
    owner: UUID,
    project_id: UUID,
    *,
    dataset_version_id: UUID,
    workflow_version_id: UUID,
) -> EvaluationRun:
    own_project(db, owner, project_id, writing=True)

    dataset = db.scalar(
        select(DatasetVersion).where(
            DatasetVersion.id == dataset_version_id,
            DatasetVersion.project_id == project_id,
        )
    )
    if dataset is None:
        raise APIError(404, "not_found", "Dataset version not found")

    workflow = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.id == workflow_version_id,
            WorkflowVersion.project_id == project_id,
        )
    )
    if workflow is None:
        raise APIError(404, "not_found", "Workflow version not found")

    try:
        validate_extraction_schema(workflow.extraction_schema)
        validate_workflow_config(workflow.config, provider=workflow.provider)
    except ValueError:
        raise APIError(
            422, "invalid_workflow_config", "Workflow configuration is unsafe or invalid"
        ) from None

    pinned_case_ids = list(
        db.scalars(
            select(DatasetCase.test_case_id)
            .where(
                DatasetCase.dataset_version_id == dataset_version_id,
                DatasetCase.project_id == project_id,
            )
            .order_by(DatasetCase.test_case_id)
        )
    )
    if not pinned_case_ids:
        raise APIError(422, "invalid_dataset", "Dataset version contains no pinned test cases")

    run = EvaluationRun(
        project_id=project_id,
        dataset_version_id=dataset_version_id,
        workflow_version_id=workflow_version_id,
        status="PENDING",
        total_cases=len(pinned_case_ids),
        completed_cases=0,
        failed_cases=0,
        evaluator_version=EVALUATOR_VERSION,
        app_version=APP_VERSION,
    )
    db.add(run)
    db.flush()

    db.add_all(
        [
            CaseResult(
                run_id=run.id,
                test_case_id=case_id,
                status="PENDING",
                attempts=0,
            )
            for case_id in pinned_case_ids
        ]
    )
    db.commit()
    db.refresh(run)
    return run


def list_runs(
    db: Session, owner: UUID, project_id: UUID, limit: int, offset: int
) -> tuple[list[EvaluationRun], int]:
    own_project(db, owner, project_id)
    rows = list(
        db.scalars(
            select(EvaluationRun)
            .where(EvaluationRun.project_id == project_id)
            .order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(
        select(func.count())
        .select_from(EvaluationRun)
        .where(EvaluationRun.project_id == project_id)
    )
    return rows, total


def retrieve_run(db: Session, owner: UUID, run_id: UUID) -> EvaluationRun:
    row = db.scalar(
        select(EvaluationRun)
        .join(Project)
        .where(EvaluationRun.id == run_id, Project.owner_id == owner)
    )
    if row is None:
        raise APIError(404, "not_found", "Evaluation run not found")
    return row


def _attach_field_evaluations(
    db: Session, case_rows: list[CaseResult]
) -> list[dict[str, object]]:
    if not case_rows:
        return []
    case_ids = [row.id for row in case_rows]
    eval_rows = list(
        db.scalars(
            select(FieldEvaluation)
            .where(FieldEvaluation.case_result_id.in_(case_ids))
            .order_by(FieldEvaluation.created_at, FieldEvaluation.id)
        )
    )
    by_case: dict[UUID, list[FieldEvaluation]] = {cid: [] for cid in case_ids}
    for ev in eval_rows:
        by_case[ev.case_result_id].append(ev)
    return [
        {
            "id": row.id,
            "run_id": row.run_id,
            "test_case_id": row.test_case_id,
            "status": row.status,
            "raw_output": row.raw_output,
            "normalized_output": row.normalized_output,
            "execution_error": row.execution_error,
            "attempts": row.attempts,
            "attempt_logs": row.attempt_logs,
            "schema_errors": row.schema_errors,
            "evidence": row.evidence,
            "latency_ms": row.latency_ms,
            "token_usage": row.token_usage,
            "estimated_cost": row.estimated_cost,
            "provider_used": row.provider_used,
            "model_used": row.model_used,
            "created_at": row.created_at,
            "field_evaluations": by_case[row.id],
        }
        for row in case_rows
    ]


def list_case_results(
    db: Session, owner: UUID, run_id: UUID, limit: int, offset: int
) -> tuple[list[dict[str, object]], int]:
    retrieve_run(db, owner, run_id)
    rows = list(
        db.scalars(
            select(CaseResult)
            .where(CaseResult.run_id == run_id)
            .order_by(CaseResult.created_at, CaseResult.id)
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(
        select(func.count()).select_from(CaseResult).where(CaseResult.run_id == run_id)
    )
    return _attach_field_evaluations(db, rows), total


def retrieve_case_result(
    db: Session, owner: UUID, run_id: UUID, result_id: UUID
) -> dict[str, object]:
    row = db.scalar(
        select(CaseResult)
        .join(EvaluationRun, CaseResult.run_id == EvaluationRun.id)
        .join(Project, EvaluationRun.project_id == Project.id)
        .where(
            CaseResult.id == result_id,
            CaseResult.run_id == run_id,
            Project.owner_id == owner,
        )
    )
    if row is None:
        raise APIError(404, "not_found", "Case result not found")
    return _attach_field_evaluations(db, [row])[0]
