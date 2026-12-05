"""Create api_tokens table for M6 hashed personal API tokens."""

import sqlalchemy as sa

from alembic import op

revision = "a7b8c9d0e1f2"
down_revision = "96c8f5d91e64"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(True), nullable=True),
        sa.CheckConstraint(
            "char_length(btrim(name)) > 0",
            name=op.f("ck_api_tokens_nonempty_token_name"),
        ),
        sa.CheckConstraint(
            "char_length(token_hash) = 64",
            name=op.f("ck_api_tokens_sha256_hex_length"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_tokens")),
        sa.UniqueConstraint("token_hash", name="uq_api_tokens_token_hash"),
    )
    op.create_index(
        op.f("ix_api_tokens_owner_id"),
        "api_tokens",
        ["owner_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_api_tokens_owner_id"), table_name="api_tokens")
    op.drop_table("api_tokens")
