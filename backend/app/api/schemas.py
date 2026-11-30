from datetime import datetime
from typing import Annotated, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
T = TypeVar("T")


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResultModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int


class ProjectResult(ResultModel):
    id: UUID
    name: str
    description: str | None
    document_type: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
