import json
from datetime import datetime
from typing import Self
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field, field_validator, model_validator

from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import Name, Page, RequestBody, ResultModel
from app.services import cases

router = APIRouter(tags=["test cases"])


class ExpectedBody(RequestBody):
    expected: dict[str, object]

    @field_validator("expected")
    @classmethod
    def validate_json(cls, payload: dict[str, object]) -> dict[str, object]:
        if any(
            isinstance(payload.get(name), float)
            for name in ("subtotal", "tax_amount", "total_amount")
        ):
            raise ValueError("Money must use a JSON string or integer")
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            encoded.encode("utf-8")

            # PostgreSQL JSONB cannot store a NUL character even in escaped JSON.

            def has_nul(value: object) -> bool:
                if isinstance(value, str):
                    return chr(0) in value
                if isinstance(value, dict):
                    return any(has_nul(k) or has_nul(v) for k, v in value.items())
                if isinstance(value, list):
                    return any(has_nul(item) for item in value)
                return False

            if has_nul(payload):
                raise ValueError
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Invalid JSON values") from None
        return payload


class CaseCreate(ExpectedBody):
    name: Name
    document_id: UUID
    tags: list[Name] = Field(default_factory=list, max_length=100)


class CasePatch(RequestBody):
    name: Name | None = None
    tags: list[Name] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Patch needs at least one non-null field")
        return self


class ExpectedResult(ResultModel):
    version: int
    expected_json: dict[str, object]
    created_at: datetime


class CaseResult(ResultModel):
    id: UUID
    name: str
    document_id: UUID
    tags: list[str]
    current_expected: ExpectedResult
    created_at: datetime


@router.post("/projects/{project_id}/test-cases", status_code=201, response_model=CaseResult)
def create_case(project_id: UUID, body: CaseCreate, user: AuthenticatedUser, db: Database):
    return cases.create(
        db, user.id, project_id, body.document_id, body.name, body.tags, body.expected
    )


@router.get("/projects/{project_id}/test-cases", response_model=Page[CaseResult])
def list_cases(
    project_id: UUID, user: AuthenticatedUser, db: Database, limit: Limit = 50, offset: Offset = 0
):
    items, total = cases.list_cases(db, user.id, project_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/test-cases/{case_id}", response_model=CaseResult)
def get_case(case_id: UUID, user: AuthenticatedUser, db: Database):
    return cases.view(db, cases.own_case(db, user.id, case_id))


@router.patch("/test-cases/{case_id}", response_model=CaseResult)
def patch_case(case_id: UUID, body: CasePatch, user: AuthenticatedUser, db: Database):
    return cases.patch(db, user.id, case_id, body.model_dump(exclude_unset=True))


@router.put("/test-cases/{case_id}/expected", status_code=201, response_model=ExpectedResult)
def replace_expected(case_id: UUID, body: ExpectedBody, user: AuthenticatedUser, db: Database):
    return cases.append_expected(db, user.id, case_id, body.expected)
