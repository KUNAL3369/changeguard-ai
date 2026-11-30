from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.models.records import CaseRecord, Document, ExpectedOutput, Project
from app.services.projects import own_project


def own_case(db: Session, owner: UUID, case_id: UUID, *, writing: bool = False) -> CaseRecord:
    query = (
        select(CaseRecord).join(Project).where(CaseRecord.id == case_id, Project.owner_id == owner)
    )
    row = db.scalar(query)
    if row is None:
        raise APIError(404, "not_found", "Test case not found")
    if writing:
        own_project(db, owner, row.project_id, writing=True)
        row = db.scalar(
            query.where(CaseRecord.archived_at.is_(None))
            .with_for_update(of=CaseRecord)
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise APIError(404, "not_found", "Test case not found")
    return row


def latest_expected(db: Session, case_id: UUID) -> ExpectedOutput | None:
    return db.scalar(
        select(ExpectedOutput)
        .where(ExpectedOutput.test_case_id == case_id)
        .order_by(ExpectedOutput.version.desc())
        .limit(1)
    )


def view(db: Session, row: CaseRecord):
    expected = latest_expected(db, row.id)
    if expected is None:
        raise APIError(409, "missing_expected", "Test case has no expected output")
    return {
        "id": row.id,
        "name": row.name,
        "document_id": row.document_id,
        "tags": row.tags,
        "current_expected": expected,
        "created_at": row.created_at,
    }


def create(
    db: Session,
    owner: UUID,
    project: UUID,
    document: UUID,
    name: str,
    tags: list[str],
    expected: dict[str, object],
):
    own_project(db, owner, project, writing=True)
    existing = db.scalar(
        select(Document.id).where(Document.id == document, Document.project_id == project)
    )
    if existing is None:
        raise APIError(404, "not_found", "Document not found")
    row = CaseRecord(project_id=project, document_id=document, name=name, tags=tags)
    db.add(row)
    db.flush()
    db.add(ExpectedOutput(test_case_id=row.id, version=1, expected_json=expected))
    db.commit()
    return view(db, row)


def list_cases(db: Session, owner: UUID, project: UUID, limit: int, offset: int):
    own_project(db, owner, project)
    query = select(CaseRecord).where(CaseRecord.project_id == project)
    rows = db.scalars(
        query.order_by(CaseRecord.created_at, CaseRecord.id).limit(limit).offset(offset)
    )
    return [view(db, row) for row in rows], db.scalar(
        select(func.count()).select_from(query.subquery())
    )


def patch(db: Session, owner: UUID, case_id: UUID, changes: dict[str, object]):
    row = own_case(db, owner, case_id, writing=True)
    if "name" in changes:
        row.name = changes["name"]
    if "tags" in changes:
        row.tags = changes["tags"]
    db.commit()
    return view(db, row)


def append_expected(
    db: Session, owner: UUID, case_id: UUID, expected: dict[str, object]
) -> ExpectedOutput:
    row = own_case(db, owner, case_id, writing=True)
    previous = latest_expected(db, row.id)
    new = ExpectedOutput(
        test_case_id=row.id,
        version=1 if previous is None else previous.version + 1,
        expected_json=expected,
    )
    db.add(new)
    db.commit()
    return new
