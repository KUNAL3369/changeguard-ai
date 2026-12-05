from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider
from app.adapters.storage import LocalStorage
from app.core.regression import compare_runs
from app.models.records import CaseResult, Comparison, EvaluationRun, RegressionResult
from app.services.comparisons import _build_run_case_map, reconstruct_comparison_result
from app.worker.runner import WorkerRunner
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_documents import upload
from tests.test_projects import create as create_project
from tests.test_workflows import create_workflow


def _make_session_factory(setup_test_database) -> tuple[sessionmaker[Session], object]:
    engine = create_engine(
        setup_test_database["test_db_url"],
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
    )
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with factory() as db:
        db.execute(
            update(EvaluationRun)
            .where(EvaluationRun.status.in_(("PENDING", "RUNNING")))
            .values(status="CANCELLED")
        )
        db.commit()
    return factory, engine


def _run_with_mock(
    client,
    headers,
    project_id: str,
    dataset_id: str,
    workflow_id: str,
    session_factory: sessionmaker[Session],
    storage: LocalStorage,
    outputs_by_sha: dict[str, str] | None = None,
    scripted: list[object] | None = None,
) -> UUID:
    resp = client.post(
        f"/api/v1/projects/{project_id}/evaluation-runs",
        headers=headers,
        json={"dataset_version_id": dataset_id, "workflow_version_id": workflow_id},
    )
    assert resp.status_code == 202, resp.text
    run_id = UUID(resp.json()["id"])
    worker = WorkerRunner(
        session_factory=session_factory,
        storage=storage,
        provider_factory=lambda _p, m: MockLLMProvider(
            model_identifier=m,
            outputs_by_sha=outputs_by_sha,
            scripted_responses=scripted,
        ),
    )
    assert worker.run_once() is True
    return run_id


