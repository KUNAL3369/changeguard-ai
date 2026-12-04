from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider
from app.adapters.storage import LocalStorage
from app.models.records import CaseResult, EvaluationRun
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


def test_worker_executes_pending_run_and_partial_run(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, case1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [case1["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()

        run_resp = client.post(
            f"/api/v1/projects/{p1}/evaluation-runs",
            headers=headers,
            json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
        )
        assert run_resp.status_code == 202
        run_id = UUID(run_resp.json()["id"])

        storage = LocalStorage(local_storage, "x" * 32)
        worker = WorkerRunner(
            session_factory=session_factory,
            storage=storage,
            provider_factory=lambda _p, m: MockLLMProvider(
                model_identifier=m,
                default_output='{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}',
            ),
        )
        assert worker.run_once() is True
        assert worker.run_once() is False

        fetched = client.get(f"/api/v1/evaluation-runs/{run_id}", headers=headers).json()
        assert fetched["status"] == "COMPLETED"
        assert fetched["completed_cases"] == 1
        assert fetched["failed_cases"] == 0
        assert fetched["total_tokens"] == 30
        assert fetched["completed_at"] is not None

        # Second run with provider execution error -> PARTIAL
        run2_id = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
            ).json()["id"]
        )
        err_worker = WorkerRunner(
            session_factory=session_factory,
            storage=storage,
            provider_factory=lambda _p, m: MockLLMProvider(
                model_identifier=m,
                scripted_responses=[(False, "client_error", "bad request")],
            ),
        )
        assert err_worker.run_once() is True
        fetched2 = client.get(f"/api/v1/evaluation-runs/{run2_id}", headers=headers).json()
        assert fetched2["status"] == "PARTIAL"
        assert fetched2["completed_cases"] == 1
        assert fetched2["failed_cases"] == 1
    finally:
        engine.dispose()


def test_worker_stale_recovery_and_lease_fencing(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, case1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [case1["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()
        run_id = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
            ).json()["id"]
        )

        now = [datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)]
        storage = LocalStorage(local_storage, "x" * 32)
        worker = WorkerRunner(
            session_factory=session_factory,
            storage=storage,
            stale_lease_seconds=30.0,
            clock=lambda: now[0],
            provider_factory=lambda _p, m: MockLLMProvider(
                model_identifier=m,
                default_output='{"fields":{"total_amount":{"value":"1.25"}}}',
            ),
        )

        claimed = worker.claim_next_run()
        assert claimed is not None
        claimed_id, old_lease = claimed
        assert claimed_id == run_id

        # Before lease expires: not recovered
        now[0] += timedelta(seconds=10)
        assert worker.recover_stale_runs() == 0

        # After lease expires: marked FAILED and lease cleared
        now[0] += timedelta(seconds=25)
        assert worker.recover_stale_runs() == 1

        with session_factory() as db:
            run = db.get(EvaluationRun, run_id)
            assert run is not None
            assert run.status == "FAILED"
            assert run.lease_token is None
            assert run.error_summary == "Run lease expired without heartbeat"

        # Stale worker waking up with old_lease is fenced out
        worker._execute_one_case(
            run_id,
            old_lease,
            UUID(p1),
            UUID(ds1["id"]),
            UUID(wf1["id"]),
            UUID(case1["id"]),
            MockLLMProvider(default_output='{"fields":{"total_amount":{"value":"1.25"}}}'),
        )
        worker._finalize_run(run_id, old_lease)

        with session_factory() as db:
            run = db.get(EvaluationRun, run_id)
            cr = db.scalar(select(CaseResult).where(CaseResult.run_id == run_id))
            assert run is not None and run.status == "FAILED"
            assert cr is not None and cr.status == "PENDING"
    finally:
        engine.dispose()


def test_worker_graceful_stop_and_idle_backoff(local_storage: Path, setup_test_database) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        sleeps: list[float] = []
        storage = LocalStorage(local_storage, "x" * 32)
        worker = WorkerRunner(
            session_factory=session_factory,
            storage=storage,
            base_poll_seconds=0.5,
            max_poll_seconds=2.0,
            sleeper=lambda d: (sleeps.append(d), worker.request_stop() if len(sleeps) >= 3 else None),
        )
        processed = worker.run_loop()
        assert processed == 0
        assert sleeps == [0.5, 1.0, 2.0]
    finally:
        engine.dispose()
