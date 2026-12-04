from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import APP_VERSION
from app.core.types import EVALUATOR_VERSION
from app.models.records import CaseResult, EvaluationRun
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_projects import create as create_project
from tests.test_workflows import create_workflow


def test_create_list_retrieve_runs_and_results(
    client, m3_headers, local_storage, db_session: Session
) -> None:
    owner, foreign = uuid4(), uuid4()
    headers, foreign_headers = m3_headers(owner), m3_headers(foreign)

    project_id, case_row = seed_case(client, m3_headers, owner)
    dataset = create_set(client, headers, project_id, [case_row["id"]]).json()
    wf = create_workflow(client, headers, project_id).json()

    create_url = f"/api/v1/projects/{project_id}/evaluation-runs"
    payload = {"dataset_version_id": dataset["id"], "workflow_version_id": wf["id"]}

    # 401 without auth
    assert client.post(create_url, json=payload).status_code == 401

    # 202 fast enqueue
    resp1 = client.post(create_url, headers=headers, json=payload)
    assert resp1.status_code == 202, resp1.text
    run1 = resp1.json()
    assert run1["status"] == "PENDING"
    assert run1["total_cases"] == 1
    assert run1["completed_cases"] == 0
    assert run1["failed_cases"] == 0
    assert run1["evaluator_version"] == EVALUATOR_VERSION
    assert run1["app_version"] == APP_VERSION
    assert run1["estimated_cost"] is None

    # Repeated POST creates a distinct run
    resp2 = client.post(create_url, headers=headers, json=payload)
    assert resp2.status_code == 202
    assert resp2.json()["id"] != run1["id"]

    # Mutating expected output & workflow baseline does not affect existing run
    assert (
        client.put(
            f"/api/v1/test-cases/{case_row['id']}/expected",
            headers=headers,
            json={"expected": {"total_amount": "55.00", "tax_amount": None}},
        ).status_code
        == 201
    )
    wf2 = create_workflow(client, headers, project_id, name="WF v2").json()
    assert (
        client.post(
            f"/api/v1/workflow-versions/{wf2['id']}/mark-baseline", headers=headers
        ).status_code
        == 200
    )

    fetched = client.get(f"/api/v1/evaluation-runs/{run1['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["dataset_version_id"] == dataset["id"]
    assert fetched.json()["workflow_version_id"] == wf["id"]

    # List runs with pagination
    listed = client.get(f"{create_url}?limit=1&offset=0", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert len(listed.json()["items"]) == 1

    # List and retrieve placeholder case results
    results_page = client.get(f"/api/v1/evaluation-runs/{run1['id']}/results", headers=headers)
    assert results_page.status_code == 200
    assert results_page.json()["total"] == 1
    cr = results_page.json()["items"][0]
    assert cr["status"] == "PENDING"
    assert cr["test_case_id"] == case_row["id"]

    single_cr = client.get(
        f"/api/v1/evaluation-runs/{run1['id']}/results/{cr['id']}", headers=headers
    )
    assert single_cr.status_code == 200
    assert single_cr.json() == cr

    # Foreign user gets 404 everywhere
    assert client.post(create_url, headers=foreign_headers, json=payload).status_code == 404
    assert client.get(create_url, headers=foreign_headers).status_code == 404
    assert (
        client.get(f"/api/v1/evaluation-runs/{run1['id']}", headers=foreign_headers).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/evaluation-runs/{run1['id']}/results", headers=foreign_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/evaluation-runs/{run1['id']}/results/{cr['id']}", headers=foreign_headers
        ).status_code
        == 404
    )

    # Cross-project dataset/workflow rejected with 404
    other_project = create_project(client, m3_headers, owner, "Other")["id"]
    other_wf = create_workflow(client, headers, other_project).json()
    assert (
        client.post(
            create_url,
            headers=headers,
            json={"dataset_version_id": dataset["id"], "workflow_version_id": other_wf["id"]},
        ).status_code
        == 404
    )

    # Archived project: reads allowed, writes 404
    assert client.delete(f"/api/v1/projects/{project_id}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/evaluation-runs/{run1['id']}", headers=headers).status_code == 200
    assert client.post(create_url, headers=headers, json=payload).status_code == 404


def test_run_creation_rolls_back_atomically_on_db_error(
    client, m3_headers, local_storage, db_session: Session, monkeypatch
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id, case_row = seed_case(client, m3_headers, owner)
    dataset = create_set(client, headers, project_id, [case_row["id"]]).json()
    wf = create_workflow(client, headers, project_id).json()

    original = Session.commit

    def fail_on_case_result_commit(self):
        if any(isinstance(obj, CaseResult) for obj in self.new):
            raise SQLAlchemyError("simulated run failure")
        return original(self)

    monkeypatch.setattr(Session, "commit", fail_on_case_result_commit)
    resp = client.post(
        f"/api/v1/projects/{project_id}/evaluation-runs",
        headers=headers,
        json={"dataset_version_id": dataset["id"], "workflow_version_id": wf["id"]},
    )
    assert resp.status_code == 503
    assert resp.json() == {
        "error": {
            "code": "database_unavailable",
            "message": "Database operation failed",
            "details": {},
        }
    }
    assert "simulated run failure" not in resp.text
    monkeypatch.undo()

    assert (
        db_session.scalar(
            select(EvaluationRun).where(EvaluationRun.project_id == UUID(project_id))
        )
        is None
    )
