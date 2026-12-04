from datetime import datetime
from typing import Self
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import Field, StrictBool, StrictStr, model_validator

from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import Name, Page, RequestBody, ResultModel
from app.core.policy import OnFail, RuleType
from app.services import policies

router = APIRouter(tags=["release-policies"])


class PolicyRuleBody(RequestBody):
    type: RuleType
    on_fail: OnFail
    value: StrictStr | None = None

    @model_validator(mode="after")
    def validate_rule_shape(self) -> Self:
        is_rate = self.type in (RuleType.MIN_PASS_RATE, RuleType.MAX_EXECUTION_ERROR_RATE)
        if is_rate and self.value is None:
            raise ValueError("Rate rule requires a string threshold value")
        if not is_rate and "value" in self.model_fields_set:
            raise ValueError("Non-rate rule does not accept a value")
        return self


class ReleasePolicyCreate(RequestBody):
    name: Name
    rules: list[PolicyRuleBody] = Field(default_factory=list, max_length=50)
    enabled: StrictBool = True


class ReleasePolicyView(ResultModel):
    id: UUID
    project_id: UUID
    name: str
    rules: dict[str, object]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class ReleaseDecisionCreate(RequestBody):
    policy_id: UUID


class ReleaseDecisionView(ResultModel):
    id: UUID
    comparison_id: UUID
    policy_id: UUID
    policy_snapshot: dict[str, object]
    decision: str
    reasons: list[dict[str, object]]
    created_at: datetime


@router.post("/projects/{project_id}/release-policies", status_code=201, response_model=ReleasePolicyView)
def create_release_policy(
    project_id: UUID, body: ReleasePolicyCreate, user: AuthenticatedUser, db: Database
):
    return policies.create_policy(
        db,
        user.id,
        project_id,
        name=body.name,
        raw_rules=[r.model_dump(exclude_none=True) for r in body.rules],
        enabled=body.enabled,
    )


@router.get("/projects/{project_id}/release-policies", response_model=Page[ReleasePolicyView])
def list_release_policies(
    project_id: UUID,
    user: AuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
):
    items, total = policies.list_policies(db, user.id, project_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/release-policies/{policy_id}", response_model=ReleasePolicyView)
def get_release_policy(policy_id: UUID, user: AuthenticatedUser, db: Database):
    return policies.retrieve_policy(db, user.id, policy_id)


@router.post("/comparisons/{comparison_id}/release-decision", response_model=ReleaseDecisionView)
def create_release_decision(
    comparison_id: UUID,
    body: ReleaseDecisionCreate,
    user: AuthenticatedUser,
    db: Database,
    response: Response,
):
    decision, created = policies.apply_release_decision(
        db, user.id, comparison_id, policy_id=body.policy_id
    )
    response.status_code = 201 if created else 200
    return decision


@router.get("/comparisons/{comparison_id}/release-decision", response_model=ReleaseDecisionView)
def get_release_decision(comparison_id: UUID, user: AuthenticatedUser, db: Database):
    return policies.retrieve_release_decision(db, user.id, comparison_id)
