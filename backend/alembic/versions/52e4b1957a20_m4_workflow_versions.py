"""Create immutable workflow_versions table with single-baseline partial unique index."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "52e4b1957a20"
down_revision = "41d3a0846f10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model_identifier", sa.String(120), nullable=False),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column("prompt_hash", sa.String(64), nullable=False),
        sa.Column("extraction_schema", postgresql.JSONB(), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_baseline", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("version_number > 0", name=op.f("ck_workflow_versions_positive_version")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="RESTRICT",
            name=op.f("fk_workflow_versions_project_id_projects"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_versions")),
        sa.UniqueConstraint(
            "project_id", "version_number", name="uq_workflow_versions_project_version"
        ),
    )
    op.create_index(
        op.f("ix_workflow_versions_project_id"),
        "workflow_versions",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "uq_workflow_versions_project_baseline",
        "workflow_versions",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("is_baseline IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index("uq_workflow_versions_project_baseline", table_name="workflow_versions")
    op.drop_index(op.f("ix_workflow_versions_project_id"), table_name="workflow_versions")
    op.drop_table("workflow_versions")
