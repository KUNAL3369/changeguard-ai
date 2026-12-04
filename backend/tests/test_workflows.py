import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.records import Project, WorkflowVersion
from app.services import workflows
from tests.test_projects import create as create_project

SAMPLE_SCHEMA = {
    "type": "object",
    "properties": {"fields": {"type": "object"}},
    "required": ["fields"],
}

SAMPLE_CONFIG = {
    "temperature": 0,
    "max_output_tokens": 2048,
}


def workflow_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "Invoice Extraction v1",
        "provider": "mock",
        "model_identifier": "deterministic-test-model",
        "prompt_template": "Extract the requested invoice fields and return JSON.",
        "extraction_schema": SAMPLE_SCHEMA,
        "config": SAMPLE_CONFIG,
        "notes": "Initial extraction workflow",
    }
    payload.update(overrides)
    return payload


def create_workflow(client, headers, target_project_id: str, **overrides: object):
    return client.post(
        f"/api/v1/projects/{target_project_id}/workflow-versions",
        headers=headers,
        json=workflow_payload(**overrides),
    )


# ---------------------------------------------------------------------------
# Category A — Database model
# ---------------------------------------------------------------------------


def test_workflow_model_constraints_indexes_and_utc(db_session: Session) -> None:
    db = db_session
    project = Project(owner_id=uuid4(), name="WF Model Project", document_type="invoice")
    other_project = Project(owner_id=uuid4(), name="WF Other Project", document_type="invoice")
    db.add_all([project, other_project])
    db.flush()

    prompt = "Extract invoice fields"
    wf1 = WorkflowVersion(
        project_id=project.id,
        version_number=1,
        name="v1",
        provider="mock",
        model_identifier="m1",
        prompt_template=prompt,
        prompt_hash=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        extraction_schema=SAMPLE_SCHEMA,
        config=SAMPLE_CONFIG,
    )
    db.add(wf1)
    db.flush()
    db.expire_all()

    loaded = db.get(WorkflowVersion, wf1.id)
    assert loaded is not None
    assert isinstance(loaded.id, UUID)
    assert loaded.project_id == project.id
    assert loaded.is_baseline is False
    assert loaded.notes is None
    assert loaded.created_at.utcoffset() == timedelta(0)

    # Restrictive FK prevents deleting referenced project
    with pytest.raises(IntegrityError), db.begin_nested():
        db.delete(project)
        db.flush()

    # Non-existent project FK rejected
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            WorkflowVersion(
                project_id=uuid4(),
                version_number=1,
                name="orphan",
                provider="mock",
                model_identifier="m1",
                prompt_template=prompt,
                prompt_hash=loaded.prompt_hash,
                extraction_schema=SAMPLE_SCHEMA,
                config=SAMPLE_CONFIG,
            )
        )
        db.flush()

    # Positive version_number check constraint
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            WorkflowVersion(
                project_id=project.id,
                version_number=0,
                name="zero",
                provider="mock",
                model_identifier="m1",
                prompt_template=prompt,
                prompt_hash=loaded.prompt_hash,
                extraction_schema=SAMPLE_SCHEMA,
                config=SAMPLE_CONFIG,
            )
        )
        db.flush()

    # Unique (project_id, version_number) constraint
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            WorkflowVersion(
                project_id=project.id,
                version_number=1,
                name="dup",
                provider="mock",
                model_identifier="m1",
                prompt_template=prompt,
                prompt_hash=loaded.prompt_hash,
                extraction_schema=SAMPLE_SCHEMA,
                config=SAMPLE_CONFIG,
            )
        )
        db.flush()

    # Required non-null column enforcement
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            WorkflowVersion(
                project_id=project.id,
                version_number=2,
                name=None,  # type: ignore[arg-type]
                provider="mock",
                model_identifier="m1",
                prompt_template=prompt,
                prompt_hash=loaded.prompt_hash,
                extraction_schema=SAMPLE_SCHEMA,
                config=SAMPLE_CONFIG,
            )
        )
        db.flush()

    # Partial unique baseline index: multiple False allowed, at most one True per project
    wf2 = WorkflowVersion(
        project_id=project.id,
        version_number=2,
        name="v2",
        provider="mock",
        model_identifier="m1",
        prompt_template=prompt,
        prompt_hash=loaded.prompt_hash,
        extraction_schema=SAMPLE_SCHEMA,
        config=SAMPLE_CONFIG,
        is_baseline=True,
    )
    db.add(wf2)
    db.flush()

    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            WorkflowVersion(
                project_id=project.id,
                version_number=3,
                name="v3",
                provider="mock",
                model_identifier="m1",
                prompt_template=prompt,
                prompt_hash=loaded.prompt_hash,
                extraction_schema=SAMPLE_SCHEMA,
                config=SAMPLE_CONFIG,
                is_baseline=True,
            )
        )
        db.flush()

    # Different project can have its own baseline
    other_wf = WorkflowVersion(
        project_id=other_project.id,
        version_number=1,
        name="other-v1",
        provider="mock",
        model_identifier="m1",
        prompt_template=prompt,
        prompt_hash=loaded.prompt_hash,
        extraction_schema=SAMPLE_SCHEMA,
        config=SAMPLE_CONFIG,
        is_baseline=True,
    )
    db.add(other_wf)
    db.flush()

    indexes = {idx["name"]: idx for idx in inspect(db.get_bind()).get_indexes("workflow_versions")}
    assert "ix_workflow_versions_project_id" in indexes
    assert "uq_workflow_versions_project_baseline" in indexes
    assert indexes["uq_workflow_versions_project_baseline"]["unique"] is True


