from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from app.models.records import CaseRecord, Document, ExpectedOutput, Project


def project(db: Session) -> Project:
    row = Project(owner_id=uuid4(), name="Owned project", document_type="invoice")
    db.add(row)
    db.flush()
    return row


def document(db: Session, project_id, **override: object) -> Document:
    values = {
        "project_id": project_id,
        "original_filename": "invoice.pdf",
        "storage_key": uuid4().hex,
        "sha256": uuid4().hex * 2,
        "size_bytes": 50,
        "page_count": 1,
        "content_type": "application/pdf",
        **override,
    }
    row = Document(**values)
    db.add(row)
    db.flush()
    return row


def test_migration_round_trip_and_metadata_match(db_session: Session) -> None:
    engine = db_session.get_bind()
    assert engine.url.database.endswith("_test")
    config = Config("alembic.ini")
    head = ScriptDirectory.from_config(config).get_current_head()
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            config.attributes["connection"] = connection
            context = MigrationContext.configure(connection)
            assert context.get_current_heads() == (head,)
            assert compare_metadata(context, Project.metadata) == []
            command.downgrade(config, "22c2abd61d28")
            assert context.get_current_heads() == ("22c2abd61d28",)
            assert set(inspect(connection).get_table_names()) == {"alembic_version"}
            command.upgrade(config, "head")
            assert context.get_current_heads() == (head,)
            assert compare_metadata(context, Project.metadata) == []
        finally:
            transaction.rollback()


def test_uuid_timestamp_jsonb_and_restrictive_relationships(db_session: Session) -> None:
    db = db_session
    p = project(db)
    d = document(db, p.id)
    case = CaseRecord(project_id=p.id, document_id=d.id, name="Invoice", tags=["hard"])
    db.add(case)
    db.flush()
    expected = ExpectedOutput(test_case_id=case.id, version=1, expected_json={"tax_amount": None})
    db.add(expected)
    db.flush()
    key = expected.id
    db.expire_all()
    assert db.get(ExpectedOutput, key).expected_json == {"tax_amount": None}
    assert db.get(Project, p.id).created_at.utcoffset() == timedelta(0)
    assert db.get(CaseRecord, case.id).tags == ["hard"]
    assert db.get(Document, d.id).project_id == p.id
    with pytest.raises(IntegrityError), db.begin_nested():
        db.delete(d)
        db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(ExpectedOutput(test_case_id=case.id, version=1, expected_json={}))
        db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(ExpectedOutput(test_case_id=case.id, version=0, expected_json={}))
        db.flush()
    assert db.get(ExpectedOutput, key) is not None


def test_same_project_document_foreign_key_and_duplicate_digest(db_session: Session) -> None:
    db = db_session
    p = project(db)
    owner_project = project(db)
    d = document(db, p.id)
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(CaseRecord(project_id=owner_project.id, document_id=d.id, name="Foreign", tags=[]))
        db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        document(db, p.id, sha256=d.sha256)
    permitted = document(db, owner_project.id, sha256=d.sha256)
    assert permitted.sha256 == d.sha256


@pytest.mark.parametrize("column", ["size_bytes", "page_count"])
def test_document_positive_counts(db_session: Session, column: str) -> None:
    p = project(db_session)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        document(db_session, p.id, **{column: 0})
