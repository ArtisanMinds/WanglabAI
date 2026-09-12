"""Persist file cleanup and index ownership/reference lookups.

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
"""

from alembic import op
import sqlalchemy as sa

revision = "e3f4a5b6c7d8"
down_revision = "d2e3f4a5b6c7"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "file_cleanup_job",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("available_at", sa.BigInteger(), nullable=False),
        sa.Column("attempts", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("lease_until", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("lease_token", sa.String(), nullable=True),
    )
    op.create_index("ix_file_cleanup_due", "file_cleanup_job", ["available_at", "lease_until"])
    op.create_index("ix_file_user_id", "file", ["user_id"])
    op.create_index("ix_file_path", "file", ["path"])


def downgrade():
    op.drop_index("ix_file_path", table_name="file")
    op.drop_index("ix_file_user_id", table_name="file")
    op.drop_table("file_cleanup_job")
