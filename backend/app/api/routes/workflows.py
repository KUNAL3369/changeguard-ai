import math
import re
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter
from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
    model_validator,
)

from app.adapters.llm import ProviderConfigError, validate_recording_path
from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import DBText, Name, Page, RequestBody, ResultModel, valid_database_text
from app.services import workflows

router = APIRouter(tags=["workflow-versions"])

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")


def valid_identifier(value: str) -> str:
    valid_database_text(value)
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def valid_prompt_template(value: str) -> str:
    valid_database_text(value)
    if not value.strip():
        raise ValueError("Prompt template cannot be empty")
    return value


def valid_finite_number(value: int | float) -> int | float:
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("Number must be finite")
    return value


ProviderIdentifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    AfterValidator(valid_identifier),
]
ModelIdentifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    AfterValidator(valid_identifier),
]
PromptTemplate = Annotated[
    str,
    StringConstraints(min_length=1, max_length=50000),
    AfterValidator(valid_prompt_template),
]
SchemaObject = Annotated[dict[str, object], AfterValidator(workflows.validate_extraction_schema)]


class WorkflowConfigBody(RequestBody):
    temperature: Annotated[StrictInt | StrictFloat, AfterValidator(valid_finite_number)] | None = (
        Field(default=None, ge=0, le=2)
    )
    max_output_tokens: StrictInt | None = Field(default=None, ge=1, le=1_000_000)
    timeout_seconds: (
        Annotated[StrictInt | StrictFloat, AfterValidator(valid_finite_number)] | None
    ) = Field(default=None, gt=0, le=600)
    max_retries: StrictInt | None = Field(default=None, ge=0, le=5)
    recording: StrictStr | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> Self:
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError("Configuration values cannot be null")
        return self


class WorkflowVersionCreate(RequestBody):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    name: Name
    provider: ProviderIdentifier
    model_identifier: ModelIdentifier
    prompt_template: PromptTemplate
    extraction_schema: SchemaObject
    config: WorkflowConfigBody
    notes: DBText | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def validate_provider_scoped_config(self) -> Self:
        if "recording" in self.config.model_fields_set:
            if self.provider != "replay":
                raise ValueError("recording is only permitted for replay provider")
            try:
                validate_recording_path(self.config.recording)
            except ProviderConfigError as exc:
                raise ValueError(str(exc)) from None
        return self


class WorkflowVersionResult(ResultModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: UUID
    project_id: UUID
    version_number: int
    name: str
    provider: str
    model_identifier: str
    prompt_template: str
    prompt_hash: str
    extraction_schema: dict[str, object]
    config: dict[str, object]
    notes: str | None
    is_baseline: bool
    created_at: datetime


@router.post(
    "/projects/{project_id}/workflow-versions",
    status_code=201,
    response_model=WorkflowVersionResult,
)
def create_workflow_version(
    project_id: UUID, body: WorkflowVersionCreate, user: AuthenticatedUser, db: Database
):
    return workflows.create(
        db,
        user.id,
        project_id,
        name=body.name,
        provider=body.provider,
        model_identifier=body.model_identifier,
        prompt_template=body.prompt_template,
        extraction_schema=body.extraction_schema,
        config=body.config.model_dump(exclude_unset=True),
        notes=body.notes,
    )


@router.get("/projects/{project_id}/workflow-versions", response_model=Page[WorkflowVersionResult])
def list_workflow_versions(
    project_id: UUID,
    user: AuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
):
    items, total = workflows.list_owned(db, user.id, project_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/workflow-versions/{workflow_version_id}", response_model=WorkflowVersionResult)
def get_workflow_version(workflow_version_id: UUID, user: AuthenticatedUser, db: Database):
    return workflows.retrieve(db, user.id, workflow_version_id)


@router.post(
    "/workflow-versions/{workflow_version_id}/mark-baseline",
    response_model=WorkflowVersionResult,
)
def mark_workflow_baseline(workflow_version_id: UUID, user: AuthenticatedUser, db: Database):
    return workflows.mark_baseline(db, user.id, workflow_version_id)
