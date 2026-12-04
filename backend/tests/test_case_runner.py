import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pypdf import PdfWriter
from sqlalchemy.orm import Session

from app.adapters.llm import MockLLMProvider, ReplayLLMProvider
from app.adapters.pdf import PypdfTextExtractor
from app.adapters.storage import LocalStorage
from app.services.case_runner import (
    CaseRunnerScopeError,
    load_case_execution_input,
    run_single_case,
)
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_projects import create as create_project
from tests.test_workflows import SAMPLE_SCHEMA, create_workflow

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_case_runner_mock_replay_pinned_expected_and_evidence(
    client, m3_headers, local_storage: Path, db_session: Session, tmp_path: Path
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id, case_row = seed_case(client, m3_headers, owner)
    dataset = create_set(client, headers, project_id, [case_row["id"]]).json()

    # Update expected output AFTER dataset creation; runner must still use pinned v1!
    assert (
        client.put(
            f"/api/v1/test-cases/{case_row['id']}/expected",
            headers=headers,
            json={"expected": {"total_amount": "999.00", "tax_amount": None}},
        ).status_code
        == 201
    )

    wf = create_workflow(client, headers, project_id).json()
    case_input = load_case_execution_input(
        db_session,
        project_id=UUID(project_id),
        dataset_version_id=UUID(dataset["id"]),
        workflow_version_id=UUID(wf["id"]),
        test_case_id=UUID(case_row["id"]),
    )
    assert case_input.expected_json == {"total_amount": "1.25", "tax_amount": None}

    storage = LocalStorage(local_storage, "x" * 32)
    extractor = PypdfTextExtractor()

    # Mock success with explicit null, verified evidence, and wrong-page evidence
    raw = (
        '{"fields":{'
        '"total_amount":{"value":1.25,"page":1,"quote":"Total 1.25"},'
        '"tax_amount":{"value":null,"page":null,"quote":null}'
        "}}"
    )
    mock = MockLLMProvider(default_output=raw)
    outcome = run_single_case(
        case_input,
        storage=storage,
        pdf_extractor=extractor,
        provider=mock,
        pricing={("mock", "deterministic-test-model"): (Decimal("1.00"), Decimal("2.00"))},
    )
    assert outcome.status == "SUCCEEDED"
    assert outcome.raw_text == raw
    assert outcome.normalized_fields == {"total_amount": "1.25", "tax_amount": None}
    assert outcome.evidence["total_amount"].verified is False  # seed_case PDF has "Invoice" only
    assert outcome.evidence["tax_amount"].verified is None  # no evidence invented
    assert outcome.estimated_cost == Decimal("0.00005")

    # Replay against a real committed Layout E PDF (page 2 total)
    inv22_bytes = (BACKEND_DIR / "sample_data" / "pdfs" / "inv-022.pdf").read_bytes()
    inv22_sha = hashlib.sha256(inv22_bytes).hexdigest()
    rec_root = tmp_path / "sample_data" / "recordings"
    rec_root.mkdir(parents=True)
    inv22_raw = json.dumps(
        {
            "fields": {
                "total_amount": {"value": "100.00", "page": 2, "quote": "Page 2"},
                "wrong_page": {"value": "100.00", "page": 1, "quote": "Page 2"},
            }
        }
    )
    (rec_root / "e22.json").write_text(
        json.dumps({"meta": {"hand_authored": True}, "outputs": {inv22_sha: inv22_raw}}),
        encoding="utf-8",
    )
    storage.put("b" * 32 + ".pdf", BytesIO(inv22_bytes), len(inv22_bytes))
    replay_input = load_case_execution_input(
        db_session,
        project_id=UUID(project_id),
        dataset_version_id=UUID(dataset["id"]),
        workflow_version_id=UUID(wf["id"]),
        test_case_id=UUID(case_row["id"]),
    )
    replay_case = replace(
        replay_input,
        storage_key="b" * 32 + ".pdf",
        document_sha256=inv22_sha,
        workflow_config={"recording": "sample_data/recordings/e22.json"},
    )
    replay_outcome = run_single_case(
        replay_case,
        storage=storage,
        pdf_extractor=extractor,
        provider=ReplayLLMProvider(recordings_root=rec_root),
    )
    assert replay_outcome.status == "SUCCEEDED"
    assert replay_outcome.evidence["total_amount"].verified is True
    assert replay_outcome.evidence["wrong_page"].verified is False
    assert replay_outcome.estimated_cost is None


def test_case_runner_quality_errors_execution_errors_and_retries(
    client, m3_headers, local_storage: Path, db_session: Session
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id, case_row = seed_case(client, m3_headers, owner)
    dataset = create_set(client, headers, project_id, [case_row["id"]]).json()
    wf = create_workflow(client, headers, project_id).json()
    case_input = load_case_execution_input(
        db_session,
        project_id=UUID(project_id),
        dataset_version_id=UUID(dataset["id"]),
        workflow_version_id=UUID(wf["id"]),
        test_case_id=UUID(case_row["id"]),
    )
    storage = LocalStorage(local_storage, "x" * 32)
    extractor = PypdfTextExtractor()

    # Invalid JSON -> SUCCEEDED with parse_error (not worker crash)
    bad_json_outcome = run_single_case(
        case_input,
        storage=storage,
        pdf_extractor=extractor,
        provider=MockLLMProvider(default_output="{broken json"),
    )
    assert bad_json_outcome.status == "SUCCEEDED"
    assert bad_json_outcome.raw_text == "{broken json"
    assert bad_json_outcome.parse_error is not None

    # Schema-invalid -> SUCCEEDED with schema_errors
    strict_case = replace(
        case_input,
        extraction_schema={**SAMPLE_SCHEMA, "additionalProperties": False},
    )
    schema_bad = run_single_case(
        strict_case,
        storage=storage,
        pdf_extractor=extractor,
        provider=MockLLMProvider(default_output='{"fields":{"a":{"value":1}},"extra":true}'),
    )
    assert schema_bad.status == "SUCCEEDED"
    assert len(schema_bad.schema_errors) >= 1

    # Provider 429 -> success on retry
    sleeps: list[float] = []
    retry_ok = run_single_case(
        case_input,
        storage=storage,
        pdf_extractor=extractor,
        provider=MockLLMProvider(
            scripted_responses=[
                (True, "rate_limit", "429"),
                '{"fields":{"total_amount":{"value":"1.25"}}}',
            ],
            sleeper=sleeps.append,
        ),
    )
    assert retry_ok.status == "SUCCEEDED"
    assert len(retry_ok.attempts) == 2
    assert sleeps == [0.5]

    # Timeout exhausted -> EXECUTION_ERROR
    timeout_err = run_single_case(
        case_input,
        storage=storage,
        pdf_extractor=extractor,
        provider=MockLLMProvider(
            scripted_responses=[
                (True, "timeout", "t1"),
                (True, "timeout", "t2"),
                (True, "timeout", "t3"),
            ],
            sleeper=lambda _: None,
        ),
    )
    assert timeout_err.status == "EXECUTION_ERROR"
    assert len(timeout_err.attempts) == 3

    # No-text-layer PDF -> EXECUTION_ERROR
    blank_writer = PdfWriter()
    blank_writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    blank_writer.write(buf)
    blank_bytes = buf.getvalue()
    storage.put("c" * 32 + ".pdf", BytesIO(blank_bytes), len(blank_bytes))
    no_text_case = replace(case_input, storage_key="c" * 32 + ".pdf")
    no_text_res = run_single_case(
        no_text_case,
        storage=storage,
        pdf_extractor=extractor,
        provider=MockLLMProvider(default_output='{"fields":{}}'),
    )
    assert no_text_res.status == "EXECUTION_ERROR"
    assert no_text_res.execution_error is not None and "no_text_layer" in no_text_res.execution_error


def test_case_runner_rejects_cross_project_resources(
    client, m3_headers, local_storage: Path, db_session: Session
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    p1, case1 = seed_case(client, m3_headers, owner)
    ds1 = create_set(client, headers, p1, [case1["id"]]).json()
    p2 = create_project(client, m3_headers, owner, "Other")["id"]
    wf2 = create_workflow(client, headers, p2).json()

    with pytest.raises(CaseRunnerScopeError):
        load_case_execution_input(
            db_session,
            project_id=UUID(p1),
            dataset_version_id=UUID(ds1["id"]),
            workflow_version_id=UUID(wf2["id"]),
            test_case_id=UUID(case1["id"]),
        )