def test_comparisons_all_classifications_snapshot_fidelity_and_filters(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner, foreign = uuid4(), uuid4()
        headers, foreign_headers = m3_headers(owner), m3_headers(foreign)

        p1 = create_project(client, m3_headers, owner, "Compare Project")["id"]
        pdfs_dir = Path(__file__).resolve().parents[1] / "sample_data" / "pdfs"
        d1 = upload(client, headers, p1, data=(pdfs_dir / "inv-001.pdf").read_bytes(), name="1.pdf").json()
        d2 = upload(client, headers, p1, data=(pdfs_dir / "inv-002.pdf").read_bytes(), name="2.pdf").json()
        d3 = upload(client, headers, p1, data=(pdfs_dir / "inv-003.pdf").read_bytes(), name="3.pdf").json()

        c1 = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "c1",
                "document_id": d1["id"],
                "tags": [],
                "expected": {"invoice_number": "INV-1", "total_amount": "10.00"},
            },
        ).json()
        c2 = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "c2",
                "document_id": d2["id"],
                "tags": [],
                "expected": {"invoice_number": "INV-2", "total_amount": "20.00"},
            },
        ).json()
        c3 = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "c3",
                "document_id": d3["id"],
                "tags": [],
                "expected": {"invoice_number": "INV-3", "total_amount": "30.00"},
            },
        ).json()

        specs = {
            "invoice_number": {"evaluator": "exact", "severity": "high"},
            "total_amount": {"evaluator": "numeric", "severity": "critical", "tolerance": "0.02"},
        }
        ds1 = create_set(client, headers, p1, [c1["id"], c2["id"], c3["id"]], specs).json()
        wf1 = create_workflow(client, headers, p1, name="WF v1").json()
        wf2 = create_workflow(client, headers, p1, name="WF v2").json()

        storage = LocalStorage(local_storage, "x" * 32)
        base_outputs = {
            d1["sha256"]: '{"fields":{"invoice_number":{"value":"BAD"},"total_amount":{"value":"10.00"}}}',
            d2["sha256"]: '{"fields":{"invoice_number":{"value":"INV-2"},"total_amount":{"value":"99.00"}}}',
            d3["sha256"]: '{"fields":{"invoice_number":{"value":"INV-3"},"total_amount":{"value":"30.00"}}}',
        }
        cand_outputs = {
            d1["sha256"]: '{"fields":{"invoice_number":{"value":"INV-1"},"total_amount":{"value":"99.00"}}}',
            d2["sha256"]: '{"fields":{"invoice_number":{"value":"INV-2"},"total_amount":{"value":"99.00"}}}',
            d3["sha256"]: '{"fields":{"invoice_number":{"value":"INV-3"},"total_amount":{"value":"30.00"}}}',
        }
        base_run = _run_with_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, base_outputs)
        cand_run = _run_with_mock(client, headers, p1, ds1["id"], wf2["id"], session_factory, storage, cand_outputs)

        # Simulate execution error on c3 in candidate via PARTIAL run? Let's test via direct run + check
        comp_url = f"/api/v1/projects/{p1}/comparisons"
        r_create = client.post(
            comp_url,
            headers=headers,
            json={"baseline_run_id": str(base_run), "candidate_run_id": str(cand_run)},
        )
        assert r_create.status_code == 201, r_create.text
        comp = r_create.json()
        assert comp["status"] == "COMPLETED"
        counts = comp["summary"]["counts"]
        assert counts["IMPROVED"] == 1  # c1 invoice_number
        assert counts["REGRESSION"] == 1  # c1 total_amount
        assert counts["UNCHANGED_FAIL"] == 1  # c2 total_amount
        assert counts["UNCHANGED_PASS"] == 6  # c1 $, c2 inv & $, c3 inv & total & $

        # Repeat POST returns 200 with identical comparison
        r_repeat = client.post(
            comp_url,
            headers=headers,
            json={"baseline_run_id": str(base_run), "candidate_run_id": str(cand_run)},
        )
        assert r_repeat.status_code == 200
        assert r_repeat.json()["id"] == comp["id"]

        # Snapshot equality with in-memory compare_runs
        with session_factory() as db:
            db_comp = db.get(Comparison, UUID(comp["id"]))
            db_rows = list(
                db.scalars(select(RegressionResult).where(RegressionResult.comparison_id == UUID(comp["id"])))
            )
            assert db_comp is not None
            reconstructed = reconstruct_comparison_result(db_comp, db_rows)
            direct = compare_runs(
                _build_run_case_map(db, base_run, [UUID(c1["id"]), UUID(c2["id"]), UUID(c3["id"])]),
                _build_run_case_map(db, cand_run, [UUID(c1["id"]), UUID(c2["id"]), UUID(c3["id"])]),
            )
            assert reconstructed == direct

        # Regression list pagination & filters
        reg_url = f"/api/v1/comparisons/{comp['id']}/regressions"
        all_regs = client.get(reg_url, headers=headers).json()
        assert all_regs["total"] == 9
        only_reg = client.get(f"{reg_url}?classification=REGRESSION&severity=critical", headers=headers).json()
        assert only_reg["total"] == 1
        assert only_reg["items"][0]["field_path"] == "total_amount"
        by_field = client.get(f"{reg_url}?field=invoice_number&test_case={c1['id']}", headers=headers).json()
        assert by_field["total"] == 1
        assert by_field["items"][0]["classification"] == "IMPROVED"

        # Auth & foreign 404 isolation
        assert client.get(f"/api/v1/comparisons/{comp['id']}").status_code == 401
        assert client.get(f"/api/v1/comparisons/{comp['id']}", headers=foreign_headers).status_code == 404
        assert client.get(f"{reg_url}?classification=REGRESSION", headers=foreign_headers).status_code == 404
        assert (
            client.post(
                comp_url,
                headers=foreign_headers,
                json={"baseline_run_id": str(base_run), "candidate_run_id": str(cand_run)},
            ).status_code
            == 404
        )
    finally:
        engine.dispose()


