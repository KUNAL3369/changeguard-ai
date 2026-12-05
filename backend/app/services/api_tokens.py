"""Hashed personal API token management and authentication (T35)."""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.models.records import ApiToken

PAT_PREFIX = "cg_pat_"
PAT_ENTROPY_BYTES = 32
MAX_ACTIVE_TOKENS_PER_OWNER = 50
LAST_USED_THROTTLE = timedelta(minutes=5)
_PAT_BODY_RE = re.compile(r"^[A-Za-z0-9_-]{32,120}$")


def hash_api_token(raw_token: str) -> str:
    """Return lowercase SHA-256 hex digest of an ASCII personal API token."""
    return hashlib.sha256(raw_token.encode("ascii")).hexdigest()


def is_valid_pat_format(raw_token: str) -> bool:
    """Validate prefix, ASCII encoding, and bounded URL-safe body."""
    if not raw_token.startswith(PAT_PREFIX) or not raw_token.isascii():
        return False
    body = raw_token[len(PAT_PREFIX) :]
    return _PAT_BODY_RE.match(body) is not None


def create_api_token(db: Session, owner_id: UUID, *, name: str) -> tuple[ApiToken, str]:
    """Issue a high-entropy PAT, persisting only its SHA-256 digest."""
    active_count = db.scalar(
        select(func.count())
        .select_from(ApiToken)
        .where(ApiToken.owner_id == owner_id, ApiToken.revoked_at.is_(None))
    )
    if active_count >= MAX_ACTIVE_TOKENS_PER_OWNER:
        raise APIError(
            422,
            "token_limit_exceeded",
            f"Maximum of {MAX_ACTIVE_TOKENS_PER_OWNER} active API tokens reached",
        )

    raw_token = f"{PAT_PREFIX}{secrets.token_urlsafe(PAT_ENTROPY_BYTES)}"
    digest = hash_api_token(raw_token)
    row = ApiToken(owner_id=owner_id, name=name, token_hash=digest)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, raw_token


def list_api_tokens(
    db: Session, owner_id: UUID, limit: int, offset: int
) -> tuple[list[ApiToken], int]:
    rows = list(
        db.scalars(
            select(ApiToken)
            .where(ApiToken.owner_id == owner_id)
            .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(
        select(func.count()).select_from(ApiToken).where(ApiToken.owner_id == owner_id)
    )
    return rows, total


def revoke_api_token(db: Session, owner_id: UUID, token_id: UUID) -> None:
    row = db.scalar(
        select(ApiToken)
        .where(ApiToken.id == token_id, ApiToken.owner_id == owner_id)
        .with_for_update()
    )
    if row is None:
        raise APIError(404, "not_found", "API token not found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        db.commit()


def authenticate_pat(db: Session, raw_token: str) -> UUID:
    """Authenticate an active PAT via SHA-256 digest lookup; raise ValueError on failure."""
    if not is_valid_pat_format(raw_token):
        raise ValueError("Malformed personal API token")
    digest = hash_api_token(raw_token)
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == digest))
    if row is None or not hmac.compare_digest(row.token_hash, digest):
        raise ValueError("Unknown personal API token")
    if row.revoked_at is not None:
        raise ValueError("Revoked personal API token")

    now = datetime.now(UTC)
    if row.last_used_at is None or (now - row.last_used_at) >= LAST_USED_THROTTLE:
        try:
            row.last_used_at = now
            db.commit()
        except SQLAlchemyError:
            # Best-effort usage tracking must never fail an authenticated request
            db.rollback()
    return row.owner_id
