from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.records import CaseResult, EvaluationRun
from tests.test_cases import seed_case
from tests.test_datasets import create_set
from tests.test_projects import create as create_project
from tests.test_workflows import create_workflow


def test_run_and_case_result_constraints_and_indexes(
    client, m3_headers, local_storage, db_session: Session
) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    p1, case1 = seed_case(client, m3_headers, owner)
    ds1 = create_set(client, headers, p1, [case1["id"]]).json()
    wf1 = create_workflow(client, headers, p1).json()

    p2 = create_project(client, m3_headers, owner, "Other")["id"]
    wf2 = create_workflow(client, headers, p2).json()

    run = EvaluationRun(
        project_id=UUID(p1),
        dataset_version_id=UUID(ds1["id"]),
        workflow_version_id=UUID(wf1["id"]),
        status="PENDING",
        total_cases=1,
        evaluator_version="0.1.0",
        app_version="0.1.0",
    )
    db_session.add(run)
    db_session.flush()
    db_session.expire_all()

    loaded_run = db_session.get(EvaluationRun, run.id)
    assert loaded_run is not None
    assert loaded_run.created_at.utcoffset() == timedelta(0)

    # Cross-project workflow FK rejected
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            EvaluationRun(
                project_id=UUID(p1),
                dataset_version_id=UUID(ds1["id"]),
                workflow_version_id=UUID(wf2["id"]),
                status="PENDING",
                total_cases=1,
                evaluator_version="0.1.0",
                app_version="0.1.0",
            )
        )
        db_session.flush()

    # Invalid status and negative counter rejected
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            EvaluationRun(
                project_id=UUID(p1),
                dataset_version_id=UUID(ds1["id"]),
                workflow_version_id=UUID(wf1["id"]),
                status="BOGUS",
                total_cases=1,
                evaluator_version="0.1.0",
                app_version="0.1.0",
            )
        )
        db_session.flush()

    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            EvaluationRun(
                project_id=UUID(p1),
                dataset_version_id=UUID(ds1["id"]),
                workflow_version_id=UUID(wf1["id"]),
                status="PENDING",
                total_cases=-1,
                evaluator_version="0.1.0",
                app_version="0.1.0",
            )
        )
        db_session.flush()

    # CaseResult unique (run_id, test_case_id) and status check
    cr = CaseResult(run_id=run.id, test_case_id=UUID(case1["id"]), status="PENDING")
    db_session.add(cr)
    db_session.flush()

    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            CaseResult(run_id=run.id, test_case_id=UUID(case1["id"]), status="PENDING")
        )
        db_session.flush()

    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.delete(run)
        db_session.flush()

    inspector = inspect(db_session.get_bind())
    run_indexes = {idx["name"] for idx in inspector.get_indexes("evaluation_runs")}
    assert "ix_evaluation_runs_project_id" in run_indexes
    assert "ix_evaluation_runs_status_created" in run_indexes
    assert "ix_evaluation_runs_status_heartbeat" in run_indexes