# ---------------------------------------------------------------------------
# Category B — Workflow creation & validation
# ---------------------------------------------------------------------------


def test_workflow_creation_and_project_scoped_numbering(client, m3_headers) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_a = create_project(client, m3_headers, owner, "Project A")["id"]
    project_b = create_project(client, m3_headers, owner, "Project B")["id"]

    first = create_workflow(client, headers, project_a, name="  Workflow 1  ")
    assert first.status_code == 201, first.text
    data1 = first.json()
    assert data1["version_number"] == 1
    assert data1["name"] == "Workflow 1"
    assert data1["project_id"] == project_a
    assert data1["is_baseline"] is False
    assert UUID(data1["id"])
    assert data1["created_at"]

    second = create_workflow(client, headers, project_a, name="Workflow 2")
    assert second.status_code == 201
    assert second.json()["version_number"] == 2

    other_first = create_workflow(client, headers, project_b, name="Project B v1")
    assert other_first.status_code == 201
    assert other_first.json()["version_number"] == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 121},
        {"name": "bad\x00name"},
        {"provider": ""},
        {"provider": "bad provider"},
        {"model_identifier": ""},
        {"model_identifier": "bad\nmodel"},
        {"prompt_template": ""},
        {"prompt_template": "   \n\t  "},
        {"prompt_template": "bad\x00prompt"},
        {"extraction_schema": {"type": "invalid_type"}},
        {"extraction_schema": "not-an-object"},
        {"extraction_schema": {"$ref": "https://evil.example/schema.json"}},
        {"extraction_schema": {"properties": {"x": {"$dynamicRef": "http://evil.example/a"}}}},
        {"extraction_schema": {"type": "object", "title": "bad\x00title"}},
        {"config": {"temperature": -0.1}},
        {"config": {"temperature": 2.1}},
        {"config": {"temperature": True}},
        {"config": {"max_output_tokens": 0}},
        {"config": {"max_output_tokens": 10.5}},
        {"config": {"max_output_tokens": True}},
        {"config": {"timeout_seconds": 0}},
        {"config": {"timeout_seconds": 601}},
        {"config": {"max_retries": -1}},
        {"config": {"max_retries": 6}},
        {"config": {"temperature": None}},
        {"unexpected_field": "nope"},
        {"id": str(uuid4())},
        {"project_id": str(uuid4())},
        {"version_number": 99},
        {"prompt_hash": "a" * 64},
        {"is_baseline": True},
        {"created_at": "2026-01-01T00:00:00Z"},
    ],
)
def test_workflow_creation_rejects_invalid_and_immutable_inputs(
    client, m3_headers, overrides: dict[str, object]
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]
    response = create_workflow(client, headers, project_id, **overrides)
    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "validation_error", "message": "Invalid request", "details": {}}
    }


