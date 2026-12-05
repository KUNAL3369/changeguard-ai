from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.jwks import ALGORITHMS, SigningKeys
from app.api.dependencies import Database
from app.api.errors import APIError
from app.config import Settings, get_settings
from app.services.api_tokens import PAT_PREFIX, authenticate_pat

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class CurrentUser:
    id: UUID
    auth_method: Literal["jwt", "pat"] = "jwt"


@lru_cache(maxsize=8)
def signing_keys(issuer: str) -> SigningKeys:
    return SigningKeys(f"{issuer}/.well-known/jwks.json")


def verify_token(token: str, settings: Settings) -> CurrentUser:
    if len(token) > 8192:
        raise ValueError("Invalid token length")
    url = urlsplit(settings.supabase_url or "")
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError("Invalid Supabase configuration")
    issuer = f"https://{url.netloc}/auth/v1"
    if not settings.supabase_jwt_audience:
        raise ValueError("Missing JWT audience")

    header = jwt.get_unverified_header(token)
    algorithm = header.get("alg")
    if header.get("crit"):
        raise ValueError("Unsupported token header")
    if settings.supabase_auth_mode == "jwks" and algorithm in ALGORITHMS:
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid or len(kid) > 128:
            raise ValueError("Missing signing key identifier")
        key = signing_keys(issuer).get(kid)
        if key.algorithm_name != algorithm:
            raise ValueError("Incorrect signing algorithm")
        algorithms = ALGORITHMS
    elif settings.supabase_auth_mode == "hs256" and algorithm == "HS256":
        secret = settings.supabase_jwt_secret
        if secret is None or len(secret.get_secret_value().encode()) < 32:
            raise ValueError("Missing or invalid JWT secret")
        key = secret.get_secret_value()
        algorithms = ("HS256",)
    else:
        raise ValueError("Incorrect signing mode or algorithm")

    claims = jwt.decode(
        token,
        key,
        algorithms=algorithms,
        issuer=issuer,
        audience=settings.supabase_jwt_audience,
        options={"require": ["iss", "aud", "exp", "sub", "role"]},
    )
    if (
        claims["role"] != "authenticated"
        or type(claims["exp"]) is not int
        or ("nbf" in claims and type(claims["nbf"]) is not int)
    ):
        raise ValueError("Invalid identity claims")
    return CurrentUser(UUID(claims["sub"]))


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Database,
) -> CurrentUser:
    if credentials is not None:
        token = credentials.credentials
        if token.startswith(PAT_PREFIX):
            try:
                owner_id = authenticate_pat(db, token)
                return CurrentUser(owner_id, auth_method="pat")
            except (ValueError, SQLAlchemyError):
                raise APIError(401, "unauthenticated", "Valid authentication is required") from None
        try:
            return verify_token(token, settings)
        except (jwt.PyJWTError, httpx.HTTPError, ValueError, TypeError, OverflowError):
            pass
    raise APIError(401, "unauthenticated", "Valid authentication is required")


AuthenticatedUser = Annotated[CurrentUser, Depends(get_current_user)]


def require_jwt_user(user: AuthenticatedUser) -> CurrentUser:
    if user.auth_method != "jwt":
        raise APIError(
            403,
            "jwt_required",
            "Personal API tokens cannot manage API tokens",
        )
    return user


JwtAuthenticatedUser = Annotated[CurrentUser, Depends(require_jwt_user)]
