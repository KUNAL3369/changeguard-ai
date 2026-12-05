from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import MockLLMProvider
from app.adapters.storage import LocalStorage
from app.models.records import CaseResult, EvaluationRun, ReleaseDecision, ReleasePolicy
from app.worker.runner import WorkerRunner
from tests.test_cases import seed_case
from tests.test_datasets import create_set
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


def _run_mock(client, headers, p1, ds_id, wf_id, session_factory, storage, scripted):
    r_id = UUID(
        client.post(
            f"/api/v1/projects/{p1}/evaluation-runs",
            headers=headers,
            json={"dataset_version_id": ds_id, "workflow_version_id": wf_id},
        ).json()["id"]
    )
    assert (
        WorkerRunner(
            session_factory=session_factory,
            storage=storage,
            provider_factory=lambda _p, m: MockLLMProvider(
                model_identifier=m, scripted_responses=scripted
            ),
        ).run_once()
        is True
    )
    return r_id


def test_policy_crud_validation_snapshots_precedence_and_baseline_gate(
    client, m3_headers, local_storage: Path, setup_test_database
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner, foreign = uuid4(), uuid4()
        headers, foreign_headers = m3_headers(owner), m3_headers(foreign)
        p1, c1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [c1["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()
        storage = LocalStorage(local_storage, "x" * 32)

        ok_out = ['{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}']
        bad_out = ['{"fields":{"total_amount":{"value":"9.99"},"tax_amount":{"value":null}}}']
        err_out = [(False, "client_error", "400")]

        r_ok1 = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, ok_out)
        r_ok2 = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, ok_out)
        r_bad = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, bad_out)
        r_err = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, err_out)

        pol_url = f"/api/v1/projects/{p1}/release-policies"
        # Invalid rule payloads -> 422
        for bad_rules in (
            [{"type": "min_pass_rate", "on_fail": "fail", "value": 0.95}],
            [{"type": "min_pass_rate", "on_fail": "fail", "value": "1.05"}],
            [{"type": "min_pass_rate", "on_fail": "fail", "value": "NaN"}],
            [{"type": "min_pass_rate", "on_fail": "fail"}],
            [{"type": "no_critical_regression", "on_fail": "fail", "value": "0"}],
            [{"type": "unknown_rule", "on_fail": "fail"}],
        ):
            assert (
                client.post(
                    pol_url, headers=headers, json={"name": "Bad", "rules": bad_rules}
                ).status_code
                == 422
            )

        # Valid policies: empty rules, strict fail, review-only, disabled
        p_empty = client.post(
            pol_url, headers=headers, json={"name": "Empty", "rules": []}
        )
        assert p_empty.status_code == 201
        p_strict = client.post(
            pol_url,
            headers=headers,
            json={
                "name": "Strict",
                "rules": [
                    {"type": "no_critical_regression", "on_fail": "fail"},
                    {"type": "min_pass_rate", "on_fail": "fail", "value": "1.0"},
                    {"type": "max_execution_error_rate", "on_fail": "review", "value": "0"},
                    {"type": "schema_valid", "on_fail": "fail"},
                ],
            },
        )
        assert p_strict.status_code == 201
        p_disabled = client.post(
            pol_url,
            headers=headers,
            json={"name": "Disabled", "rules": [], "enabled": False},
        )
        assert p_disabled.status_code == 201

        # List & retrieve policy + foreign 404
        listed = client.get(pol_url, headers=headers)
        assert listed.status_code == 200 and listed.json()["total"] == 3
        assert client.get(f"/api/v1/release-policies/{p_strict.json()['id']}", headers=headers).status_code == 200
        assert client.get(pol_url, headers=foreign_headers).status_code == 404
        assert client.get(f"/api/v1/release-policies/{p_strict.json()['id']}", headers=foreign_headers).status_code == 404

        # 1. PASS comparison (ok1 -> ok2) with strict policy
        comp_pass = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": str(r_ok1), "candidate_run_id": str(r_ok2)},
        ).json()
        # Disabled policy rejected with 422
        assert (
            client.post(
                f"/api/v1/comparisons/{comp_pass['id']}/release-decision",
                headers=headers,
                json={"policy_id": p_disabled.json()["id"]},
            ).status_code
            == 422
        )
        dec_pass = client.post(
            f"/api/v1/comparisons/{comp_pass['id']}/release-decision",
            headers=headers,
            json={"policy_id": p_strict.json()["id"]},
        )
        assert dec_pass.status_code == 201
        assert dec_pass.json()["decision"] == "PASS"

        # Repeat same policy -> 200; different policy -> 409
        assert (
            client.post(
                f"/api/v1/comparisons/{comp_pass['id']}/release-decision",
                headers=headers,
                json={"policy_id": p_strict.json()["id"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/comparisons/{comp_pass['id']}/release-decision",
                headers=headers,
                json={"policy_id": p_empty.json()["id"]},
            ).status_code
            == 409
        )

        # 2. FAIL comparison (ok1 -> bad)
        comp_fail = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": str(r_ok1), "candidate_run_id": str(r_bad)},
        ).json()
        dec_fail = client.post(
            f"/api/v1/comparisons/{comp_fail['id']}/release-decision",
            headers=headers,
            json={"policy_id": p_strict.json()["id"]},
        )
        assert dec_fail.status_code == 201
        assert dec_fail.json()["decision"] == "FAIL"

        # Mutate ReleasePolicy via direct SQL; decision snapshot remains untouched
        with session_factory() as db:
            db.execute(
                update(ReleasePolicy)
                .where(ReleasePolicy.id == UUID(p_strict.json()["id"]))
                .values(name="Mutated Name", rules={"rules": []})
            )
            db.commit()
        fetched_dec = client.get(
            f"/api/v1/comparisons/{comp_pass['id']}/release-decision", headers=headers
        ).json()
        assert fetched_dec["policy_snapshot"]["name"] == "Strict"
        assert len(fetched_dec["policy_snapshot"]["rules"]) == 4

        # 3. Baseline-only execution error (err -> ok1) with empty policy: cannot PASS -> REVIEW_REQUIRED
        comp_base_err = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": str(r_err), "candidate_run_id": str(r_ok1)},
        ).json()
        dec_base_err = client.post(
            f"/api/v1/comparisons/{comp_base_err['id']}/release-decision",
            headers=headers,
            json={"policy_id": p_empty.json()["id"]},
        )
        assert dec_base_err.status_code == 201
        assert dec_base_err.json()["decision"] == "REVIEW_REQUIRED"
        assert any(
            r["name"] == "baseline_no_execution_errors" and r["passed"] is False
            for r in dec_base_err.json()["reasons"]
        )

        # 4. Missing result always FAILS even with empty policy
        r_missing = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, ok_out)
        with session_factory() as db:
            db.execute(update(CaseResult).where(CaseResult.run_id == r_missing).values(status="PENDING"))
            db.commit()
        comp_missing = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": str(r_ok1), "candidate_run_id": str(r_missing)},
        ).json()
        dec_missing = client.post(
            f"/api/v1/comparisons/{comp_missing['id']}/release-decision",
            headers=headers,
            json={"policy_id": p_empty.json()["id"]},
        )
        assert dec_missing.status_code == 201
        assert dec_missing.json()["decision"] == "FAIL"

        # Foreign policy rejected 404
        other_p = create_project(client, m3_headers, owner, "Other")["id"]
        other_pol = client.post(
            f"/api/v1/projects/{other_p}/release-policies",
            headers=headers,
            json={"name": "Foreign Pol", "rules": []},
        ).json()
        comp_ok_err = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": str(r_ok1), "candidate_run_id": str(r_err)},
        ).json()
        assert (
            client.post(
                f"/api/v1/comparisons/{comp_ok_err['id']}/release-decision",
                headers=headers,
                json={"policy_id": other_pol["id"]},
            ).status_code
            == 404
        )
    finally:
        engine.dispose()


