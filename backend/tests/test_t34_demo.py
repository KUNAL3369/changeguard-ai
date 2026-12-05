import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.storage import LocalStorage
from app.models.records import EvaluationRun
from app.worker.runner import WorkerRunner
from sample_data.import_dataset import FIELD_SPECS
from tests.test_datasets import create_set
from tests.test_documents import upload
from tests.test_projects import create as create_project
from tests.test_workflows import create_workflow

BACKEND_DIR = Path(__file__).resolve().parents[1]
RECORDINGS_DIR = BACKEND_DIR / "sample_data" / "recordings"
GROUND_TRUTH_PATH = BACKEND_DIR / "sample_data" / "ground_truth.json"
EXPECTED_GROUND_TRUTH_SHA256 = (
    "02d2af12592acf36571ecf68639c8ed577ccf9fdc06761b717cb51006b6a210b"
)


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


def test_recording_fixtures_metadata_and_ground_truth_unchanged() -> None:
    gt_bytes = GROUND_TRUTH_PATH.read_bytes()
    assert hashlib.sha256(gt_bytes).hexdigest() == EXPECTED_GROUND_TRUTH_SHA256
    manifest = json.loads(gt_bytes.decode("utf-8"))
    expected_shas = {
        hashlib.sha256((BACKEND_DIR / "sample_data" / c["file"]).read_bytes()).hexdigest()
        for c in manifest["cases"]
    }
    assert len(expected_shas) == 25

    for name in ("v1.json", "v2.json", "v3.json"):
        data = json.loads((RECORDINGS_DIR / name).read_text(encoding="utf-8"))
        assert data["meta"]["hand_authored"] is True
        assert data["meta"]["injected_fault"] is True
        assert data["meta"]["synthetic_engineered_demo"] is True
        assert set(data["outputs"].keys()) == expected_shas


