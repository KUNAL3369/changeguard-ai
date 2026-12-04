import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider, ReplayLLMProvider
from app.adapters.storage import LocalStorage
from app.models.records import EvaluationRun
from app.worker.runner import WorkerRunner
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_documents import upload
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


def test_run_terminal_states_and_replay_on_real_synthetic_pdf(
    client, m3_headers, local_storage: Path, setup_test_database, tmp_path: Path
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, case1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [case1["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()

        # All-case execution errors -> PARTIAL (case-level errors)
        r_all_err = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
            ).json()["id"]
        )
        err_worker = WorkerRunner(
            session_factory=session_factory,
            storage=LocalStorage(local_storage, "x" * 32),
            provider_factory=lambda _p, m: MockLLMProvider(
                model_identifier=m,
                scripted_responses=[(False, "client_error", "400 bad")],
            ),
        )
        assert err_worker.run_once() is True
        fetched_err = client.get(f"/api/v1/evaluation-runs/{r_all_err}", headers=headers).json()
        assert fetched_err["status"] == "PARTIAL"
        assert fetched_err["completed_cases"] == 1
        assert fetched_err["failed_cases"] == 1

        # End-to-end replay run against real committed inv-022.pdf (Layout E, page 2)
        pdfs_dir = Path(__file__).resolve().parents[1] / "sample_data" / "pdfs"
        inv22_bytes = (pdfs_dir / "inv-022.pdf").read_bytes()
        inv22_sha = hashlib.sha256(inv22_bytes).hexdigest()
        doc22 = upload(client, headers, p1, data=inv22_bytes, name="inv-022.pdf").json()
        gt = json.loads((Path(__file__).resolve().parents[1] / "sample_data" / "ground_truth.json").read_text(encoding="utf-8"))
        inv22_expected = next(c["expected"] for c in gt["cases"] if c["name"] == "inv-022")
        case22 = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "inv-022",
                "document_id": doc22["id"],
                "tags": ["hard"],
                "expected": {"total_amount": inv22_expected["total_amount"]},
            },
        ).json()
        ds22 = create_set(
            client,
            headers,
            p1,
            [case22["id"]],
            {"total_amount": {"evaluator": "numeric", "severity": "critical", "tolerance": "0.02"}},
        ).json()

        rec_root = tmp_path / "sample_data" / "recordings"
        rec_root.mkdir(parents=True)
        raw_22 = json.dumps(
            {
                "fields": {
                    "total_amount": {
                        "value": inv22_expected["total_amount"],
                        "page": 2,
                        "quote": "Page 2",
                    }
                }
            }
        )
        (rec_root / "inv22.json").write_text(
            json.dumps({"meta": {"hand_authored": True}, "outputs": {inv22_sha: raw_22}}),
            encoding="utf-8",
        )
        wf_replay = create_workflow(
            client,
            headers,
            p1,
            provider="replay",
            model_identifier="replay-v1",
            config={"recording": "sample_data/recordings/inv22.json"},
        ).json()
        r_replay = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds22["id"], "workflow_version_id": wf_replay["id"]},
            ).json()["id"]
        )
        replay_worker = WorkerRunner(
            session_factory=session_factory,
            storage=LocalStorage(local_storage, "x" * 32),
            provider_factory=lambda _p, m: ReplayLLMProvider(
                model_identifier=m, recordings_root=rec_root
            ),
        )
        assert replay_worker.run_once() is True
        fetched_replay = client.get(f"/api/v1/evaluation-runs/{r_replay}", headers=headers).json()
        assert fetched_replay["status"] == "COMPLETED"
        res_22 = client.get(
            f"/api/v1/evaluation-runs/{r_replay}/results", headers=headers
        ).json()["items"][0]
        fe_total = next(
            fe for fe in res_22["field_evaluations"] if fe["field_path"] == "total_amount"
        )
        assert fe_total["passed"] is True
        assert fe_total["evidence_verified"] is True
        assert fe_total["evidence"] == {"page": 2, "quote": "Page 2"}
    finally:
        engine.dispose()