def test_policy_decision_concurrency_rollback_and_archived_project(
    client, m3_headers, local_storage: Path, setup_test_database, monkeypatch
) -> None:
    session_factory, engine = _make_session_factory(setup_test_database)
    try:
        owner = uuid4()
        headers = m3_headers(owner)
        p1, c1 = seed_case(client, m3_headers, owner)
        ds1 = create_set(client, headers, p1, [c1["id"]]).json()
        wf1 = create_workflow(client, headers, p1).json()
        storage = LocalStorage(local_storage, "x" * 32)
        ok_out = ['{"fields":{"total_amount":{"value":"1.25"},"tax_amount":{"value":null}}}']
        r1 = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, ok_out)
        r2 = _run_mock(client, headers, p1, ds1["id"], wf1["id"], session_factory, storage, ok_out)
        comp = client.post(
            f"/api/v1/projects/{p1}/comparisons",
            headers=headers,
            json={"baseline_run_id": str(r1), "candidate_run_id": str(r2)},
        ).json()
        pol = client.post(
            f"/api/v1/projects/{p1}/release-policies",
            headers=headers,
            json={"name": "Gate", "rules": []},
        ).json()

        # Injected rollback leaves no decision
        original = Session.commit

        def fail_commit(self):
            if any(isinstance(o, ReleaseDecision) for o in self.new):
                raise SQLAlchemyError("simulated decision failure")
            return original(self)

        monkeypatch.setattr(Session, "commit", fail_commit)
        fail_resp = client.post(
            f"/api/v1/comparisons/{comp['id']}/release-decision",
            headers=headers,
            json={"policy_id": pol["id"]},
        )
        assert fail_resp.status_code == 503
        assert "simulated decision failure" not in fail_resp.text
        monkeypatch.undo()

        # Concurrent decision creation -> 201 and 200, single DB row
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(
                pool.map(
                    lambda _: client.post(
                        f"/api/v1/comparisons/{comp['id']}/release-decision",
                        headers=headers,
                        json={"policy_id": pol["id"]},
                    ),
                    range(2),
                )
            )
        assert sorted(r.status_code for r in replies) == [200, 201]

        with session_factory() as db:
            rows = list(
                db.scalars(
                    select(ReleaseDecision).where(ReleaseDecision.comparison_id == UUID(comp["id"]))
                )
            )
            assert len(rows) == 1
            with pytest.raises(IntegrityError), db.begin_nested():
                db.delete(db.get(ReleasePolicy, UUID(pol["id"])))
                db.flush()

        # Archive project: policy/decision reads work, writes rejected 404
        assert client.delete(f"/api/v1/projects/{p1}", headers=headers).status_code == 204
        assert client.get(f"/api/v1/projects/{p1}/release-policies", headers=headers).status_code == 200
        assert (
            client.post(
                f"/api/v1/projects/{p1}/release-policies",
                headers=headers,
                json={"name": "Blocked", "rules": []},
            ).status_code
            == 404
        )
    finally:
        engine.dispose()
