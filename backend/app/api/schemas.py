from datetime import datetime
from typing import Annotated, Generic, TypeVar
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints


def valid_database_text(value: str) -> str:
    value.encode("utf-8")
    if chr(0) in value:
        raise ValueError("Invalid text")
    return value


DBText = Annotated[str, AfterValidator(valid_database_text)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    AfterValidator(valid_database_text),
]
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
