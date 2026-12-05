from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import Page, RequestBody, ResultModel, valid_database_text
from app.core.regression import Classification
from app.core.types import Severity
from app.services import comparisons, reports

router = APIRouter(tags=["comparisons"])


class ComparisonCreate(RequestBody):
    baseline_run_id: UUID
    candidate_run_id: UUID


class ComparisonView(ResultModel):
    id: UUID
    project_id: UUID
    baseline_run_id: UUID
    candidate_run_id: UUID
    dataset_version_id: UUID
    status: str
    evaluator_version: str
    summary: dict[str, object]
    created_at: datetime


class RegressionResultView(ResultModel):
    id: UUID
    comparison_id: UUID
    test_case_id: UUID
    field_path: str
    baseline_passed: bool | None
    candidate_passed: bool | None
    classification: str
    severity: str | None
    explanation: str
    details: dict[str, object]
    created_at: datetime


@router.post("/projects/{project_id}/comparisons", response_model=ComparisonView)
def create_comparison(
    project_id: UUID,
    body: ComparisonCreate,
    user: AuthenticatedUser,
    db: Database,
    response: Response,
):
    comparison, created = comparisons.create_comparison(
        db,
        user.id,
        project_id,
        baseline_run_id=body.baseline_run_id,
        candidate_run_id=body.candidate_run_id,
    )
    response.status_code = 201 if created else 200
    return comparison


@router.get("/comparisons/{comparison_id}", response_model=ComparisonView)
def get_comparison(comparison_id: UUID, user: AuthenticatedUser, db: Database):
    return comparisons.retrieve_comparison(db, user.id, comparison_id)


@router.get("/comparisons/{comparison_id}/regressions", response_model=Page[RegressionResultView])
def list_comparison_regressions(
    comparison_id: UUID,
    user: AuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
    severity: Severity | None = None,
    field: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    classification: Classification | None = None,
    test_case: UUID | None = None,
):
    if field is not None:
        valid_database_text(field)
    items, total = comparisons.list_regressions(
        db,
        user.id,
        comparison_id,
        limit=limit,
        offset=offset,
        severity=severity,
        field=field,
        classification=classification,
        test_case=test_case,
    )
    return {"items": items, "total": total}


@router.get("/comparisons/{comparison_id}/report")
def get_comparison_report(
    comparison_id: UUID,
    user: AuthenticatedUser,
    db: Database,
    format: Literal["md", "json"] = "json",
):
    rendered = reports.render_comparison_report(
        db, user.id, comparison_id, report_format=format
    )
    if format == "md":
        assert isinstance(rendered, str)
        return Response(content=rendered, media_type="text/markdown; charset=utf-8")
    assert isinstance(rendered, dict)
    return JSONResponse(content=rendered, media_type="application/json")