# ---------------------------------------------------------------------------
# Category C — Deterministic prompt hashing
# ---------------------------------------------------------------------------


def test_deterministic_prompt_hashing_and_sensitivity(
    client, m3_headers, db_session: Session
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]

    prompt_a = "Extract\n\u00e9l\u00e8ve \u20ac100  total"
    prompt_b = "Extract\n\u00e9l\u00e8ve \u20ac100 total"
    prompt_crlf = "Extract\r\n\u00e9l\u00e8ve \u20ac100  total"

    r1 = create_workflow(client, headers, project_id, prompt_template=prompt_a)
    r2 = create_workflow(client, headers, project_id, prompt_template=prompt_a)
    r3 = create_workflow(client, headers, project_id, prompt_template=prompt_b)
    r4 = create_workflow(client, headers, project_id, prompt_template=prompt_crlf)

    assert r1.status_code == r2.status_code == r3.status_code == r4.status_code == 201
    h1 = r1.json()["prompt_hash"]
    h2 = r2.json()["prompt_hash"]
    h3 = r3.json()["prompt_hash"]
    h4 = r4.json()["prompt_hash"]

    expected_a = hashlib.sha256(prompt_a.encode("utf-8")).hexdigest()
    assert len(h1) == 64
    assert h1 == expected_a
    assert h1 == h2
    assert h1 != h3
    assert h1 != h4

    db_row = db_session.get(WorkflowVersion, UUID(r1.json()["id"]))
    assert db_row is not None
    assert db_row.prompt_hash == expected_a

    # Client cannot override prompt_hash
    override_resp = create_workflow(client, headers, project_id, prompt_hash="0" * 64)
    assert override_resp.status_code == 422


# ---------------------------------------------------------------------------
# Category D — Authentication and ownership
# ---------------------------------------------------------------------------


def test_auth_ownership_pagination_and_archived_project_rules(client, m3_headers) -> None:
    owner, foreign = uuid4(), uuid4()
    owner_headers = m3_headers(owner)
    foreign_headers = m3_headers(foreign)

    project_id = create_project(client, m3_headers, owner)["id"]
    wf1 = create_workflow(client, owner_headers, project_id, name="WF 1").json()
    wf2 = create_workflow(client, owner_headers, project_id, name="WF 2").json()
    wf3 = create_workflow(client, owner_headers, project_id, name="WF 3").json()

    list_url = f"/api/v1/projects/{project_id}/workflow-versions"
    item_url = f"/api/v1/workflow-versions/{wf1['id']}"
    baseline_url = f"{item_url}/mark-baseline"

    # Unauthenticated -> 401
    assert client.post(list_url, json=workflow_payload()).status_code == 401
    assert client.get(list_url).status_code == 401
    assert client.get(item_url).status_code == 401
    assert client.post(baseline_url).status_code == 401

    # Invalid bearer token -> 401
    bad_headers = {"Authorization": "Bearer invalid.jwt.token"}
    assert client.post(list_url, headers=bad_headers, json=workflow_payload()).status_code == 401
    assert client.get(list_url, headers=bad_headers).status_code == 401
    assert client.get(item_url, headers=bad_headers).status_code == 401
    assert client.post(baseline_url, headers=bad_headers).status_code == 401

    # Owner list + pagination + order by version_number
    full_list = client.get(list_url, headers=owner_headers)
    assert full_list.status_code == 200
    assert full_list.json() == {"items": [wf1, wf2, wf3], "total": 3}

    paged = client.get(f"{list_url}?limit=1&offset=1", headers=owner_headers)
    assert paged.status_code == 200
    assert paged.json() == {"items": [wf2], "total": 3}

    # Owner retrieve
    fetched = client.get(item_url, headers=owner_headers)
    assert fetched.status_code == 200
    assert fetched.json() == wf1

    # Foreign owner receives 404 everywhere (matching missing UUID)
    missing_id = uuid4()
    assert client.post(list_url, headers=foreign_headers, json=workflow_payload()).status_code == 404
    assert client.get(list_url, headers=foreign_headers).status_code == 404
    assert client.get(item_url, headers=foreign_headers).status_code == 404
    assert client.post(baseline_url, headers=foreign_headers).status_code == 404
    assert (
        client.get(f"/api/v1/workflow-versions/{missing_id}", headers=owner_headers).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/workflow-versions/{missing_id}/mark-baseline", headers=owner_headers
        ).status_code
        == 404
    )

    # Archive project: reads allowed for owner, writes rejected with 404
    assert client.delete(f"/api/v1/projects/{project_id}", headers=owner_headers).status_code == 204
    assert client.get(list_url, headers=owner_headers).status_code == 200
    assert client.get(item_url, headers=owner_headers).status_code == 200
    assert create_workflow(client, owner_headers, project_id).status_code == 404
    assert client.post(baseline_url, headers=owner_headers).status_code == 404


