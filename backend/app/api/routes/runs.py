from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter
from pydantic import ConfigDict, PlainSerializer

from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import Page, RequestBody, ResultModel
from app.services import runs

router = APIRouter(tags=["evaluation-runs"])

DecimalText = Annotated[
    Decimal | None,
    PlainSerializer(lambda v: str(v) if v is not None else None, return_type=str | None),
]


class EvaluationRunCreate(RequestBody):
    dataset_version_id: UUID
    workflow_version_id: UUID


class EvaluationRunResult(ResultModel):
    id: UUID
    project_id: UUID
    dataset_version_id: UUID
    workflow_version_id: UUID
    status: str
    total_cases: int
    completed_cases: int
    failed_cases: int
    claimed_at: datetime | None
    heartbeat_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    total_latency_ms: int | None
    total_tokens: int | None
    estimated_cost: DecimalText
    error_summary: str | None
    evaluator_version: str
    app_version: str
    created_at: datetime


class FieldEvaluationView(ResultModel):
    id: UUID
    field_path: str
    expected_value: object | None
    actual_value: object | None
    actual_state: str
    evaluator_type: str
    passed: bool
    score: DecimalText
    severity: str | None
    failure_reason: str | None
    detail: str | None
    evidence: dict[str, object] | None
    evidence_verified: bool | None
    evaluator_version: str
    created_at: datetime


class CaseResultView(ResultModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: UUID
    run_id: UUID
    test_case_id: UUID
    status: str
    raw_output: object | None
    normalized_output: dict[str, object] | None
    execution_error: str | None
    attempts: int
    attempt_logs: list[dict[str, object]] | None
    schema_errors: list[str] | None
    evidence: dict[str, object] | None
    latency_ms: int | None
    token_usage: dict[str, int] | None
    estimated_cost: DecimalText
    provider_used: str | None
    model_used: str | None
    created_at: datetime
    field_evaluations: list[FieldEvaluationView] = []


@router.post(
    "/projects/{project_id}/evaluation-runs",
    status_code=202,
    response_model=EvaluationRunResult,
)
def create_evaluation_run(
    project_id: UUID, body: EvaluationRunCreate, user: AuthenticatedUser, db: Database
):
    return runs.create_run(
        db,
        user.id,
        project_id,
        dataset_version_id=body.dataset_version_id,
        workflow_version_id=body.workflow_version_id,
    )


@router.get("/projects/{project_id}/evaluation-runs", response_model=Page[EvaluationRunResult])
def list_evaluation_runs(
    project_id: UUID,
    user: AuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
):
    items, total = runs.list_runs(db, user.id, project_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/evaluation-runs/{run_id}", response_model=EvaluationRunResult)
def get_evaluation_run(run_id: UUID, user: AuthenticatedUser, db: Database):
    return runs.retrieve_run(db, user.id, run_id)


@router.get("/evaluation-runs/{run_id}/results", response_model=Page[CaseResultView])
def list_run_results(
    run_id: UUID,
    user: AuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
):
    items, total = runs.list_case_results(db, user.id, run_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/evaluation-runs/{run_id}/results/{result_id}", response_model=CaseResultView)
def get_run_result(run_id: UUID, result_id: UUID, user: AuthenticatedUser, db: Database):
    return runs.retrieve_case_result(db, user.id, run_id, result_id)
