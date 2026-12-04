import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider
from app.adapters.storage import LocalStorage
from app.models.records import EvaluationRun
from app.worker.runner import WorkerRunner
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_documents import upload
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


def test_competing_workers_claim_once_and_bound_case_concurrency(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, case1 = seed_case(client, m3_headers, owner)
        pdfs_dir = Path(__file__).resolve().parents[1] / "sample_data" / "pdfs"
        doc2 = upload(
            client, headers, p1, data=(pdfs_dir / "inv-002.pdf").read_bytes(), name="inv-002.pdf"
        ).json()
        doc3 = upload(
            client, headers, p1, data=(pdfs_dir / "inv-003.pdf").read_bytes(), name="inv-003.pdf"
        ).json()
        case2 = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "case-2",
                "document_id": doc2["id"],
                "tags": [],
                "expected": {"total_amount": "1.25", "tax_amount": None},
            },
        ).json()
        case3 = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "case-3",
                "document_id": doc3["id"],
                "tags": [],
                "expected": {"total_amount": "1.25", "tax_amount": None},
            },
        ).json()
        ds1 = create_set(client, headers, p1, [case1["id"], case2["id"], case3["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()

        r1 = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
            ).json()["id"]
        )

        storage = LocalStorage(local_storage, "x" * 32)
        lock = threading.Lock()
        active_calls = 0
        peak_calls = 0

        class SlowBoundedMock(MockLLMProvider):
            def extract(self, *args, **kwargs):
                nonlocal active_calls, peak_calls
                with lock:
                    active_calls += 1
                    peak_calls = max(peak_calls, active_calls)
                try:
                    time.sleep(0.05)
                    return super().extract(*args, **kwargs)
                finally:
                    with lock:
                        active_calls -= 1

        def make_worker() -> WorkerRunner:
            return WorkerRunner(
                session_factory=session_factory,
                storage=storage,
                max_concurrency=2,
                heartbeat_interval_seconds=0.03,
                stale_lease_seconds=10.0,
                provider_factory=lambda _p, m: SlowBoundedMock(
                    model_identifier=m,
                    default_output='{"fields":{"total_amount":{"value":"1.25"}}}',
                ),
            )

        # Two workers race for a single PENDING run: exactly one claims it
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: make_worker().run_once(), range(2)))
        assert sorted(results) == [False, True]
        assert peak_calls <= 2

        with session_factory() as db:
            run = db.get(EvaluationRun, r1)
            assert run is not None and run.status == "COMPLETED"
            assert run.completed_cases == 3

        # Two distinct PENDING runs: two workers claim one each
        r2 = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
            ).json()["id"]
        )
        r3 = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
            ).json()["id"]
        )
        w1, w2 = make_worker(), make_worker()
        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed_pairs = list(pool.map(lambda w: w.claim_next_run(), (w1, w2)))
        claimed_ids = {pair[0] for pair in claimed_pairs if pair is not None}
        assert claimed_ids == {r2, r3}
    finally:
        engine.dispose()
