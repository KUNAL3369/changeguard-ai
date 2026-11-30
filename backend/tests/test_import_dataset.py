import json
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.api.routes.datasets import SpecBody
from app.core.case_eval import evaluate_case
from app.models.records import DatasetCase, Document, ExpectedOutput
from sample_data.import_dataset import (
    FIELD_SPECS,
    ImportFailure,
    import_fixtures,
    main,
    read_fixtures,
)

FIXTURES = Path(__file__).resolve().parents[1] / "sample_data"


def test_full_public_import_and_immutable_versions(client, m3_headers, local_storage, db_session):
    owner, other = uuid4(), uuid4()
    headers, foreign = m3_headers(owner), m3_headers(other)
    fixtures = read_fixtures(FIXTURES)
    token = headers["Authorization"].split()[1]
    result = import_fixtures(client, fixtures, token)
    assert result["case_count"] == 25
    project, first = result["project_id"], result["dataset_id"]
    first_path = f"/api/v1/datasets/{first}"
    dataset = client.get(first_path, headers=headers).json()
    assert dataset["version_number"] == 1 and dataset["field_specs"] == FIELD_SPECS
    pinned = client.get(first_path + "/cases", headers=headers).json()
    assert len(pinned) == 25
    manifest = {fixture.name: fixture for fixture in fixtures}
    for row in pinned:
        expected = manifest[row["name"]]
        assert row["expected_json"] == expected.expected
        case = client.get(f"/api/v1/test-cases/{row['test_case_id']}", headers=headers).json()
        assert case["tags"] == expected.tags
        document = client.get(f"/api/v1/documents/{row['document_id']}", headers=headers).json()
        assert document["sha256"] == sha256(expected.pdf.read_bytes()).hexdigest()
        assert (
            client.get(f"/api/v1/documents/{row['document_id']}", headers=foreign).status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/test-cases/{row['test_case_id']}", headers=foreign).status_code
            == 404
        )
    assert len(list(local_storage.glob("*.pdf"))) == 25
    assert (
        len(db_session.scalars(select(Document).where(Document.project_id == UUID(project))).all())
        == 25
    )
    ids = db_session.execute(
        select(DatasetCase.expected_output_id, ExpectedOutput.version)
        .join(ExpectedOutput, DatasetCase.expected_output_id == ExpectedOutput.id)
        .where(DatasetCase.dataset_version_id == UUID(first))
    ).all()
    assert {str(row[0]) for row in ids} == {row["expected_output_id"] for row in pinned}
    assert {row[1] for row in ids} == {1}
    for path in (first_path, first_path + "/cases", f"/api/v1/projects/{project}"):
        assert client.get(path, headers=foreign).status_code == 404
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    old = pinned[0]
    candidate = {**old["expected_json"], "total_amount": "999999.00"}
    reply = client.put(
        f"/api/v1/test-cases/{old['test_case_id']}/expected",
        headers=headers,
        json={"expected": candidate},
    )
    assert reply.status_code == 201 and reply.json()["version"] == 2
    created = client.post(
        f"/api/v1/projects/{project}/datasets",
        headers=headers,
        json={
            "name": "Synthetic second baseline",
            "field_specs": FIELD_SPECS,
            "test_case_ids": [record["test_case_id"] for record in pinned],
        },
    )
    assert created.status_code == 201 and created.json()["version_number"] == 2
    assert client.get(first_path + "/cases", headers=headers).json() == pinned
    assert client.get(first_path, headers=headers).json()["field_specs"] == FIELD_SPECS
    revised = client.get(f"/api/v1/datasets/{created.json()['id']}/cases", headers=headers).json()
    updated = next(record for record in revised if record["test_case_id"] == old["test_case_id"])
    assert updated["expected_output_id"] != old["expected_output_id"]
    assert updated["expected_json"] == candidate
    specs = [SpecBody(**value).core_spec(name) for name, value in FIELD_SPECS.items()]
    assert evaluate_case(old["expected_json"], old["expected_json"], specs).all_passed
    assert not evaluate_case(old["expected_json"], updated["expected_json"], specs).all_passed


def test_import_failure_reports_status_without_secrets(capsys):
    def handler(request):
        assert request.url.path == "/api/v1/projects"
        return httpx.Response(401, json={"error": {"message": "fixture-secret-response"}})

    with httpx.Client(
        base_url="http://testserver", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(ImportFailure, match="HTTP 401") as error:
            import_fixtures(client, read_fixtures(FIXTURES), "fixture-secret-token")
    assert "fixture-secret" not in str(error.value)
    assert "fixture-secret" not in capsys.readouterr().out


def test_missing_token_and_outside_manifest(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CHANGEGUARD_TOKEN", raising=False)
    assert main([]) == 1
    assert "CHANGEGUARD_TOKEN" in capsys.readouterr().err
    monkeypatch.setenv("CHANGEGUARD_TOKEN", "fixture-secret-token")
    assert main(["--fixtures", str(tmp_path)]) == 1
    assert "fixture manifest" in capsys.readouterr().err
    data = json.loads((FIXTURES / "ground_truth.json").read_bytes())
    data["cases"][0]["file"] = str(FIXTURES / "pdfs/inv-001.pdf")
    (tmp_path / "ground_truth.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ImportFailure, match="fixture manifest"):
        read_fixtures(tmp_path)
