from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


def create(client: TestClient, auth, owner, name: str = "Invoices") -> dict:
    reply = client.post(
        "/api/v1/projects",
        json={"name": name, "description": "Test invoices", "document_type": "invoice"},
        headers=auth(owner),
    )
    assert reply.status_code == 201, reply.text
    return reply.json()


def test_create_list_patch_archive_and_paginate(client: TestClient, m3_headers) -> None:
    owner, foreign = uuid4(), uuid4()
    first = create(client, m3_headers, owner, "  First ")
    second = create(client, m3_headers, owner, "Second")
    create(client, m3_headers, foreign)
    assert first["name"] == "First" and first["archived_at"] is None
    assert "owner_id" not in first
    headers = m3_headers(owner)
    path = f"/api/v1/projects/{first['id']}"
    page = client.get("/api/v1/projects?limit=1&offset=1", headers=headers).json()
    assert page == {"items": [second], "total": 2}
    assert client.get("/api/v1/projects?offset=9", headers=headers).json() == {
        "items": [],
        "total": 2,
    }
    patched = client.patch(path, json={"name": "Changed", "description": None}, headers=headers)
    assert patched.status_code == 200
    assert patched.json()["name"] == "Changed" and patched.json()["description"] is None

    archived = client.delete(path, headers=headers)
    assert archived.status_code == 204 and archived.content == b""
    assert client.get(path, headers=headers).json()["archived_at"] is not None
    assert client.get("/api/v1/projects", headers=headers).json() == {"items": [second], "total": 1}
    assert (
        client.get("/api/v1/projects?include_archived=true", headers=headers).json()["total"] == 2
    )
    assert client.delete(path, headers=headers).status_code == 404
    assert client.patch(path, json={"name": "Blocked"}, headers=headers).status_code == 404


def test_owner_scope_for_all_project_operations(client: TestClient, m3_headers) -> None:
    owner, attacker = uuid4(), uuid4()
    row = create(client, m3_headers, owner)
    path = f"/api/v1/projects/{row['id']}"
    for verb, kwargs in [("GET", {}), ("PATCH", {"json": {"name": "bad"}}), ("DELETE", {})]:
        missing = client.request(
            verb, f"/api/v1/projects/{uuid4()}", headers=m3_headers(attacker), **kwargs
        )
        denied = client.request(verb, path, headers=m3_headers(attacker), **kwargs)
        assert missing.status_code == denied.status_code == 404
        assert missing.json() == denied.json()
        assert client.request(verb, path, **kwargs).status_code == 401
    assert client.get(path, headers=m3_headers(owner)).json() == row
    assert client.get("/api/v1/projects", headers=m3_headers(attacker)).json() == {
        "items": [],
        "total": 0,
    }
    assert client.get("/api/v1/projects").status_code == 401
    assert (
        client.post(
            "/api/v1/projects", json={"name": "No auth", "document_type": "invoice"}
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"name": ""},
        {"name": " "},
        {"name": "x" * 121},
        {"owner_id": "private-field"},
        {"document_type": "unsupported"},
    ],
)
def test_bad_project_payload_returns_redacted_envelope(
    client: TestClient, m3_headers, payload
) -> None:
    reply = client.post(
        "/api/v1/projects",
        headers=m3_headers(uuid4()),
        json={"name": "Valid name", "document_type": "invoice", **payload},
    )
    assert reply.status_code == 422
    assert reply.json() == {
        "error": {"code": "validation_error", "message": "Invalid request", "details": {}}
    }
    assert "private-field" not in reply.text


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "offset=-1", "limit=abc"])
def test_invalid_pagination(client: TestClient, m3_headers, query: str) -> None:
    assert client.get(f"/api/v1/projects?{query}", headers=m3_headers(uuid4())).status_code == 422
