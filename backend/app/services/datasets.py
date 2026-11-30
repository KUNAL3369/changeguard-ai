from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.core.normalizers import parse_date, parse_decimal
from app.core.types import EvaluatorType, FieldSpec
from app.models.records import CaseRecord, DatasetCase, DatasetVersion, ExpectedOutput, Project
from app.services.projects import own_project


def validate_expected(values: dict[str, object], specs: dict[str, FieldSpec]) -> None:
    for path, spec in specs.items():
        if path not in values or (spec.required and values[path] is None):
            raise APIError(422, "invalid_expected", "A selected case lacks an expected field value")
        value = values[path]
        if value is None:
            continue
        try:
            if spec.evaluator_type is EvaluatorType.NUMERIC:
                parse_decimal(value)
            if spec.evaluator_type is EvaluatorType.DATE and (
                not isinstance(value, str) or parse_date(value, date_order=None) != value
            ):
                raise ValueError
        except (ValueError, TypeError):
            raise APIError(
                422, "invalid_expected", "A selected case has an invalid expected value"
            ) from None


def create(
    db: Session,
    owner: UUID,
    project: UUID,
    name: str,
    description: str | None,
    case_ids: list[UUID],
    field_specs: dict[str, object],
    specs: dict[str, FieldSpec],
):
    own_project(db, owner, project, writing=True)
    if not case_ids or len(set(case_ids)) != len(case_ids):
        raise APIError(422, "invalid_cases", "Select one or more distinct test cases")
    cases = db.scalars(
        select(CaseRecord)
        .where(CaseRecord.project_id == project, CaseRecord.id.in_(case_ids))
        .order_by(CaseRecord.id)
        .with_for_update()
    ).all()
    if len(cases) != len(case_ids):
        raise APIError(404, "not_found", "A selected test case was not found")
    if any(row.archived_at is not None for row in cases):
        raise APIError(422, "invalid_cases", "Archived cases cannot be pinned")

    latest = db.scalars(
        select(ExpectedOutput)
        .where(ExpectedOutput.test_case_id.in_(case_ids))
        .distinct(ExpectedOutput.test_case_id)
        .order_by(ExpectedOutput.test_case_id, ExpectedOutput.version.desc())
    ).all()
    if len(latest) != len(case_ids):
        raise APIError(422, "invalid_expected", "A selected case has no expected output")
    for expected in latest:
        validate_expected(expected.expected_json, specs)
    version = db.scalar(
        select(func.max(DatasetVersion.version_number)).where(DatasetVersion.project_id == project)
    )
    row = DatasetVersion(
        project_id=project,
        version_number=(version or 0) + 1,
        name=name,
        description=description,
        field_specs=field_specs,
        created_by=owner,
    )
    db.add(row)
    db.flush()
    db.add_all(
        [
            DatasetCase(
                dataset_version_id=row.id,
                test_case_id=expected.test_case_id,
                expected_output_id=expected.id,
                project_id=project,
            )
            for expected in latest
        ]
    )
    db.commit()
    return view(row, len(case_ids))


def view(row: DatasetVersion, count: int):
    return {
        "id": row.id,
        "version_number": row.version_number,
        "name": row.name,
        "description": row.description,
        "case_count": count,
        "field_specs": row.field_specs,
        "created_at": row.created_at,
    }


def owned(db: Session, owner: UUID, identifier: UUID) -> DatasetVersion:
    row = db.scalar(
        select(DatasetVersion)
        .join(Project)
        .where(DatasetVersion.id == identifier, Project.owner_id == owner)
    )
    if row is None:
        raise APIError(404, "not_found", "Dataset not found")
    return row


def retrieve(db: Session, owner: UUID, identifier: UUID):
    row = owned(db, owner, identifier)
    count = db.scalar(
        select(func.count())
        .select_from(DatasetCase)
        .where(DatasetCase.dataset_version_id == row.id)
    )
    return view(row, count)


def list_owned(db: Session, owner: UUID, project: UUID, limit: int, offset: int):
    own_project(db, owner, project)
    count = (
        select(func.count())
        .where(DatasetCase.dataset_version_id == DatasetVersion.id)
        .scalar_subquery()
    )
    query = select(DatasetVersion, count).where(DatasetVersion.project_id == project)
    rows = db.execute(
        query.order_by(DatasetVersion.version_number, DatasetVersion.id).limit(limit).offset(offset)
    )
    total = db.scalar(
        select(func.count()).select_from(DatasetVersion).where(DatasetVersion.project_id == project)
    )
    return [view(row, size) for row, size in rows], total


def pinned_cases(db: Session, owner: UUID, identifier: UUID):
    owned(db, owner, identifier)
    rows = db.execute(
        select(CaseRecord, ExpectedOutput)
        .select_from(DatasetCase)
        .join(CaseRecord, DatasetCase.test_case_id == CaseRecord.id)
        .join(ExpectedOutput, DatasetCase.expected_output_id == ExpectedOutput.id)
        .where(DatasetCase.dataset_version_id == identifier)
        .order_by(CaseRecord.id)
    )
    return [
        {
            "test_case_id": case.id,
            "name": case.name,
            "document_id": case.document_id,
            "expected_output_id": expected.id,
            "expected_json": expected.expected_json,
        }
        for case, expected in rows
    ]
