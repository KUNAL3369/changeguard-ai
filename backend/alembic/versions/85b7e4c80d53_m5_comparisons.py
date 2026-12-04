"""Create comparisons and regression_results tables for M5 run comparisons."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "85b7e4c80d53"
down_revision = "74a6d3b79c42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_evaluation_runs_project_run",
        "evaluation_runs",
        ["project_id", "id"],
    )
    op.create_table(
        "comparisons",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("baseline_run_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_run_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("evaluator_version", sa.String(32), nullable=False),
        sa.Column("summary", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "baseline_run_id <> candidate_run_id",
            name=op.f("ck_comparisons_distinct_runs"),
        ),
        sa.CheckConstraint(
            "status IN ('COMPLETED')",
            name=op.f("ck_comparisons_valid_comparison_status"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="RESTRICT",
            name=op.f("fk_comparisons_project_id_projects"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "baseline_run_id"],
            ["evaluation_runs.project_id", "evaluation_runs.id"],
            ondelete="RESTRICT",
            name=op.f("fk_comparisons_project_id_evaluation_runs"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "candidate_run_id"],
            ["evaluation_runs.project_id", "evaluation_runs.id"],
            ondelete="RESTRICT",
            name=op.f("fk_comparisons_project_id_evaluation_runs_1"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            ondelete="RESTRICT",
            name=op.f("fk_comparisons_project_id_dataset_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comparisons")),
        sa.UniqueConstraint(
            "project_id",
            "baseline_run_id",
            "candidate_run_id",
            name="uq_comparisons_project_runs",
        ),
    )
    op.create_index(
        op.f("ix_comparisons_project_id"),
        "comparisons",
        ["project_id"],
        unique=False,
    )

    op.create_table(
        "regression_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("comparison_id", sa.Uuid(), nullable=False),
        sa.Column("test_case_id", sa.Uuid(), nullable=False),
        sa.Column("field_path", sa.String(120), nullable=False),
        sa.Column("baseline_passed", sa.Boolean(), nullable=True),
        sa.Column("candidate_passed", sa.Boolean(), nullable=True),
        sa.Column("classification", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(16), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "classification IN ('IMPROVED', 'UNCHANGED_PASS', 'UNCHANGED_FAIL', "
            "'REGRESSION', 'EXECUTION_ERROR', 'MISSING_RESULT')",
            name=op.f("ck_regression_results_valid_classification"),
        ),
        sa.ForeignKeyConstraint(
            ["comparison_id"],
            ["comparisons.id"],
            ondelete="RESTRICT",
            name=op.f("fk_regression_results_comparison_id_comparisons"),
        ),
        sa.ForeignKeyConstraint(
            ["test_case_id"],
            ["test_cases.id"],
            ondelete="RESTRICT",
            name=op.f("fk_regression_results_test_case_id_test_cases"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_regression_results")),
        sa.UniqueConstraint(
            "comparison_id",
            "test_case_id",
            "field_path",
            name="uq_regression_results_comp_case_field",
        ),
    )
    op.create_index(
        op.f("ix_regression_results_comparison_id"),
        "regression_results",
        ["comparison_id"],
        unique=False,
    )
    op.create_index(
        "ix_regression_results_comp_filters",
        "regression_results",
        ["comparison_id", "classification", "severity", "field_path"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_regression_results_comp_filters", table_name="regression_results")
    op.drop_index(op.f("ix_regression_results_comparison_id"), table_name="regression_results")
    op.drop_table("regression_results")
    op.drop_index(op.f("ix_comparisons_project_id"), table_name="comparisons")
    op.drop_table("comparisons")
    op.drop_constraint("uq_evaluation_runs_project_run", "evaluation_runs", type_="unique")
