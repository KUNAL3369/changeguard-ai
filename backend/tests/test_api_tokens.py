"""T35 tests for hashed personal API tokens and CLI authentication."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app.api.auth import CurrentUser, get_current_user
from app.api.errors import APIError
from app.config import Settings, get_settings
from app.db.session import get_db
from app.logging_config import SecretRedactingFilter
from app.main import app
from app.models.records import ApiToken
from app.services.api_tokens import (
    MAX_ACTIVE_TOKENS_PER_OWNER,
    PAT_PREFIX,
    authenticate_pat,
    create_api_token,
    hash_api_token,
    revoke_api_token,
)


def _make_session_factory(setup_test_database):
    engine = create_engine(setup_test_database["test_db_url"], pool_pre_ping=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, factory


def test_api_token_schema_lifecycle_redaction_and_owner_isolation(
    setup_test_database, caplog
) -> None:
    engine, SessionLocal = _make_session_factory(setup_test_database)
    inspector = inspect(engine)
    cols = {c["name"] for c in inspector.get_columns("api_tokens")}
    assert {
        "id",
        "owner_id",
        "name",
        "token_hash",
        "created_at",
        "last_used_at",
        "revoked_at",
    }.issubset(cols)
    uniques = {u["name"] for u in inspector.get_unique_constraints("api_tokens")}
    assert "uq_api_tokens_token_hash" in uniques
    indexes = {i["name"] for i in inspector.get_indexes("api_tokens")}
    assert "ix_api_tokens_owner_id" in indexes

    owner_a = uuid4()
    owner_b = uuid4()
    active_user = {"user": CurrentUser(owner_a)}

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = lambda: active_user["user"]
    try:
        client = TestClient(app)

        # Create two tokens and verify high entropy & distinctness
        r1 = client.post("/api/v1/api-tokens", json={"name": "ci-runner-1"})
        assert r1.status_code == 201, r1.text
        d1 = r1.json()
        raw_token_1 = d1["token"]
        assert raw_token_1.startswith(PAT_PREFIX)
        assert len(raw_token_1) >= len(PAT_PREFIX) + 43

        r2 = client.post("/api/v1/api-tokens", json={"name": "ci-runner-2"})
        assert r2.status_code == 201
        raw_token_2 = r2.json()["token"]
        assert raw_token_2 != raw_token_1

        # DB stores only SHA-256 hex digest, never plaintext
        with SessionLocal() as db:
            row = db.get(ApiToken, d1["id"])
            assert row is not None
            assert row.token_hash == hash_api_token(raw_token_1)
            assert raw_token_1 not in row.token_hash

        # List returns metadata only, never raw token or hash
        listed = client.get("/api/v1/api-tokens")
        assert listed.status_code == 200
        body = listed.json()
        assert body["total"] >= 2
        assert raw_token_1 not in listed.text
        assert hash_api_token(raw_token_1) not in listed.text
        assert set(body["items"][0].keys()) == {
            "id",
            "name",
            "created_at",
            "last_used_at",
            "revoked_at",
        }

        # Owner B cannot see or revoke Owner A's token (404)
        active_user["user"] = CurrentUser(owner_b)
        b_list = client.get("/api/v1/api-tokens")
        assert b_list.status_code == 200
        assert all(item["id"] != d1["id"] for item in b_list.json()["items"])
        assert client.delete(f"/api/v1/api-tokens/{d1['id']}").status_code == 404

        # Logging filter redacts cg_pat_ tokens
        redactor = SecretRedactingFilter()
        rec = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg=f"Authorization: Bearer {raw_token_1}",
            args=(),
            exc_info=None,
        )
        redactor.filter(rec)
        assert raw_token_1 not in rec.msg
        assert f"{PAT_PREFIX}***REDACTED***" in rec.msg
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_pat_authentication_revocation_scoping_and_no_fallback(setup_test_database) -> None:
    engine, SessionLocal = _make_session_factory(setup_test_database)
    owner_a = uuid4()
    owner_b = uuid4()

    with SessionLocal() as db:
        tok_a_row, raw_a = create_api_token(db, owner_a, name="pat-a")
        _, raw_b = create_api_token(db, owner_b, name="pat-b")

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    # Fail-closed unconfigured Supabase settings: PAT still works without Supabase creds!
    fail_closed_settings = Settings(
        supabase_auth_mode="hs256",
        supabase_url=None,
        supabase_jwt_secret=SecretStr("x" * 32),
        supabase_jwt_audience="authenticated",
    )
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: fail_closed_settings
    try:
        client = TestClient(app)

        # PAT cannot mint, list, or revoke PATs (403 jwt_required)
        hdr_a = {"Authorization": f"Bearer {raw_a}"}
        assert client.post("/api/v1/api-tokens", json={"name": "nested"}, headers=hdr_a).status_code == 403
        assert client.get("/api/v1/api-tokens", headers=hdr_a).status_code == 403
        assert client.delete(f"/api/v1/api-tokens/{tok_a_row.id}", headers=hdr_a).status_code == 403

        # PAT authorizes normal project routes + preserves owner isolation and archived rules
        proj = client.post(
            "/api/v1/projects",
            json={"name": "PAT Project", "document_type": "invoice"},
            headers=hdr_a,
        )
        assert proj.status_code == 201, proj.text
        proj_id = proj.json()["id"]

        # Owner B PAT gets 404 on Owner A project
        hdr_b = {"Authorization": f"Bearer {raw_b}"}
        assert client.get(f"/api/v1/projects/{proj_id}", headers=hdr_b).status_code == 404

        # Archived project writes remain rejected (404)
        assert client.delete(f"/api/v1/projects/{proj_id}", headers=hdr_a).status_code == 204
        assert (
            client.post(
                f"/api/v1/projects/{proj_id}/release-policies",
                json={"name": "p", "rules": []},
                headers=hdr_a,
            ).status_code
            == 404
        )

        # Malformed, truncated, oversized, unknown PATs -> 401 (never echoes token)
        bad_tokens = [
            f"{PAT_PREFIX}short",
            f"{PAT_PREFIX}{'a' * 200}",
            f"{PAT_PREFIX}bad$chars!" + "a" * 32,
            f"{PAT_PREFIX}unknown_" + "b" * 35,
            "not_a_pat_or_jwt",
        ]
        for bad in bad_tokens:
            resp = client.get("/api/v1/projects", headers={"Authorization": f"Bearer {bad}"})
            assert resp.status_code == 401
            assert bad not in resp.text

        with SessionLocal() as db:
            try:
                authenticate_pat(db, f"{PAT_PREFIX}nonascii_\u00e9" + "a" * 32)
                raise AssertionError("Expected ValueError for non-ASCII PAT")
            except ValueError:
                pass

        # Best-effort last_used_at failure must not break valid authentication
        with SessionLocal() as db:
            row = db.get(ApiToken, tok_a_row.id)
            assert row is not None
            row.last_used_at = datetime.now(UTC) - timedelta(minutes=10)
            db.commit()
        with patch("app.services.api_tokens.Session.commit", side_effect=SQLAlchemyError("db busy")):
            ok = client.get("/api/v1/projects", headers=hdr_a)
            assert ok.status_code == 200

        # Immediate revocation + idempotency
        with SessionLocal() as db:
            revoke_api_token(db, owner_a, tok_a_row.id)
            revoke_api_token(db, owner_a, tok_a_row.id)  # idempotent
        assert client.get("/api/v1/projects", headers=hdr_a).status_code == 401
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_api_token_concurrency_and_quota(setup_test_database) -> None:
    engine, SessionLocal = _make_session_factory(setup_test_database)
    owner = uuid4()

    def _create(idx: int) -> str:
        with SessionLocal() as db:
            _, raw = create_api_token(db, owner, name=f"concurrent-{idx}")
            return raw

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            tokens = list(pool.map(_create, range(4)))
        assert len(set(tokens)) == 4

        with SessionLocal() as db:
            for i in range(MAX_ACTIVE_TOKENS_PER_OWNER - 4):
                create_api_token(db, owner, name=f"fill-{i}")

            # Next creation hits quota 422
            try:
                create_api_token(db, owner, name="over-quota")
                raise AssertionError("Expected token_limit_exceeded")
            except APIError as exc:
                assert exc.status == 422
    finally:
        engine.dispose()
