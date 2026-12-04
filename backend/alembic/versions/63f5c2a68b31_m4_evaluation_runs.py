"""Create evaluation_runs and case_results tables for asynchronous M4 execution."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "63f5c2a68b31"
down_revision = "52e4b1957a20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_workflow_versions_project_workflow",
        "workflow_versions",
        ["project_id", "id"],
    )
    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_version_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("total_cases", sa.Integer(), nullable=False),
        sa.Column("completed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("claimed_at", sa.DateTime(True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(True), nullable=True),
        sa.Column("started_at", sa.DateTime(True), nullable=True),
        sa.Column("completed_at", sa.DateTime(True), nullable=True),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        sa.Column("total_latency_ms", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("estimated_cost", sa.Numeric(18, 8), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("evaluator_version", sa.String(32), nullable=False),
        sa.Column("app_version", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED', 'CANCELLED')",
            name=op.f("ck_evaluation_runs_valid_run_status"),
        ),
        sa.CheckConstraint(
            "total_cases >= 0",
            name=op.f("ck_evaluation_runs_nonnegative_total_cases"),
        ),
        sa.CheckConstraint(
            "completed_cases >= 0",
            name=op.f("ck_evaluation_runs_nonnegative_completed_cases"),
        ),
        sa.CheckConstraint(
            "failed_cases >= 0",
            name=op.f("ck_evaluation_runs_nonnegative_failed_cases"),
        ),
        sa.CheckConstraint(
            "total_latency_ms IS NULL OR total_latency_ms >= 0",
            name=op.f("ck_evaluation_runs_nonnegative_total_latency"),
        ),
        sa.CheckConstraint(
            "total_tokens IS NULL OR total_tokens >= 0",
            name=op.f("ck_evaluation_runs_nonnegative_total_tokens"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="RESTRICT",
            name=op.f("fk_evaluation_runs_project_id_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            ondelete="RESTRICT",
            name=op.f("fk_evaluation_runs_project_id_dataset_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "workflow_version_id"],
            ["workflow_versions.project_id", "workflow_versions.id"],
            ondelete="RESTRICT",
            name=op.f("fk_evaluation_runs_project_id_workflow_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_runs")),
    )
    op.create_index(
        op.f("ix_evaluation_runs_project_id"),
        "evaluation_runs",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_evaluation_runs_status_created",
        "evaluation_runs",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_evaluation_runs_status_heartbeat",
        "evaluation_runs",
        ["status", "heartbeat_at"],
        unique=False,
    )

    op.create_table(
        "case_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("test_case_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("raw_output", postgresql.JSONB(), nullable=True),
        sa.Column("normalized_output", postgresql.JSONB(), nullable=True),
        sa.Column("execution_error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("attempt_logs", postgresql.JSONB(), nullable=True),
        sa.Column("schema_errors", postgresql.JSONB(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("token_usage", postgresql.JSONB(), nullable=True),
        sa.Column("estimated_cost", sa.Numeric(18, 8), nullable=True),
        sa.Column("provider_used", sa.String(64), nullable=True),
        sa.Column("model_used", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'EXECUTION_ERROR')",
            name=op.f("ck_case_results_valid_case_status"),
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name=op.f("ck_case_results_nonnegative_attempts"),
        ),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name=op.f("ck_case_results_nonnegative_case_latency"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["evaluation_runs.id"],
            ondelete="RESTRICT",
            name=op.f("fk_case_results_run_id_evaluation_runs"),
        ),
        sa.ForeignKeyConstraint(
            ["test_case_id"],
            ["test_cases.id"],
            ondelete="RESTRICT",
            name=op.f("fk_case_results_test_case_id_test_cases"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_results")),
        sa.UniqueConstraint("run_id", "test_case_id", name="uq_case_results_run_case"),
    )
    op.create_index(
        op.f("ix_case_results_run_id"),
        "case_results",
        ["run_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_case_results_run_id"), table_name="case_results")
    op.drop_table("case_results")
    op.drop_index("ix_evaluation_runs_status_heartbeat", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_status_created", table_name="evaluation_runs")
    op.drop_index(op.f("ix_evaluation_runs_project_id"), table_name="evaluation_runs")
    op.drop_table("evaluation_runs")
    op.drop_constraint(
        "uq_workflow_versions_project_workflow", "workflow_versions", type_="unique"
    )