def test_comparisons_validation_execution_error_missing_result_concurrency_and_rollback(
    client, m3_headers, local_storage: Path, setup_test_database, monkeypatch
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, c1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [c1["id"]]).json()
        ds2 = create_set(client, headers, p1, [c1["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()
        storage = LocalStorage(local_storage, "x" * 32)

        r_ok = _run_with_mock(
            client,
            headers,
            p1,
            ds1["id"],
            wf1["id"],
            session_factory,
            storage,
            scripted=['{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}'],
        )
        r_err = _run_with_mock(
            client,
            headers,
            p1,
            ds1["id"],
            wf1["id"],
            session_factory,
            storage,
            scripted=[(False, "client_error", "400")],
        )
        r_other_ds = _run_with_mock(
            client,
            headers,
            p1,
            ds2["id"],
            wf1["id"],
            session_factory,
            storage,
            scripted=['{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}'],
        )
        r_pending = client.post(
            f"/api/v1/projects/{p1}/evaluation-runs",
            headers=headers,
            json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
        ).json()["id"]

        comp_url = f"/api/v1/projects/{p1}/comparisons"
        # Same run ID -> 422
        assert (
            client.post(
                comp_url,
                headers=headers,
                json={"baseline_run_id": str(r_ok), "candidate_run_id": str(r_ok)},
            ).status_code
            == 422
        )
        # Different dataset -> 422
        assert (
            client.post(
                comp_url,
                headers=headers,
                json={"baseline_run_id": str(r_ok), "candidate_run_id": str(r_other_ds)},
            ).status_code
            == 422
        )
        # Non-terminal PENDING run -> 422
        assert (
            client.post(
                comp_url,
                headers=headers,
                json={"baseline_run_id": str(r_ok), "candidate_run_id": r_pending},
            ).status_code
            == 422
        )
        with session_factory() as db:
            db.execute(
                update(EvaluationRun)
                .where(EvaluationRun.id == UUID(r_pending))
                .values(status="CANCELLED")
            )
            db.commit()

        # Concurrent comparison creation -> 1 row, statuses 201 and 200
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(
                pool.map(
                    lambda _: client.post(
                        comp_url,
                        headers=headers,
                        json={"baseline_run_id": str(r_ok), "candidate_run_id": str(r_err)},
                    ),
                    range(2),
                )
            )
        assert sorted(r.status_code for r in replies) == [200, 201]
        comp_err = replies[0].json()
        assert comp_err["summary"]["counts"]["EXECUTION_ERROR"] == 1

        # Missing CaseResult placeholder -> MISSING_RESULT
        r_missing = _run_with_mock(
            client,
            headers,
            p1,
            ds1["id"],
            wf1["id"],
            session_factory,
            storage,
            scripted=['{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}'],
        )
        with session_factory() as db:
            db.execute(
                update(CaseResult)
                .where(CaseResult.run_id == r_missing)
                .values(status="PENDING")
            )
            db.commit()
        comp_missing = client.post(
            comp_url,
            headers=headers,
            json={"baseline_run_id": str(r_ok), "candidate_run_id": str(r_missing)},
        )
        assert comp_missing.status_code == 201
        assert comp_missing.json()["summary"]["counts"]["MISSING_RESULT"] == 1

        # DB commit failure rolls back cleanly
        r_ok2 = _run_with_mock(
            client,
            headers,
            p1,
            ds1["id"],
            wf1["id"],
            session_factory,
            storage,
            scripted=['{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}'],
        )
        original = Session.commit

        def fail_commit(self):
            if any(isinstance(o, RegressionResult) for o in self.new):
                raise SQLAlchemyError("simulated comparison failure")
            return original(self)

        monkeypatch.setattr(Session, "commit", fail_commit)
        failed = client.post(
            comp_url,
            headers=headers,
            json={"baseline_run_id": str(r_err), "candidate_run_id": str(r_ok2)},
        )
        assert failed.status_code == 503
        assert "simulated comparison failure" not in failed.text
        monkeypatch.undo()

        # DB CHECK distinct_runs
        with session_factory() as db:
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(
                    Comparison(
                        project_id=UUID(p1),
                        baseline_run_id=r_ok,
                        candidate_run_id=r_ok,
                        dataset_version_id=UUID(ds1["id"]),
                        status="COMPLETED",
                        evaluator_version="0.1.0",
                        summary={},
                    )
                )
                db.flush()
    finally:
        engine.dispose()
