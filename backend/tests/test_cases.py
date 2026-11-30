from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.records import CaseRecord, ExpectedOutput
from tests.test_documents import upload
from tests.test_projects import create


def seed_case(client, auth, owner, expected=None):
    project = create(client, auth, owner)["id"]
    doc = upload(client, auth(owner), project)
    assert doc.status_code == 201, doc.text
    body = {
        "name": "Invoice",
        "document_id": doc.json()["id"],
        "tags": ["normal"],
        "expected": {"total_amount": "1.25", "tax_amount": None} if expected is None else expected,
    }
    response = client.post(f"/api/v1/projects/{project}/test-cases", json=body, headers=auth(owner))
    assert response.status_code == 201, response.text
    return project, response.json()


def test_versions_pagination_patches_and_archived_history(
    client, m3_headers, local_storage, db_session
):
    owner = uuid4()
    project, row = seed_case(client, m3_headers, owner)
    path = f"/api/v1/test-cases/{row['id']}"
    headers = m3_headers(owner)
    assert row["current_expected"]["version"] == 1
    assert row["current_expected"]["expected_json"] == {"total_amount": "1.25", "tax_amount": None}
    for version in (2, 3):
        response = client.put(
            path + "/expected", json={"expected": {"total_amount": str(version)}}, headers=headers
        )
        assert response.status_code == 201 and response.json()["version"] == version
    patch = client.patch(path, json={"name": "New name", "tags": ["hard"]}, headers=headers)
    assert patch.json()["document_id"] == row["document_id"]
    assert patch.json()["name"] == "New name"
    page = client.get(f"/api/v1/projects/{project}/test-cases?offset=1", headers=headers)
    assert page.json() == {"items": [], "total": 1}
    recorded = db_session.scalars(
        select(ExpectedOutput)
        .where(ExpectedOutput.test_case_id == UUID(row["id"]))
        .order_by(ExpectedOutput.version)
    ).all()
    assert [item.expected_json for item in recorded] == [
        {"total_amount": "1.25", "tax_amount": None},
        {"total_amount": "2"},
        {"total_amount": "3"},
    ]
    assert client.delete(f"/api/v1/projects/{project}", headers=headers).status_code == 204
    assert client.get(path, headers=headers).status_code == 200
    assert client.patch(path, json={"name": "Blocked"}, headers=headers).status_code == 404
    assert client.put(path + "/expected", json={"expected": {}}, headers=headers).status_code == 404


def test_case_ownership_every_route_and_foreign_document(client, m3_headers, local_storage):
    owner, other = uuid4(), uuid4()
    project, row = seed_case(client, m3_headers, owner)
    other_project = create(client, m3_headers, other)["id"]
    parent = f"/api/v1/projects/{project}/test-cases"
    item = f"/api/v1/test-cases/{row['id']}"
    body = {"document_id": row["document_id"], "name": "Foreign", "expected": {}}
    for verb, path, value in [
        ("GET", parent, None),
        ("POST", parent, body),
        ("GET", item, None),
        ("PATCH", item, {"name": "Private"}),
        ("PUT", item + "/expected", {"expected": {}}),
    ]:
        assert client.request(verb, path, json=value, headers=m3_headers(other)).status_code == 404
        assert client.request(verb, path, json=value).status_code == 401
    denied = client.post(
        f"/api/v1/projects/{other_project}/test-cases", json=body, headers=m3_headers(other)
    )
    assert denied.status_code == 404
    assert (
        client.patch(
            item, json={"document_id": str(uuid4())}, headers=m3_headers(owner)
        ).status_code
        == 422
    )


@pytest.mark.parametrize("bad", [[], None, {"subtotal": 1.5}, {"note": "\x00"}])
def test_expected_validation(client, m3_headers, local_storage, bad):
    owner = uuid4()
    _, row = seed_case(client, m3_headers, owner)
    path = f"/api/v1/test-cases/{row['id']}/expected"
    assert client.put(path, json={"expected": bad}, headers=m3_headers(owner)).status_code == 422


def test_concurrent_expected_updates_allocate_unique_versions(client, m3_headers, local_storage):
    owner = uuid4()
    _, row = seed_case(client, m3_headers, owner)
    path = f"/api/v1/test-cases/{row['id']}/expected"

    def run(value):
        return client.put(
            path, json={"expected": {"total_amount": str(value)}}, headers=m3_headers(owner)
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, (2, 3)))
    assert [response.status_code for response in results] == [201, 201]
    assert sorted(response.json()["version"] for response in results) == [2, 3]


def test_initial_expected_failure_rolls_back_case(
    client, m3_headers, local_storage, db_session, monkeypatch
):
    owner = uuid4()
    project = create(client, m3_headers, owner)["id"]
    doc = upload(client, m3_headers(owner), project).json()["id"]
    original = Session.commit

    def fail_expected(self):
        if any(isinstance(row, ExpectedOutput) for row in self.new):
            raise SQLAlchemyError("simulated commit failure")
        return original(self)

    monkeypatch.setattr(Session, "commit", fail_expected)
    response = client.post(
        f"/api/v1/projects/{project}/test-cases",
        headers=m3_headers(owner),
        json={"name": "Fails", "document_id": doc, "expected": {}},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "simulated commit failure" not in response.text
    assert (
        db_session.scalar(select(CaseRecord).where(CaseRecord.project_id == UUID(project))) is None
    )
