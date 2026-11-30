from typing import Literal, Self
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import model_validator

from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import DBText, Name, Page, ProjectResult, RequestBody
from app.services import projects

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(RequestBody):
    name: Name
    description: DBText | None = None
    document_type: Literal["invoice"]


class ProjectPatch(RequestBody):
    name: Name | None = None
    description: DBText | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        if not self.model_fields_set or ("name" in self.model_fields_set and self.name is None):
            raise ValueError("Patch needs at least one field and a non-null name when supplied")
        return self


@router.post("", status_code=201, response_model=ProjectResult)
def create_project(body: ProjectCreate, user: AuthenticatedUser, db: Database):
    return projects.create(db, user.id, body.name, body.description, body.document_type)


@router.get("", response_model=Page[ProjectResult])
def list_projects(
    user: AuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
    include_archived: bool = False,
):
    items, total = projects.list_owned(
        db, user.id, limit, offset, include_archived=include_archived
    )
    return {"items": items, "total": total}


@router.get("/{project_id}", response_model=ProjectResult)
def get_project(project_id: UUID, user: AuthenticatedUser, db: Database):
    return projects.own_project(db, user.id, project_id)


@router.patch("/{project_id}", response_model=ProjectResult)
def patch_project(project_id: UUID, body: ProjectPatch, user: AuthenticatedUser, db: Database):
    return projects.update(db, user.id, project_id, body.model_dump(exclude_unset=True))


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: UUID, user: AuthenticatedUser, db: Database) -> Response:
    projects.archive(db, user.id, project_id)
    return Response(status_code=204)
