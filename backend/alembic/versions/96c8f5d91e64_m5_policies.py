"""Create release_policies and release_decisions tables for M5 gating."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "96c8f5d91e64"
down_revision = "85b7e4c80d53"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "release_policies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("rules", postgresql.JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="RESTRICT",
            name=op.f("fk_release_policies_project_id_projects"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release_policies")),
    )
    op.create_index(
        op.f("ix_release_policies_project_id"),
        "release_policies",
        ["project_id"],
        unique=False,
    )

    op.create_table(
        "release_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("comparison_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("policy_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("reasons", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "decision IN ('PASS', 'FAIL', 'REVIEW_REQUIRED')",
            name=op.f("ck_release_decisions_valid_release_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["comparison_id"],
            ["comparisons.id"],
            ondelete="RESTRICT",
            name=op.f("fk_release_decisions_comparison_id_comparisons"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["release_policies.id"],
            ondelete="RESTRICT",
            name=op.f("fk_release_decisions_policy_id_release_policies"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release_decisions")),
        sa.UniqueConstraint("comparison_id", name="uq_release_decisions_comparison_id"),
    )
    op.create_index(
        op.f("ix_release_decisions_comparison_id"),
        "release_decisions",
        ["comparison_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_release_decisions_comparison_id"), table_name="release_decisions")
    op.drop_table("release_decisions")
    op.drop_index(op.f("ix_release_policies_project_id"), table_name="release_policies")
    op.drop_table("release_policies")
