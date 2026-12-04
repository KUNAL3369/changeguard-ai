from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider
from app.adapters.storage import LocalStorage
from app.models.records import EvaluationRun
from app.worker.runner import WorkerRunner
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_workflows import create_workflow


def _make_session_factory(setup_test_database) -> tuple[sessionmaker[Session], object]:
    engine = create_engine(setup_test_database["test_db_url"], pool_pre_ping=True)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with factory() as db:
        db.execute(
            update(EvaluationRun)
            .where(EvaluationRun.status.in_(("PENDING", "RUNNING")))
            .values(status="CANCELLED")
        )
        db.commit()
    return factory, engine


def test_comparison_report_json_and_markdown_and_security(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner, foreign = uuid4(), uuid4()
        headers, foreign_headers = m3_headers(owner), m3_headers(foreign)
        p1, c1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [c1["id"]]).json()
        wf1 = create_workflow(client, headers, p1, name="Base WF").json()
        wf2 = create_workflow(client, headers, p1, name="Cand WF").json()
        storage = LocalStorage(local_storage, "x" * 32)

        def run_mock(wf_id: str, out: str) -> str:
            r_id = client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf_id},
            ).json()["id"]
            assert (
                WorkerRunner(
                    session_factory=session_factory,
                    storage=storage,
                    provider_factory=lambda _p, m: MockLLMProvider(
                        model_identifier=m, default_output=out
                    ),
                ).run_once()
                is True
            )
            return r_id

        r_base = run_mock(wf1["id"], '{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}')
        r_cand = run_mock(wf2["id"], '{"fields":{"total_amount":{"value":"9.99"},"tax_amount":{"value":null}}}')
        comp = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": r_base, "candidate_run_id": r_cand},
        ).json()

        rep_url = f"/api/v1/comparisons/{comp['id']}/report"
        # Missing release decision -> 409
        assert client.get(f"{rep_url}?format=json", headers=headers).status_code == 409
        assert client.get(f"{rep_url}?format=md", headers=headers).status_code == 409

        # Invalid format -> 422
        assert client.get(f"{rep_url}?format=html", headers=headers).status_code == 422

        # Apply policy -> FAIL
        pol = client.post(
            f"/api/v1/projects/{p1}/release-policies",
            headers=headers,
            json={
                "name": "Gate",
                "rules": [{"type": "no_critical_regression", "on_fail": "fail"}],
            },
        ).json()
        assert (
            client.post(
                f"/api/v1/comparisons/{comp['id']}/release-decision",
                headers=headers,
                json={"policy_id": pol["id"]},
            ).status_code
            == 201
        )

        # JSON report
        j1 = client.get(f"{rep_url}?format=json", headers=headers)
        j2 = client.get(f"{rep_url}?format=json", headers=headers)
        assert j1.status_code == 200
        assert j1.headers["content-type"].startswith("application/json")
        assert j1.json() == j2.json()
        body = j1.json()
        assert body["schema_version"] == 1
        assert body["decision"] == "FAIL"
        assert len(body["regressions"]) == 1
        assert body["regressions"][0]["field_path"] == "total_amount"
        assert "candidate_estimated_cost" not in body  # unknown cost omitted

        # Markdown report
        m1 = client.get(f"{rep_url}?format=md", headers=headers)
        m2 = client.get(f"{rep_url}?format=md", headers=headers)
        assert m1.status_code == 200
        assert m1.headers["content-type"] == "text/markdown; charset=utf-8"
        assert m1.text == m2.text
        assert "# ChangeGuard Release Report" in m1.text
        assert "**Decision: FAIL**" in m1.text
        assert "total_amount" in m1.text
        assert "download_ticket" not in m1.text

        # Auth & foreign 404
        assert client.get(f"{rep_url}?format=json").status_code == 401
        assert client.get(f"{rep_url}?format=json", headers=foreign_headers).status_code == 404
        assert client.get(f"{rep_url}?format=md", headers=foreign_headers).status_code == 404
    finally:
        engine.dispose()