def test_t34_end_to_end_25_invoice_v1_v2_fail_and_v1_v3_pass(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner, foreign = uuid4(), uuid4()
        headers, foreign_headers = m3_headers(owner), m3_headers(foreign)

        project_id = create_project(client, m3_headers, owner, "Synthetic Invoice Demo")["id"]
        manifest = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
        case_ids: list[str] = []
        for case in manifest["cases"]:
            pdf_bytes = (BACKEND_DIR / "sample_data" / case["file"]).read_bytes()
            doc = upload(
                client, headers, project_id, data=pdf_bytes, name=f"{case['name']}.pdf"
            ).json()
            tc = client.post(
                f"/api/v1/projects/{project_id}/test-cases",
                headers=headers,
                json={
                    "name": case["name"],
                    "document_id": doc["id"],
                    "tags": case["tags"],
                    "expected": case["expected"],
                },
            )
            assert tc.status_code == 201, tc.text
            case_ids.append(tc.json()["id"])

        ds = client.post(
            f"/api/v1/projects/{project_id}/datasets",
            headers=headers,
            json={
                "name": "Synthetic 25-invoice baseline",
                "description": "Synthetic invoice benchmark dataset",
                "test_case_ids": case_ids,
                "field_specs": FIELD_SPECS,
            },
        )
        assert ds.status_code == 201, ds.text
        ds_id = ds.json()["id"]

        # Create v1, v2, v3 replay workflow versions
        wf_ids: dict[str, str] = {}
        for ver in ("v1", "v2", "v3"):
            wf = create_workflow(
                client,
                headers,
                project_id,
                name=f"Invoice {ver}",
                provider="replay",
                model_identifier=f"replay-{ver}",
                config={"recording": f"sample_data/recordings/{ver}.json"},
            )
            assert wf.status_code == 201, wf.text
            wf_ids[ver] = wf.json()["id"]

        # Enqueue 3 evaluation runs via HTTP 202
        run_ids: dict[str, str] = {}
        for ver in ("v1", "v2", "v3"):
            r = client.post(
                f"/api/v1/projects/{project_id}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds_id, "workflow_version_id": wf_ids[ver]},
            )
            assert r.status_code == 202
            run_ids[ver] = r.json()["id"]

        # Execute all 3 runs using actual WorkerRunner (no live provider calls)
        worker = WorkerRunner(
            session_factory=session_factory,
            storage=LocalStorage(local_storage, "x" * 32),
        )
        assert worker.run_once() is True
        assert worker.run_once() is True
        assert worker.run_once() is True
        assert worker.run_once() is False

        for ver in ("v1", "v2", "v3"):
            run_state = client.get(f"/api/v1/evaluation-runs/{run_ids[ver]}", headers=headers).json()
            assert run_state["status"] == "COMPLETED"
            assert run_state["completed_cases"] == 25
            assert run_state["failed_cases"] == 0

        # Mutate live expected output AFTER dataset snapshot: comparison must stay unaffected
        assert (
            client.put(
                f"/api/v1/test-cases/{case_ids[0]}/expected",
                headers=headers,
                json={
                    "expected": {
                        **manifest["cases"][0]["expected"],
                        "total_amount": "1.00",
                    }
                },
            ).status_code
            == 201
        )

        # Create release policy
        policy = client.post(
            f"/api/v1/projects/{project_id}/release-policies",
            headers=headers,
            json={
                "name": "Invoice Release Gate",
                "rules": [
                    {"type": "no_critical_regression", "on_fail": "fail"},
                    {"type": "no_high_regression", "on_fail": "review"},
                    {"type": "schema_valid", "on_fail": "fail"},
                ],
            },
        ).json()

        # Comparison 1: v1 vs v2 -> critical total_amount regressions -> FAIL
        comp_v2 = client.post(
            f"/api/v1/projects/{project_id}/comparisons",
            headers=headers,
            json={"baseline_run_id": run_ids["v1"], "candidate_run_id": run_ids["v2"]},
        )
        assert comp_v2.status_code == 201, comp_v2.text
        c_v2_id = comp_v2.json()["id"]
        counts_v2 = comp_v2.json()["summary"]["counts"]
        assert counts_v2["IMPROVED"] == 2
        assert counts_v2["REGRESSION"] == 2
        assert counts_v2["UNCHANGED_FAIL"] == 1
        assert comp_v2.json()["summary"]["regressions_by_severity"]["critical"] == 2

        dec_v2 = client.post(
            f"/api/v1/comparisons/{c_v2_id}/release-decision",
            headers=headers,
            json={"policy_id": policy["id"]},
        )
        assert dec_v2.status_code == 201
        assert dec_v2.json()["decision"] == "FAIL"

        # Filtered regressions endpoint
        crit_regs = client.get(
            f"/api/v1/comparisons/{c_v2_id}/regressions?classification=REGRESSION&severity=critical",
            headers=headers,
        ).json()
        assert crit_regs["total"] == 2
        assert all(item["field_path"] == "total_amount" for item in crit_regs["items"])

        # JSON & Markdown reports for v1 vs v2
        rep_v2_json = client.get(
            f"/api/v1/comparisons/{c_v2_id}/report?format=json", headers=headers
        ).json()
        assert rep_v2_json["decision"] == "FAIL"
        assert rep_v2_json["dataset_is_synthetic"] is True
        assert len(rep_v2_json["regressions"]) == 2
        assert len(rep_v2_json["improvements"]) == 2

        rep_v2_md = client.get(
            f"/api/v1/comparisons/{c_v2_id}/report?format=md", headers=headers
        ).text
        assert "**Decision: FAIL**" in rep_v2_md
        assert "synthetic" in rep_v2_md.lower()
        assert "total_amount" in rep_v2_md
        assert "download_ticket" not in rep_v2_md

        # Comparison 2: v1 vs v3 -> improvements, 0 regressions -> PASS
        comp_v3 = client.post(
            f"/api/v1/projects/{project_id}/comparisons",
            headers=headers,
            json={"baseline_run_id": run_ids["v1"], "candidate_run_id": run_ids["v3"]},
        )
        assert comp_v3.status_code == 201
        c_v3_id = comp_v3.json()["id"]
        counts_v3 = comp_v3.json()["summary"]["counts"]
        assert counts_v3["IMPROVED"] == 2
        assert counts_v3["REGRESSION"] == 0
        assert counts_v3["UNCHANGED_FAIL"] == 1

        dec_v3 = client.post(
            f"/api/v1/comparisons/{c_v3_id}/release-decision",
            headers=headers,
            json={"policy_id": policy["id"]},
        )
        assert dec_v3.status_code == 201
        assert dec_v3.json()["decision"] == "PASS"

        # Negative control: swapping baseline & candidate (v2 vs v1) reverses regressions/improvements
        # proving engine evaluates actual persisted results, not workflow names v1/v2/v3
        comp_rev = client.post(
            f"/api/v1/projects/{project_id}/comparisons",
            headers=headers,
            json={"baseline_run_id": run_ids["v2"], "candidate_run_id": run_ids["v1"]},
        )
        assert comp_rev.status_code == 201
        assert comp_rev.json()["summary"]["counts"]["IMPROVED"] == 2  # the 2 total_amounts
        assert comp_rev.json()["summary"]["counts"]["REGRESSION"] == 2  # the 2 vendor_names

        # Foreign user 404 isolation across all M5 routes
        for path in (
            f"/api/v1/comparisons/{c_v2_id}",
            f"/api/v1/comparisons/{c_v2_id}/regressions",
            f"/api/v1/comparisons/{c_v2_id}/release-decision",
            f"/api/v1/comparisons/{c_v2_id}/report?format=json",
            f"/api/v1/projects/{project_id}/release-policies",
            f"/api/v1/release-policies/{policy['id']}",
        ):
            assert client.get(path, headers=foreign_headers).status_code == 404
    finally:
        engine.dispose()
        assert create_set and UUID  # keep imports clean
