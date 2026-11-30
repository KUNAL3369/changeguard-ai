from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.records import CaseRecord, DatasetCase, DatasetVersion, ExpectedOutput
from tests.test_cases import seed_case

AMOUNT = {"total_amount": {"evaluator": "numeric", "severity": "critical", "tolerance": "0.02"}}


def create_set(client, headers, project, case_ids, specs=None):
    return client.post(
        f"/api/v1/projects/{project}/datasets",
        headers=headers,
        json={
            "name": "Baseline",
            "test_case_ids": case_ids,
            "field_specs": AMOUNT if specs is None else specs,
        },
    )


def test_snapshots_and_scope_for_every_dataset_route(client, m3_headers, local_storage):
    owner, other = uuid4(), uuid4()
    project, row = seed_case(client, m3_headers, owner)
    case = row["id"]
    headers, foreign = m3_headers(owner), m3_headers(other)
    first = create_set(client, headers, project, [case])
    assert first.status_code == 201, first.text
    first = first.json()
    item = f"/api/v1/datasets/{first['id']}"
    pinned = client.get(item + "/cases", headers=headers).json()
    assert pinned[0]["expected_json"] == {"total_amount": "1.25", "tax_amount": None}
    assert (
        client.put(
            f"/api/v1/test-cases/{case}/expected",
            headers=headers,
            json={"expected": {"total_amount": "2.00", "tax_amount": None}},
        ).status_code
        == 201
    )
    options = {"total_amount": {"evaluator": "numeric", "severity": "high", "tolerance": "0"}}
    second = create_set(client, headers, project, [case], options)
    assert second.status_code == 201
    assert second.json()["version_number"] == 2
    assert client.get(item + "/cases", headers=headers).json() == pinned
    assert client.get(item, headers=headers).json()["field_specs"] == AMOUNT
    newest = client.get(f"/api/v1/datasets/{second.json()['id']}/cases", headers=headers).json()
    assert newest[0]["expected_output_id"] != pinned[0]["expected_output_id"]
    assert newest[0]["expected_json"]["total_amount"] == "2.00"
    parent = f"/api/v1/projects/{project}/datasets"
    assert client.get(parent + "?limit=1&offset=1", headers=headers).json() == {
        "items": [second.json()],
        "total": 2,
    }
    for path in (parent, item, item + "/cases"):
        assert client.get(path, headers=foreign).status_code == 404
        assert client.get(path).status_code == 401
    assert create_set(client, foreign, project, [case]).status_code == 404
    assert create_set(client, {}, project, [case]).status_code == 401
    assert client.delete(f"/api/v1/projects/{project}", headers=headers).status_code == 204
    assert create_set(client, headers, project, [case]).status_code == 404
    assert client.get(item + "/cases", headers=headers).status_code == 200


@pytest.mark.parametrize(
    "spec",
    [
        {"evaluator": "invalid", "severity": "critical"},
        {"evaluator": "numeric", "severity": "invalid"},
        {"evaluator": "numeric", "severity": "critical", "required": "true"},
        {"evaluator": "numeric", "severity": "critical", "tolerance": 0.02},
        {"evaluator": "numeric", "severity": "critical", "tolerance": "-1"},
        {"evaluator": "numeric", "severity": "critical", "tolerance": "NaN"},
        {"evaluator": "exact", "severity": "critical", "tolerance": "0"},
        {"evaluator": "date", "severity": "critical", "date_order": "bad"},
        {"evaluator": "json_schema", "severity": "critical"},
    ],
)
def test_strict_field_specs(client, m3_headers, local_storage, spec):
    owner = uuid4()
    project, row = seed_case(client, m3_headers, owner)
    assert (
        create_set(
            client, m3_headers(owner), project, [row["id"]], {"total_amount": spec}
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    "payload,specs",
    [
        ({"total_amount": None}, AMOUNT),
        ({"other": 1}, AMOUNT),
        ({"total_amount": "not money"}, AMOUNT),
        ({"date": "3 Apr 2026"}, {"date": {"evaluator": "date", "severity": "high"}}),
    ],
)
def test_invalid_expected_values(client, m3_headers, local_storage, payload, specs):
    owner = uuid4()
    project, row = seed_case(client, m3_headers, owner, payload)
    assert create_set(client, m3_headers(owner), project, [row["id"]], specs).status_code == 422


def test_case_selection_checks_and_database_pin_constraints(
    client, m3_headers, local_storage, db_session
):
    owner = uuid4()
    project, row = seed_case(client, m3_headers, owner)
    other_project, other = seed_case(client, m3_headers, owner)
    headers = m3_headers(owner)
    assert create_set(client, headers, project, []).status_code == 422
    assert create_set(client, headers, project, [row["id"]] * 2).status_code == 422
    assert create_set(client, headers, project, [other["id"]]).status_code == 404
    assert create_set(client, headers, project, [str(uuid4())]).status_code == 404
    dataset = create_set(client, headers, project, [row["id"]]).json()
    foreign_dataset = create_set(client, headers, other_project, [other["id"]]).json()
    foreign = db_session.scalar(
        select(ExpectedOutput).where(ExpectedOutput.test_case_id == UUID(other["id"]))
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            DatasetCase(
                dataset_version_id=UUID(dataset["id"]),
                project_id=UUID(project),
                test_case_id=UUID(other["id"]),
                expected_output_id=foreign.id,
            )
        )
        db_session.flush()
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            DatasetCase(
                dataset_version_id=UUID(foreign_dataset["id"]),
                project_id=UUID(other_project),
                test_case_id=UUID(row["id"]),
                expected_output_id=foreign.id,
            )
        )
        db_session.flush()
    case = db_session.get(CaseRecord, UUID(row["id"]))
    missing = CaseRecord(
        project_id=case.project_id, document_id=case.document_id, name="Orphan expectation", tags=[]
    )
    db_session.add(missing)
    db_session.flush()
    identifier = str(missing.id)
    db_session.commit()
    assert create_set(client, headers, project, [identifier]).status_code == 422


def test_optional_null_and_concurrent_dataset_versions(client, m3_headers, local_storage):
    owner = uuid4()
    project, row = seed_case(client, m3_headers, owner)
    headers = m3_headers(owner)
    specs = {
        **AMOUNT,
        "tax_amount": {"evaluator": "numeric", "severity": "high", "required": False},
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        versions = list(
            pool.map(lambda _: create_set(client, headers, project, [row["id"]], specs), range(2))
        )
    assert [reply.status_code for reply in versions] == [201, 201]
    assert sorted(reply.json()["version_number"] for reply in versions) == [1, 2]


def test_failed_pin_commit_rolls_back_dataset(
    client, m3_headers, local_storage, db_session, monkeypatch
):
    owner = uuid4()
    project, row = seed_case(client, m3_headers, owner)
    original = Session.commit

    def fail(self):
        if any(isinstance(resource, DatasetCase) for resource in self.new):
            raise SQLAlchemyError("simulated pin failure")
        return original(self)

    monkeypatch.setattr(Session, "commit", fail)
    response = create_set(client, m3_headers(owner), project, [row["id"]])
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "simulated pin failure" not in response.text
    assert (
        db_session.scalar(select(DatasetVersion).where(DatasetVersion.project_id == UUID(project)))
        is None
    )
