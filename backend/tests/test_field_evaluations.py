from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider
from app.adapters.storage import LocalStorage
from app.core.types import EVALUATOR_VERSION
from app.models.records import CaseResult, EvaluationRun, FieldEvaluation
from app.worker.runner import WorkerRunner
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_documents import upload
from tests.test_projects import create as create_project
from tests.test_workflows import SAMPLE_SCHEMA, create_workflow


def _make_session_factory(setup_test_database) -> tuple[sessionmaker[Session], object]:
    from sqlalchemy import update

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


def test_field_evaluations_persist_all_evaluators_null_vs_absent_and_evidence(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1 = create_project(client, m3_headers, owner)["id"]
        pdfs_dir = Path(__file__).resolve().parents[1] / "sample_data" / "pdfs"
        doc = upload(
            client, headers, p1, data=(pdfs_dir / "inv-001.pdf").read_bytes(), name="inv-001.pdf"
        ).json()
        case_row = client.post(
            f"/api/v1/projects/{p1}/test-cases",
            headers=headers,
            json={
                "name": "inv-001-full",
                "document_id": doc["id"],
                "tags": [],
                "expected": {
                    "invoice_number": "INV-1042",
                    "vendor_name": "Alder Kestrel Ltd.",
                    "invoice_date": "2025-01-12",
                    "total_amount": "1671.43",
                    "tax_amount": None,
                },
            },
        ).json()
        specs = {
            "invoice_number": {"evaluator": "exact", "severity": "critical"},
            "vendor_name": {
                "evaluator": "normalized_string",
                "severity": "high",
                "case_sensitive": False,
            },
            "invoice_date": {"evaluator": "date", "severity": "high"},
            "total_amount": {"evaluator": "numeric", "severity": "critical", "tolerance": "0.02"},
            "tax_amount": {"evaluator": "numeric", "severity": "medium", "required": False},
        }
        ds = create_set(client, headers, p1, [case_row["id"]], specs).json()
        wf = create_workflow(client, headers, p1).json()
        run_id = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds["id"], "workflow_version_id": wf["id"]},
            ).json()["id"]
        )

        # Model returns: invoice_number (verified), vendor_name (case-insensitive pass, unverified quote),
        # total_amount (tolerance fail), tax_amount (explicit null -> pass), invoice_date (omitted -> absent!)
        raw_out = (
            '{"fields":{'
            '"invoice_number":{"value":"INV-1042","page":1,"quote":"Invoice number: INV-1042"},'
            '"vendor_name":{"value":"  alder   kestrel ltd. ","page":1,"quote":"wrong quote"},'
            '"total_amount":{"value":"1672.00","page":1,"quote":"1671.43"},'
            '"tax_amount":{"value":null,"page":null,"quote":null}'
            "}}"
        )
        worker = WorkerRunner(
            session_factory=session_factory,
            storage=LocalStorage(local_storage, "x" * 32),
            provider_factory=lambda _p, m: MockLLMProvider(model_identifier=m, default_output=raw_out),
        )
        assert worker.run_once() is True

        results = client.get(f"/api/v1/evaluation-runs/{run_id}/results", headers=headers).json()
        assert results["total"] == 1
        cr = results["items"][0]
        assert cr["status"] == "SUCCEEDED"
        fe_by_path = {fe["field_path"]: fe for fe in cr["field_evaluations"]}

        assert fe_by_path["invoice_number"]["passed"] is True
        assert fe_by_path["invoice_number"]["actual_state"] == "present"
        assert fe_by_path["invoice_number"]["evidence_verified"] is True
        assert fe_by_path["invoice_number"]["evaluator_version"] == EVALUATOR_VERSION

        assert fe_by_path["vendor_name"]["passed"] is True
        assert fe_by_path["vendor_name"]["evidence_verified"] is False

        assert fe_by_path["invoice_date"]["passed"] is False
        assert fe_by_path["invoice_date"]["actual_state"] == "absent"
        assert fe_by_path["invoice_date"]["failure_reason"] == "missing"

        assert fe_by_path["total_amount"]["passed"] is False
        assert fe_by_path["total_amount"]["failure_reason"] == "tolerance_exceeded"
        assert fe_by_path["total_amount"]["severity"] == "critical"

        assert fe_by_path["tax_amount"]["passed"] is True
        assert fe_by_path["tax_amount"]["actual_state"] == "null"
        assert fe_by_path["tax_amount"]["evidence_verified"] is None

        assert fe_by_path["$"]["passed"] is True
        assert fe_by_path["$"]["evaluator_type"] == "json_schema"

        # DB constraint checks: unique (case_result_id, field_path) and invalid actual_state
        with session_factory() as db:
            cr_id = UUID(cr["id"])
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(
                    FieldEvaluation(
                        case_result_id=cr_id,
                        field_path="invoice_number",
                        actual_state="present",
                        evaluator_type="exact",
                        passed=True,
                        evaluator_version="0.1.0",
                    )
                )
                db.flush()
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(
                    FieldEvaluation(
                        case_result_id=cr_id,
                        field_path="bad_state",
                        actual_state="invalid",
                        evaluator_type="exact",
                        passed=False,
                        evaluator_version="0.1.0",
                    )
                )
                db.flush()
            with pytest.raises(IntegrityError), db.begin_nested():
                db.delete(db.get(CaseResult, cr_id))
                db.flush()
    finally:
        engine.dispose()


def test_malformed_model_json_records_schema_failure_and_failing_fields(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, case1 = seed_case(client, m3_headers, owner)
        ds = create_set(client, headers, p1, [case1["id"]]).json()
        wf = create_workflow(
            client,
            headers,
            p1,
            extraction_schema={**SAMPLE_SCHEMA, "additionalProperties": False},
        ).json()
        run_id = UUID(
            client.post(
                f"/api/v1/projects/{p1}/evaluation-runs",
                headers=headers,
                json={"dataset_version_id": ds["id"], "workflow_version_id": wf["id"]},
            ).json()["id"]
        )

        worker = WorkerRunner(
            session_factory=session_factory,
            storage=LocalStorage(local_storage, "x" * 32),
            provider_factory=lambda _p, m: MockLLMProvider(
                model_identifier=m, default_output="{not valid json"
            ),
        )
        assert worker.run_once() is True

        run = client.get(f"/api/v1/evaluation-runs/{run_id}", headers=headers).json()
        assert run["status"] == "COMPLETED"
        cr = client.get(f"/api/v1/evaluation-runs/{run_id}/results", headers=headers).json()["items"][0]
        assert cr["raw_output"] == "{not valid json"
        assert cr["schema_errors"] is not None
        fe_by_path = {fe["field_path"]: fe for fe in cr["field_evaluations"]}
        assert fe_by_path["$"]["passed"] is False
        assert fe_by_path["$"]["failure_reason"] == "schema_invalid"
        assert fe_by_path["total_amount"]["passed"] is False
        assert fe_by_path["total_amount"]["failure_reason"] == "missing"

        with session_factory() as db:
            rows = list(db.scalars(select(FieldEvaluation).where(FieldEvaluation.case_result_id == UUID(cr["id"]))))
            assert len(rows) == 2
    finally:
        engine.dispose()
