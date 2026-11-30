from datetime import datetime
from typing import Self
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field, StrictBool, StrictStr, model_validator

from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import DBText, Name, Page, RequestBody, ResultModel
from app.core.normalizers import parse_decimal
from app.core.types import DateOrder, EvaluatorType, FieldSpec, Severity
from app.services import datasets

router = APIRouter(tags=["datasets"])


class SpecBody(RequestBody):
    evaluator: EvaluatorType
    severity: Severity
    required: StrictBool = True
    case_sensitive: StrictBool | None = None
    tolerance: StrictStr | None = None
    date_order: DateOrder | None = None

    def core_spec(self, path: str) -> FieldSpec:
        path.encode("utf-8")
        if (
            not path
            or chr(0) in path
            or path.startswith("$")
            or "." in path
            or self.evaluator in (EvaluatorType.JSON_SCHEMA, EvaluatorType.CUSTOM_RULE)
        ):
            raise ValueError("Invalid field path or evaluator")
        options = {}
        for name, evaluator in (
            ("case_sensitive", EvaluatorType.NORMALIZED_STRING),
            ("tolerance", EvaluatorType.NUMERIC),
            ("date_order", EvaluatorType.DATE),
        ):
            if name in self.model_fields_set:
                value = getattr(self, name)
                if self.evaluator is not evaluator or value is None:
                    raise ValueError("Unsupported evaluator option")
                options[name] = parse_decimal(value) if name == "tolerance" else value
        return FieldSpec(path, self.evaluator, self.severity, required=self.required, **options)


class DatasetCreate(RequestBody):
    name: Name
    description: DBText | None = None
    test_case_ids: list[UUID] = Field(min_length=1)
    field_specs: dict[str, SpecBody] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_specs(self) -> Self:
        for path, spec in self.field_specs.items():
            spec.core_spec(path)
        return self


class DatasetResult(ResultModel):
    id: UUID
    version_number: int
    name: str
    description: str | None
    case_count: int
    field_specs: dict[str, object]
    created_at: datetime


class PinnedCase(ResultModel):
    test_case_id: UUID
    name: str
    document_id: UUID
    expected_output_id: UUID
    expected_json: dict[str, object]


@router.post("/projects/{project_id}/datasets", status_code=201, response_model=DatasetResult)
def create_dataset(project_id: UUID, body: DatasetCreate, user: AuthenticatedUser, db: Database):
    return datasets.create(
        db,
        user.id,
        project_id,
        body.name,
        body.description,
        body.test_case_ids,
        {
            path: spec.model_dump(mode="json", exclude_unset=True)
            for path, spec in body.field_specs.items()
        },
        {path: spec.core_spec(path) for path, spec in body.field_specs.items()},
    )


@router.get("/projects/{project_id}/datasets", response_model=Page[DatasetResult])
def list_datasets(
    project_id: UUID, user: AuthenticatedUser, db: Database, limit: Limit = 50, offset: Offset = 0
):
    items, total = datasets.list_owned(db, user.id, project_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/datasets/{dataset_id}", response_model=DatasetResult)
def get_dataset(dataset_id: UUID, user: AuthenticatedUser, db: Database):
    return datasets.retrieve(db, user.id, dataset_id)


@router.get("/datasets/{dataset_id}/cases", response_model=list[PinnedCase])
def get_cases(dataset_id: UUID, user: AuthenticatedUser, db: Database):
    return datasets.pinned_cases(db, user.id, dataset_id)
