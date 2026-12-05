"""T37 tests for GitHub Actions workflow safety and deterministic CI gate flow."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.adapters.storage import LocalStorage
from app.services.api_tokens import PAT_PREFIX
from app.worker.runner import WorkerRunner
from sample_data.import_dataset import FIELD_SPECS

BACKEND_DIR = Path(__file__).resolve().parent.parent
CI_DEMO_SCRIPT = BACKEND_DIR / "sample_data" / "ci_demo.py"


def test_demo_script_safety() -> None:
    demo_text = CI_DEMO_SCRIPT.read_text(encoding="utf-8")
    assert "::add-mask::" in demo_text
    assert PAT_PREFIX not in demo_text


def test_t37_pat_authenticated_replay_gate_flow(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    engine = create_engine(setup_test_database["test_db_url"], pool_pre_ping=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    owner_id = uuid4()
    jwt_hdrs = m3_headers(owner_id)

    try:
        # Mint PAT as JWT user, then authenticate all subsequent calls with PAT
        tok_resp = client.post("/api/v1/api-tokens", json={"name": "t37-ci-test"}, headers=jwt_hdrs)
        assert tok_resp.status_code == 201, tok_resp.text
        pat = tok_resp.json()["token"]
        pat_id = tok_resp.json()["id"]

        hdrs = {"Authorization": f"Bearer {pat}"}
        proj_resp = client.post(
            "/api/v1/projects",
            json={"name": "T37 CI Gate Project", "document_type": "invoice"},
            headers=hdrs,
        )
        assert proj_resp.status_code == 201, proj_resp.text
        proj_id = proj_resp.json()["id"]

        gt = json.loads((BACKEND_DIR / "sample_data" / "ground_truth.json").read_text(encoding="utf-8"))
        cases_by_id = {c["name"]: c for c in gt["cases"]}
        case_ids: list[str] = []
        for cid in ("inv-003", "inv-004", "inv-007"):
            info = cases_by_id[cid]
            pdf_bytes = (BACKEND_DIR / "sample_data" / info["file"]).read_bytes()
            doc_r = client.post(
                f"/api/v1/projects/{proj_id}/documents",
                files={"file": (os.path.basename(info["file"]), pdf_bytes, "application/pdf")},
                headers=hdrs,
            )
            assert doc_r.status_code in (200, 201), doc_r.text
            case_r = client.post(
                f"/api/v1/projects/{proj_id}/test-cases",
                json={
                    "document_id": doc_r.json()["id"],
                    "name": cid,
                    "tags": info["tags"],
                    "expected": info["expected"],
                },
                headers=hdrs,
            )
            assert case_r.status_code == 201, case_r.text
            case_ids.append(case_r.json()["id"])

        ds_r = client.post(
            f"/api/v1/projects/{proj_id}/datasets",
            json={"name": "ci-subset", "test_case_ids": case_ids, "field_specs": FIELD_SPECS},
            headers=hdrs,
        )
        assert ds_r.status_code == 201, ds_r.text
        ds_id = ds_r.json()["id"]

        schema = {"type": "object", "properties": {"fields": {"type": "object"}}, "required": ["fields"]}
        wf_ids: dict[str, str] = {}
        for tag in ("v1", "v2", "v3"):
            wf_r = client.post(
                f"/api/v1/projects/{proj_id}/workflow-versions",
                json={
                    "name": f"Replay {tag}",
                    "provider": "replay",
                    "model_identifier": f"replay-{tag}",
                    "prompt_template": f"Extract {tag}",
                    "extraction_schema": schema,
                    "config": {"recording": f"sample_data/recordings/{tag}.json"},
                },
                headers=hdrs,
            )
            assert wf_r.status_code == 201, wf_r.text
            wf_ids[tag] = wf_r.json()["id"]

        run_ids: dict[str, str] = {}
        for tag in ("v1", "v2", "v3"):
            rr = client.post(
                f"/api/v1/projects/{proj_id}/evaluation-runs",
                json={"dataset_version_id": ds_id, "workflow_version_id": wf_ids[tag]},
                headers=hdrs,
            )
            assert rr.status_code == 202, rr.text
            run_ids[tag] = rr.json()["id"]

        worker = WorkerRunner(
            session_factory=SessionLocal,
            storage=LocalStorage(local_storage, "x" * 32),
        )
        for _ in range(3):
            assert worker.run_once() is True
        assert worker.run_once() is False

        pol_r = client.post(
            f"/api/v1/projects/{proj_id}/release-policies",
            json={
                "name": "ci-policy",
                "rules": [{"type": "no_critical_regression", "on_fail": "fail"}],
                "enabled": True,
            },
            headers=hdrs,
        )
        assert pol_r.status_code == 201, pol_r.text
        pol_id = pol_r.json()["id"]

        # v1 vs v2 -> FAIL
        c_fail = client.post(
            f"/api/v1/projects/{proj_id}/comparisons",
            json={"baseline_run_id": run_ids["v1"], "candidate_run_id": run_ids["v2"]},
            headers=hdrs,
        )
        assert c_fail.status_code == 201
        d_fail = client.post(
            f"/api/v1/comparisons/{c_fail.json()['id']}/release-decision",
            json={"policy_id": pol_id},
            headers=hdrs,
        )
        assert d_fail.status_code == 201
        assert d_fail.json()["decision"] == "FAIL"

        # v1 vs v3 -> PASS
        c_pass = client.post(
            f"/api/v1/projects/{proj_id}/comparisons",
            json={"baseline_run_id": run_ids["v1"], "candidate_run_id": run_ids["v3"]},
            headers=hdrs,
        )
        assert c_pass.status_code == 201
        d_pass = client.post(
            f"/api/v1/comparisons/{c_pass.json()['id']}/release-decision",
            json={"policy_id": pol_id},
            headers=hdrs,
        )
        assert d_pass.status_code == 201
        assert d_pass.json()["decision"] == "PASS"

        # Revoke PAT via JWT and confirm immediate 401
        assert client.delete(f"/api/v1/api-tokens/{pat_id}", headers=jwt_hdrs).status_code == 204
        assert client.get(f"/api/v1/projects/{proj_id}", headers=hdrs).status_code == 401
    finally:
        engine.dispose()
