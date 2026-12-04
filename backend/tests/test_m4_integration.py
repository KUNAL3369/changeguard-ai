import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker

from app.adapters.llm import MockLLMProvider, ReplayLLMProvider
from app.adapters.storage import LocalStorage
from app.models.records import EvaluationRun
from app.worker.runner import WorkerRunner
from tests.test_datasets import create_set
from tests.test_documents import upload
from tests.test_projects import create as create_project
from tests.test_workflows import SAMPLE_SCHEMA, create_workflow


def test_m4_end_to_end_http_postgres_storage_and_worker_lifecycle(
    client, m3_headers, local_storage: Path, setup_test_database, tmp_path: Path
) -> None:
    engine = create_engine(
        setup_test_database["test_db_url"],
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
    )
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        with session_factory() as db:
            db.execute(
                update(EvaluationRun)
                .where(EvaluationRun.status.in_(("PENDING", "RUNNING")))
                .values(status="CANCELLED")
            )
            db.commit()

        owner, attacker = uuid4(), uuid4()
        headers, foreign_headers = m3_headers(owner), m3_headers(attacker)

        # 1. Owner creates project, uploads 2 real synthetic PDFs, creates cases + dataset + workflows
        project_id = create_project(client, m3_headers, owner, "M4 Integration")["id"]
        pdfs_dir = Path(__file__).resolve().parents[1] / "sample_data" / "pdfs"
        gt = json.loads(
            (Path(__file__).resolve().parents[1] / "sample_data" / "ground_truth.json").read_text(
                encoding="utf-8"
            )
        )
        inv1_bytes = (pdfs_dir / "inv-001.pdf").read_bytes()
        inv22_bytes = (pdfs_dir / "inv-022.pdf").read_bytes()
        inv1_sha = hashlib.sha256(inv1_bytes).hexdigest()
        inv22_sha = hashlib.sha256(inv22_bytes).hexdigest()

        doc1 = upload(client, headers, project_id, data=inv1_bytes, name="inv-001.pdf").json()
        doc22 = upload(client, headers, project_id, data=inv22_bytes, name="inv-022.pdf").json()

        exp1 = next(c["expected"] for c in gt["cases"] if c["name"] == "inv-001")
        exp22 = next(c["expected"] for c in gt["cases"] if c["name"] == "inv-022")

        c1 = client.post(
            f"/api/v1/projects/{project_id}/test-cases",
            headers=headers,
            json={
                "name": "inv-001",
                "document_id": doc1["id"],
                "tags": ["normal"],
                "expected": {"total_amount": exp1["total_amount"], "tax_amount": exp1["tax_amount"]},
            },
        ).json()
        c22 = client.post(
            f"/api/v1/projects/{project_id}/test-cases",
            headers=headers,
            json={
                "name": "inv-022",
                "document_id": doc22["id"],
                "tags": ["hard"],
                "expected": {
                    "total_amount": exp22["total_amount"],
                    "tax_amount": exp22["tax_amount"],
                },
            },
        ).json()

        specs = {
            "total_amount": {"evaluator": "numeric", "severity": "critical", "tolerance": "0.02"},
            "tax_amount": {"evaluator": "numeric", "severity": "high", "required": False},
        }
        ds1 = create_set(client, headers, project_id, [c1["id"], c22["id"]], specs).json()

        rec_root = tmp_path / "sample_data" / "recordings"
        rec_root.mkdir(parents=True)
        (rec_root / "m4_e2e.json").write_text(
            json.dumps(
                {
                    "meta": {"hand_authored": True, "injected_fault": False},
                    "outputs": {
                        inv1_sha: json.dumps(
                            {
                                "fields": {
                                    "total_amount": {
                                        "value": exp1["total_amount"],
                                        "page": 1,
                                        "quote": "Invoice total",
                                    },
                                    "tax_amount": {"value": exp1["tax_amount"]},
                                }
                            }
                        ),
                        inv22_sha: json.dumps(
                            {
                                "fields": {
                                    "total_amount": {
                                        "value": exp22["total_amount"],
                                        "page": 2,
                                        "quote": "Page 2",
                                    },
                                    "tax_amount": {"value": None},
                                }
                            }
                        ),
                    },
                }
            ),
            encoding="utf-8",
        )
        wf1 = create_workflow(
            client,
            headers,
            project_id,
            provider="replay",
            model_identifier="replay-v1",
            config={"recording": "sample_data/recordings/m4_e2e.json"},
        ).json()
        assert (
            client.post(
                f"/api/v1/workflow-versions/{wf1['id']}/mark-baseline", headers=headers
            ).status_code
            == 200
        )

        # 2. Enqueue run -> 202 PENDING
        run_resp = client.post(
            f"/api/v1/projects/{project_id}/evaluation-runs",
            headers=headers,
            json={"dataset_version_id": ds1["id"], "workflow_version_id": wf1["id"]},
        )
        assert run_resp.status_code == 202
        run_id = UUID(run_resp.json()["id"])
        assert run_resp.json()["status"] == "PENDING"

        # 3. Mutate expected output and workflow baseline AFTER enqueue; run stays pinned
        assert (
            client.put(
                f"/api/v1/test-cases/{c1['id']}/expected",
                headers=headers,
                json={"expected": {"total_amount": "0.01", "tax_amount": None}},
            ).status_code
            == 201
        )
        wf2 = create_workflow(
            client,
            headers,
            project_id,
            name="WF v2",
            extraction_schema={**SAMPLE_SCHEMA, "additionalProperties": False},
        ).json()
        assert (
            client.post(
                f"/api/v1/workflow-versions/{wf2['id']}/mark-baseline", headers=headers
            ).status_code
            == 200
        )

        # 4. Two competing workers race; exactly one claims and executes the run
        storage = LocalStorage(local_storage, "x" * 32)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed_flags = list(
                pool.map(
                    lambda _: WorkerRunner(
                        session_factory=session_factory,
                        storage=storage,
                        provider_factory=lambda _p, m: ReplayLLMProvider(
                            model_identifier=m, recordings_root=rec_root
                        ),
                    ).run_once(),
                    range(2),
                )
            )
        assert sorted(claimed_flags) == [False, True]

        # 5. Verify results via API and foreign isolation
        run_after = client.get(f"/api/v1/evaluation-runs/{run_id}", headers=headers).json()
        assert run_after["status"] == "COMPLETED"
        assert run_after["completed_cases"] == 2
        assert run_after["failed_cases"] == 0
        assert run_after["workflow_version_id"] == wf1["id"]

        results = client.get(f"/api/v1/evaluation-runs/{run_id}/results", headers=headers).json()
        assert results["total"] == 2
        for item in results["items"]:
            fe_map = {fe["field_path"]: fe for fe in item["field_evaluations"]}
            assert fe_map["total_amount"]["passed"] is True
            assert fe_map["total_amount"]["evidence_verified"] is True

        # Foreign user gets 404, unauthenticated gets 401
        assert client.get(f"/api/v1/evaluation-runs/{run_id}").status_code == 401
        assert (
            client.get(f"/api/v1/evaluation-runs/{run_id}", headers=foreign_headers).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/v1/evaluation-runs/{run_id}/results", headers=foreign_headers
            ).status_code
            == 404
        )

        # 6. Malformed output on wf2 -> COMPLETED with recorded schema failure
        r_bad_schema = UUID(
            client.post(
                f"/api/v1/projects/{project_id}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds1["id"], "workflow_version_id": wf2["id"]},
            ).json()["id"]
        )
        assert (
            WorkerRunner(
                session_factory=session_factory,
                storage=storage,
                provider_factory=lambda _p, m: MockLLMProvider(
                    model_identifier=m,
                    default_output='{"fields":{"total_amount":{"value":"1.00"}},"unexpected":1}',
                ),
            ).run_once()
            is True
        )
        bad_run = client.get(f"/api/v1/evaluation-runs/{r_bad_schema}", headers=headers).json()
        assert bad_run["status"] == "COMPLETED"
        bad_results = client.get(
            f"/api/v1/evaluation-runs/{r_bad_schema}/results", headers=headers
        ).json()["items"]
        assert all(
            any(fe["field_path"] == "$" and fe["passed"] is False for fe in r["field_evaluations"])
            for r in bad_results
        )
    finally:
        engine.dispose()
