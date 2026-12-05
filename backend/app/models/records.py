from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("project_id", "sha256", name="uq_documents_project_hash"),
        UniqueConstraint("project_id", "id", name="uq_documents_project_document"),
        CheckConstraint("size_bytes > 0", name="positive_size"),
        CheckConstraint("page_count > 0", name="positive_pages"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    original_filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(120), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CaseRecord(Base):
    __tablename__ = "test_cases"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_test_cases_project_case"),
        ForeignKeyConstraint(
            ["project_id", "document_id"],
            ["documents.project_id", "documents.id"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    document_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(120))
    tags: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExpectedOutput(Base):
    __tablename__ = "expected_outputs"
    __table_args__ = (
        UniqueConstraint("test_case_id", "id", name="uq_expected_outputs_case_output"),
        UniqueConstraint("test_case_id", "version", name="uq_expected_outputs_case_version"),
        CheckConstraint("version > 0", name="positive_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    test_case_id: Mapped[UUID] = mapped_column(ForeignKey("test_cases.id", ondelete="RESTRICT"))
    version: Mapped[int]
    expected_json: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "version_number", name="uq_dataset_versions_project_version"
        ),
        UniqueConstraint("project_id", "id", name="uq_dataset_versions_project_dataset"),
        CheckConstraint("version_number > 0", name="positive_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    version_number: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    field_specs: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[UUID]


class DatasetCase(Base):
    __tablename__ = "dataset_version_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "test_case_id"],
            ["test_cases.project_id", "test_cases.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["test_case_id", "expected_output_id"],
            ["expected_outputs.test_case_id", "expected_outputs.id"],
            ondelete="RESTRICT",
        ),
    )

    dataset_version_id: Mapped[UUID] = mapped_column(primary_key=True)
    test_case_id: Mapped[UUID] = mapped_column(primary_key=True)
    expected_output_id: Mapped[UUID]
    project_id: Mapped[UUID]


class WorkflowVersion(Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "version_number", name="uq_workflow_versions_project_version"
        ),
        UniqueConstraint("project_id", "id", name="uq_workflow_versions_project_workflow"),
        CheckConstraint("version_number > 0", name="positive_version"),
        Index(
            "uq_workflow_versions_project_baseline",
            "project_id",
            unique=True,
            postgresql_where=text("is_baseline IS TRUE"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    version_number: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    provider: Mapped[str] = mapped_column(String(64))
    model_identifier: Mapped[str] = mapped_column(String(120))
    prompt_template: Mapped[str] = mapped_column(Text)
    prompt_hash: Mapped[str] = mapped_column(String(64))
    extraction_schema: Mapped[dict[str, object]] = mapped_column(JSONB)
    config: Mapped[dict[str, object]] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_evaluation_runs_project_run"),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED', 'CANCELLED')",
            name="valid_run_status",
        ),
        CheckConstraint("total_cases >= 0", name="nonnegative_total_cases"),
        CheckConstraint("completed_cases >= 0", name="nonnegative_completed_cases"),
        CheckConstraint("failed_cases >= 0", name="nonnegative_failed_cases"),
        CheckConstraint(
            "total_latency_ms IS NULL OR total_latency_ms >= 0",
            name="nonnegative_total_latency",
        ),
        CheckConstraint(
            "total_tokens IS NULL OR total_tokens >= 0",
            name="nonnegative_total_tokens",
        ),
        Index("ix_evaluation_runs_status_created", "status", "created_at"),
        Index("ix_evaluation_runs_status_heartbeat", "status", "heartbeat_at"),
        ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "workflow_version_id"],
            ["workflow_versions.project_id", "workflow_versions.id"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    dataset_version_id: Mapped[UUID]
    workflow_version_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    total_cases: Mapped[int]
    completed_cases: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    failed_cases: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None]
    total_latency_ms: Mapped[int | None]
    total_tokens: Mapped[int | None]
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    error_summary: Mapped[str | None] = mapped_column(Text)
    evaluator_version: Mapped[str] = mapped_column(String(32))
    app_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CaseResult(Base):
    __tablename__ = "case_results"
    __table_args__ = (
        UniqueConstraint("run_id", "test_case_id", name="uq_case_results_run_case"),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'EXECUTION_ERROR')",
            name="valid_case_status",
        ),
        CheckConstraint("attempts >= 0", name="nonnegative_attempts"),
        CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="nonnegative_case_latency",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="RESTRICT"), index=True
    )
    test_case_id: Mapped[UUID] = mapped_column(
        ForeignKey("test_cases.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    raw_output: Mapped[object | None] = mapped_column(JSONB)
    normalized_output: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    execution_error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    attempt_logs: Mapped[list[dict[str, object]] | None] = mapped_column(JSONB)
    schema_errors: Mapped[list[str] | None] = mapped_column(JSONB)
    evidence: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    latency_ms: Mapped[int | None]
    token_usage: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    provider_used: Mapped[str | None] = mapped_column(String(64))
    model_used: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FieldEvaluation(Base):
    __tablename__ = "field_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "case_result_id", "field_path", name="uq_field_evaluations_case_field"
        ),
        CheckConstraint(
            "actual_state IN ('present', 'absent', 'null')",
            name="valid_actual_state",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    case_result_id: Mapped[UUID] = mapped_column(
        ForeignKey("case_results.id", ondelete="RESTRICT"), index=True
    )
    field_path: Mapped[str] = mapped_column(String(120))
    expected_value: Mapped[object | None] = mapped_column(JSONB)
    actual_value: Mapped[object | None] = mapped_column(JSONB)
    actual_state: Mapped[str] = mapped_column(String(16))
    evaluator_type: Mapped[str] = mapped_column(String(32))
    passed: Mapped[bool] = mapped_column(Boolean)
    score: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    severity: Mapped[str | None] = mapped_column(String(16))
    failure_reason: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    evidence_verified: Mapped[bool | None] = mapped_column(Boolean)
    evaluator_version: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Comparison(Base):
    __tablename__ = "comparisons"
    __table_args__ = (
        CheckConstraint("baseline_run_id <> candidate_run_id", name="distinct_runs"),
        CheckConstraint("status IN ('COMPLETED')", name="valid_comparison_status"),
        UniqueConstraint(
            "project_id",
            "baseline_run_id",
            "candidate_run_id",
            name="uq_comparisons_project_runs",
        ),
        ForeignKeyConstraint(
            ["project_id", "baseline_run_id"],
            ["evaluation_runs.project_id", "evaluation_runs.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "candidate_run_id"],
            ["evaluation_runs.project_id", "evaluation_runs.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    baseline_run_id: Mapped[UUID]
    candidate_run_id: Mapped[UUID]
    dataset_version_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(20), default="COMPLETED")
    evaluator_version: Mapped[str] = mapped_column(String(32))
    summary: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RegressionResult(Base):
    __tablename__ = "regression_results"
    __table_args__ = (
        UniqueConstraint(
            "comparison_id",
            "test_case_id",
            "field_path",
            name="uq_regression_results_comp_case_field",
        ),
        CheckConstraint(
            "classification IN ('IMPROVED', 'UNCHANGED_PASS', 'UNCHANGED_FAIL', "
            "'REGRESSION', 'EXECUTION_ERROR', 'MISSING_RESULT')",
            name="valid_classification",
        ),
        Index(
            "ix_regression_results_comp_filters",
            "comparison_id",
            "classification",
            "severity",
            "field_path",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    comparison_id: Mapped[UUID] = mapped_column(
        ForeignKey("comparisons.id", ondelete="RESTRICT"), index=True
    )
    test_case_id: Mapped[UUID] = mapped_column(
        ForeignKey("test_cases.id", ondelete="RESTRICT")
    )
    field_path: Mapped[str] = mapped_column(String(120))
    baseline_passed: Mapped[bool | None] = mapped_column(Boolean)
    candidate_passed: Mapped[bool | None] = mapped_column(Boolean)
    classification: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str | None] = mapped_column(String(16))
    explanation: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReleasePolicy(Base):
    __tablename__ = "release_policies"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    rules: Mapped[dict[str, object]] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReleaseDecision(Base):
    __tablename__ = "release_decisions"
    __table_args__ = (
        UniqueConstraint("comparison_id", name="uq_release_decisions_comparison_id"),
        CheckConstraint(
            "decision IN ('PASS', 'FAIL', 'REVIEW_REQUIRED')",
            name="valid_release_decision",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    comparison_id: Mapped[UUID] = mapped_column(
        ForeignKey("comparisons.id", ondelete="RESTRICT"), index=True
    )
    policy_id: Mapped[UUID] = mapped_column(
        ForeignKey("release_policies.id", ondelete="RESTRICT")
    )
    policy_snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)
    decision: Mapped[str] = mapped_column(String(20))
    reasons: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApiToken(Base):
    __tablename__ = "api_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_api_tokens_token_hash"),
        CheckConstraint("char_length(btrim(name)) > 0", name="nonempty_token_name"),
        CheckConstraint("char_length(token_hash) = 64", name="sha256_hex_length"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
