"""Create field_evaluations table for deterministic M2 evaluation persistence."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "74a6d3b79c42"
down_revision = "63f5c2a68b31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "field_evaluations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_result_id", sa.Uuid(), nullable=False),
        sa.Column("field_path", sa.String(120), nullable=False),
        sa.Column("expected_value", postgresql.JSONB(), nullable=True),
        sa.Column("actual_value", postgresql.JSONB(), nullable=True),
        sa.Column("actual_state", sa.String(16), nullable=False),
        sa.Column("evaluator_type", sa.String(32), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("score", sa.Numeric(18, 8), nullable=True),
        sa.Column("severity", sa.String(16), nullable=True),
        sa.Column("failure_reason", sa.String(64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        sa.Column("evidence_verified", sa.Boolean(), nullable=True),
        sa.Column("evaluator_version", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "actual_state IN ('present', 'absent', 'null')",
            name=op.f("ck_field_evaluations_valid_actual_state"),
        ),
        sa.ForeignKeyConstraint(
            ["case_result_id"],
            ["case_results.id"],
            ondelete="RESTRICT",
            name=op.f("fk_field_evaluations_case_result_id_case_results"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_field_evaluations")),
        sa.UniqueConstraint(
            "case_result_id", "field_path", name="uq_field_evaluations_case_field"
        ),
    )
    op.create_index(
        op.f("ix_field_evaluations_case_result_id"),
        "field_evaluations",
        ["case_result_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_field_evaluations_case_result_id"), table_name="field_evaluations")
    op.drop_table("field_evaluations")