# ---------------------------------------------------------------------------
# Category E & F — Baseline management & version immutability
# ---------------------------------------------------------------------------


def test_baseline_management_and_immutability(client, m3_headers) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_a = create_project(client, m3_headers, owner, "Project A")["id"]
    project_b = create_project(client, m3_headers, owner, "Project B")["id"]

    a1 = create_workflow(client, headers, project_a, name="A v1", prompt_template="Prompt A1").json()
    a2 = create_workflow(client, headers, project_a, name="A v2", prompt_template="Prompt A2").json()
    b1 = create_workflow(client, headers, project_b, name="B v1", prompt_template="Prompt B1").json()

    # No generic PATCH or DELETE endpoints
    assert (
        client.patch(
            f"/api/v1/workflow-versions/{a1['id']}", headers=headers, json={"name": "hacked"}
        ).status_code
        == 405
    )
    assert client.delete(f"/api/v1/workflow-versions/{a1['id']}", headers=headers).status_code == 405

    # Mark a1 baseline
    m1 = client.post(f"/api/v1/workflow-versions/{a1['id']}/mark-baseline", headers=headers)
    assert m1.status_code == 200
    assert m1.json()["is_baseline"] is True

    # Idempotent repeat mark
    m1_again = client.post(f"/api/v1/workflow-versions/{a1['id']}/mark-baseline", headers=headers)
    assert m1_again.status_code == 200
    assert m1_again.json()["is_baseline"] is True

    # Mark b1 baseline in project B (independent)
    mb = client.post(f"/api/v1/workflow-versions/{b1['id']}/mark-baseline", headers=headers)
    assert mb.status_code == 200
    assert mb.json()["is_baseline"] is True

    # Switch project A baseline to a2 -> a1 cleared, b1 untouched, immutable fields preserved
    m2 = client.post(f"/api/v1/workflow-versions/{a2['id']}/mark-baseline", headers=headers)
    assert m2.status_code == 200
    assert m2.json()["is_baseline"] is True

    a1_after = client.get(f"/api/v1/workflow-versions/{a1['id']}", headers=headers).json()
    assert a1_after["is_baseline"] is False
    for field in (
        "id",
        "project_id",
        "version_number",
        "name",
        "provider",
        "model_identifier",
        "prompt_template",
        "prompt_hash",
        "extraction_schema",
        "config",
        "notes",
        "created_at",
    ):
        assert a1_after[field] == a1[field]

    # Project B baseline untouched
    b1_after = client.get(f"/api/v1/workflow-versions/{b1['id']}", headers=headers).json()
    assert b1_after["is_baseline"] is True

    # Creating a3 leaves a1 and a2 unchanged
    a3 = create_workflow(client, headers, project_a, name="A v3", prompt_template="Prompt A3")
    assert a3.status_code == 201
    assert (
        client.get(f"/api/v1/workflow-versions/{a2['id']}", headers=headers).json()["is_baseline"]
        is True
    )


# ---------------------------------------------------------------------------
# Category G — Concurrency and transactions
# ---------------------------------------------------------------------------


