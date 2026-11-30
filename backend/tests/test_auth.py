from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters import jwks
from app.api.auth import AuthenticatedUser, CurrentUser, get_current_user, signing_keys
from app.api.errors import install_error_handlers
from app.config import Settings, get_settings

PROJECT = "https://auth.example.test"
SECRET = "test-jwt-key-only".ljust(40, "x")
USER = uuid4()


def claims(**updates: object) -> dict[str, object]:
    return {
        "iss": f"{PROJECT}/auth/v1",
        "aud": "authenticated",
        "sub": str(USER),
        "role": "authenticated",
        "exp": int(datetime.now(UTC).timestamp()) + 120,
        **updates,
    }


def settings(mode: str = "hs256") -> Settings:
    return Settings(
        _env_file=None,
        POSTGRES_USER="test",
        POSTGRES_PASSWORD="test",
        POSTGRES_DB="test",
        SECRET_KEY="test",
        SUPABASE_AUTH_MODE=mode,
        SUPABASE_URL=PROJECT,
        SUPABASE_JWT_SECRET=SECRET,
    )


@pytest.fixture
def probe() -> Iterator[tuple[FastAPI, TestClient]]:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/api/v1/probe")
    def read(user: AuthenticatedUser) -> dict[str, UUID]:
        return {"id": user.id}

    app.dependency_overrides[get_settings] = settings
    signing_keys.cache_clear()
    try:
        with TestClient(app) as client:
            yield app, client
    finally:
        app.dependency_overrides.clear()
        signing_keys.cache_clear()


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_signed_user_or_uniform_401(probe: tuple[FastAPI, TestClient]) -> None:
    _, client = probe
    missing = client.get("/api/v1/probe")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert missing.json()["error"]["code"] == "unauthenticated"
    good = client.get("/api/v1/probe", headers=headers(jwt.encode(claims(), SECRET)))
    assert good.status_code == 200
    assert good.json() == {"id": str(USER)}


@pytest.mark.parametrize(
    "change",
    [
        {"iss": "https://foreign.example.test/auth/v1"},
        {"aud": "anon"},
        {"sub": "invalid"},
        {"role": "service_role"},
        {"role": "anon"},
        {"exp": 0},
        {"nbf": 4_000_000_000},
        {"exp": True},
    ],
)
def test_signed_invalid_claims(
    probe: tuple[FastAPI, TestClient], change: dict[str, object]
) -> None:
    _, client = probe
    token = jwt.encode(claims(**change), SECRET)
    response = client.get("/api/v1/probe", headers=headers(token))
    assert response.status_code == 401
    assert token not in response.text


@pytest.mark.parametrize("claim", ["iss", "aud", "sub", "role", "exp"])
def test_mandatory_claim(probe: tuple[FastAPI, TestClient], claim: str) -> None:
    _, client = probe
    payload = claims()
    del payload[claim]
    assert (
        client.get("/api/v1/probe", headers=headers(jwt.encode(payload, SECRET))).status_code == 401
    )


def test_malformed_wrong_signature_and_unsecured_token(probe: tuple[FastAPI, TestClient]) -> None:
    _, client = probe
    for token in ("invalid", jwt.encode(claims(), SECRET[::-1]), jwt.encode(claims(), "", "none")):
        assert client.get("/api/v1/probe", headers=headers(token)).status_code == 401


def test_fail_closed_configuration_and_scoped_override(probe: tuple[FastAPI, TestClient]) -> None:
    app, client = probe
    app.dependency_overrides[get_settings] = lambda: settings("")
    token = jwt.encode(claims(), SECRET)
    assert client.get("/api/v1/probe", headers=headers(token)).status_code == 401
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(USER)
    assert client.get("/api/v1/probe").json() == {"id": str(USER)}
    del app.dependency_overrides[get_current_user]
    assert client.get("/api/v1/probe").status_code == 401


@pytest.mark.parametrize("algorithm", ["RS256", "ES256"])
def test_asymmetric_rotation_and_fetch_failure(
    probe: tuple[FastAPI, TestClient], monkeypatch: pytest.MonkeyPatch, algorithm: str
) -> None:
    app, client = probe
    app.dependency_overrides[get_settings] = lambda: settings("jwks")
    if algorithm == "RS256":
        old = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        new = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    else:
        old = ec.generate_private_key(ec.SECP256R1())
        new = ec.generate_private_key(ec.SECP256R1())
    events: list[str] = []
    now = [1.0]

    def keys(request: httpx.Request) -> httpx.Response:
        events.append(str(request.url))
        if len(events) == 1:
            material = jwt.algorithms.get_default_algorithms()[algorithm].to_jwk(
                old.public_key(), as_dict=True
            )
            return httpx.Response(200, json={"keys": [{**material, "kid": "old"}]})
        if len(events) == 2:
            material = jwt.algorithms.get_default_algorithms()[algorithm].to_jwk(
                new.public_key(), as_dict=True
            )
            return httpx.Response(200, json={"keys": [{**material, "kid": "new"}]})
        return httpx.Response(503)

    factory = httpx.Client
    monkeypatch.setattr(
        jwks.httpx, "Client", lambda **kw: factory(transport=httpx.MockTransport(keys), **kw)
    )
    monkeypatch.setattr(jwks, "monotonic", lambda: now[0])
    first = jwt.encode(claims(), old, algorithm, {"kid": "old", "jku": "https://untrusted.test"})
    rotated = jwt.encode(claims(), new, algorithm, {"kid": "new"})
    assert client.get("/api/v1/probe", headers=headers(first)).status_code == 200
    assert client.get("/api/v1/probe", headers=headers(rotated)).status_code == 401
    now[0] += 11
    assert client.get("/api/v1/probe", headers=headers(rotated)).status_code == 200
    assert (
        client.get("/api/v1/probe", headers=headers(jwt.encode(claims(), SECRET))).status_code
        == 401
    )
    now[0] += 301
    assert client.get("/api/v1/probe", headers=headers(rotated)).status_code == 401
    assert events == [f"{PROJECT}/auth/v1/.well-known/jwks.json"] * 3
