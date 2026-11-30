"""Create immutable dataset versions and constrain expected-output pins."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "41d3a0846f10"
down_revision = "31d3a0846f10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint("uq_test_cases_project_case", "test_cases", ["project_id", "id"])
    op.create_unique_constraint(
        "uq_expected_outputs_case_output", "expected_outputs", ["test_case_id", "id"]
    )
    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("field_specs", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint("version_number > 0", name=op.f("ck_dataset_versions_positive_version")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            ondelete="RESTRICT",
            name=op.f("fk_dataset_versions_project_id_projects"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_versions")),
        sa.UniqueConstraint(
            "project_id", "version_number", name="uq_dataset_versions_project_version"
        ),
        sa.UniqueConstraint("project_id", "id", name="uq_dataset_versions_project_dataset"),
    )
    op.create_table(
        "dataset_version_cases",
        sa.Column("dataset_version_id", sa.Uuid(), nullable=False),
        sa.Column("test_case_id", sa.Uuid(), nullable=False),
        sa.Column("expected_output_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint(
            "dataset_version_id", "test_case_id", name=op.f("pk_dataset_version_cases")
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "dataset_version_id"],
            ["dataset_versions.project_id", "dataset_versions.id"],
            ondelete="RESTRICT",
            name=op.f("fk_dataset_version_cases_project_id_dataset_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "test_case_id"],
            ["test_cases.project_id", "test_cases.id"],
            ondelete="RESTRICT",
            name=op.f("fk_dataset_version_cases_project_id_test_cases"),
        ),
        sa.ForeignKeyConstraint(
            ["test_case_id", "expected_output_id"],
            ["expected_outputs.test_case_id", "expected_outputs.id"],
            ondelete="RESTRICT",
            name=op.f("fk_dataset_version_cases_test_case_id_expected_outputs"),
        ),
    )


def downgrade() -> None:
    op.drop_table("dataset_version_cases")
    op.drop_table("dataset_versions")
    op.drop_constraint("uq_expected_outputs_case_output", "expected_outputs", type_="unique")
    op.drop_constraint("uq_test_cases_project_case", "test_cases", type_="unique")