def test_concurrent_workflow_creation_and_baseline_selection(
    client, m3_headers, db_session: Session
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        created = list(
            pool.map(
                lambda i: create_workflow(client, headers, project_id, name=f"Concurrent {i}"),
                range(4),
            )
        )
    assert [r.status_code for r in created] == [201, 201, 201, 201]
    assert sorted(r.json()["version_number"] for r in created) == [1, 2, 3, 4]

    wf_ids = [r.json()["id"] for r in created]
    with ThreadPoolExecutor(max_workers=4) as pool:
        marked = list(
            pool.map(
                lambda wid: client.post(
                    f"/api/v1/workflow-versions/{wid}/mark-baseline", headers=headers
                ),
                wf_ids,
            )
        )
    assert [r.status_code for r in marked] == [200, 200, 200, 200]

    baselines = list(
        db_session.scalars(
            select(WorkflowVersion).where(
                WorkflowVersion.project_id == UUID(project_id),
                WorkflowVersion.is_baseline.is_(True),
            )
        )
    )
    assert len(baselines) == 1


def test_failed_commits_roll_back_cleanly(
    client, m3_headers, db_session: Session, monkeypatch
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]
    wf1 = create_workflow(client, headers, project_id, name="Baseline 1").json()
    wf2 = create_workflow(client, headers, project_id, name="Baseline 2").json()
    assert (
        client.post(
            f"/api/v1/workflow-versions/{wf1['id']}/mark-baseline", headers=headers
        ).status_code
        == 200
    )

    original = Session.commit

    def fail_on_workflow_commit(self):
        if any(isinstance(obj, WorkflowVersion) for obj in (*self.new, *self.dirty)):
            raise SQLAlchemyError("simulated workflow db failure")
        return original(self)

    monkeypatch.setattr(Session, "commit", fail_on_workflow_commit)

    failed_create = create_workflow(client, headers, project_id, name="Should Rollback")
    assert failed_create.status_code == 503
    assert failed_create.json() == {
        "error": {
            "code": "database_unavailable",
            "message": "Database operation failed",
            "details": {},
        }
    }
    assert "simulated workflow db failure" not in failed_create.text

    failed_baseline = client.post(
        f"/api/v1/workflow-versions/{wf2['id']}/mark-baseline", headers=headers
    )
    assert failed_baseline.status_code == 503
    assert "simulated workflow db failure" not in failed_baseline.text

    monkeypatch.undo()

    # Verify only wf1 and wf2 exist, and wf1 is still the sole baseline
    rows = list(
        db_session.scalars(
            select(WorkflowVersion)
            .where(WorkflowVersion.project_id == UUID(project_id))
            .order_by(WorkflowVersion.version_number)
        )
    )
    assert [str(r.id) for r in rows] == [wf1["id"], wf2["id"]]
    assert [r.is_baseline for r in rows] == [True, False]


# ---------------------------------------------------------------------------
# Category H — Security
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_config",
    [
        {"api_key": "sk-secret"},
        {"password": "secret-password"},
        {"secret": "top-secret"},
        {"token": "tok-123"},
        {"bearer_token": "bt-123"},
        {"authorization": "Bearer abc"},
        {"access_key": "ak-123"},
        {"private_key": "pk-123"},
        {"credentials": {"user": "a"}},
        {"temperature": 0, "nested": {"api_key": "sk-nested"}},
        {"unsupported_param": 123},
    ],
)
def test_security_rejects_credentials_and_unsupported_config(
    client, m3_headers, bad_config: dict[str, object]
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]

    resp = create_workflow(client, headers, project_id, config=bad_config)
    assert resp.status_code == 422
    assert resp.json() == {
        "error": {"code": "validation_error", "message": "Invalid request", "details": {}}
    }
    assert "sk-secret" not in resp.text
    assert "secret-password" not in resp.text
    assert "sk-nested" not in resp.text

    # Service-level defensive check also rejects nested or credential keys directly
    with pytest.raises(ValueError):
        workflows.validate_workflow_config(bad_config)


def test_validation_errors_do_not_echo_prompt_and_logs_do_not_log_prompts(
    client, m3_headers, caplog
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]
    sensitive_prompt = "CONFIDENTIAL_PROMPT_MARKER_987654"

    with caplog.at_level(logging.INFO):
        bad = create_workflow(
            client,
            headers,
            project_id,
            prompt_template=sensitive_prompt,
            config={"temperature": 99},
        )
        assert bad.status_code == 422
        assert sensitive_prompt not in bad.text

        ok = create_workflow(client, headers, project_id, prompt_template=sensitive_prompt)
        assert ok.status_code == 201

    assert sensitive_prompt not in caplog.text
