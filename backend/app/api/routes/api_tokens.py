from datetime import datetime
from uuid import UUID

from fastapi import APIRouter

from app.api.auth import JwtAuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.schemas import Name, Page, RequestBody, ResultModel
from app.services import api_tokens

router = APIRouter(tags=["api-tokens"])


class ApiTokenCreate(RequestBody):
    name: Name


class ApiTokenCreatedView(ResultModel):
    id: UUID
    name: str
    token: str
    created_at: datetime


class ApiTokenView(ResultModel):
    id: UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


@router.post("/api-tokens", status_code=201, response_model=ApiTokenCreatedView)
def create_api_token(body: ApiTokenCreate, user: JwtAuthenticatedUser, db: Database):
    row, raw_token = api_tokens.create_api_token(db, user.id, name=body.name)
    return ApiTokenCreatedView(
        id=row.id,
        name=row.name,
        token=raw_token,
        created_at=row.created_at,
    )


@router.get("/api-tokens", response_model=Page[ApiTokenView])
def list_api_tokens(
    user: JwtAuthenticatedUser,
    db: Database,
    limit: Limit = 50,
    offset: Offset = 0,
):
    items, total = api_tokens.list_api_tokens(db, user.id, limit, offset)
    return {"items": items, "total": total}


@router.delete("/api-tokens/{token_id}", status_code=204)
def revoke_api_token(token_id: UUID, user: JwtAuthenticatedUser, db: Database):
    api_tokens.revoke_api_token(db, user.id, token_id)
