from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.models.records import Project


def own_project(db: Session, owner: UUID, project_id: UUID, *, writing: bool = False) -> Project:
    query = select(Project).where(Project.id == project_id, Project.owner_id == owner)
    if writing:
        query = query.where(Project.archived_at.is_(None)).with_for_update()
    row = db.scalar(query)
    if row is None:
        raise APIError(404, "not_found", "Project not found")
    return row


def create(
    db: Session, owner: UUID, name: str, description: str | None, document_type: str
) -> Project:
    row = Project(owner_id=owner, name=name, description=description, document_type=document_type)
    db.add(row)
    db.commit()
    return row


def list_owned(
    db: Session, owner: UUID, limit: int, offset: int, *, include_archived: bool
) -> tuple[list[Project], int]:
    criteria = [Project.owner_id == owner]
    if not include_archived:
        criteria.append(Project.archived_at.is_(None))
    rows = list(
        db.scalars(
            select(Project)
            .where(*criteria)
            .order_by(Project.created_at, Project.id)
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(select(func.count()).select_from(Project).where(*criteria))
    return rows, total


def update(db: Session, owner: UUID, project_id: UUID, changes: dict[str, object]) -> Project:
    row = own_project(db, owner, project_id, writing=True)
    if "name" in changes:
        row.name = changes["name"]
    if "description" in changes:
        row.description = changes["description"]
    row.updated_at = datetime.now(UTC)
    db.commit()
    return row


def archive(db: Session, owner: UUID, project_id: UUID) -> None:
    row = own_project(db, owner, project_id, writing=True)
    row.archived_at = row.updated_at = datetime.now(UTC)
    db.commit()
