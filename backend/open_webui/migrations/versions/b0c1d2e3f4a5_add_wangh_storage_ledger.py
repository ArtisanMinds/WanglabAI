"""Add the WangH durable workspace storage ledger.

Revision ID: b0c1d2e3f4a5
Revises: a8b9c0d1e2f3
Create Date: 2026-08-18 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from open_webui.migrations.util import get_existing_tables

revision: str = "b0c1d2e3f4a5"
down_revision: Union[str, None] = "a8b9c0d1e2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = set(get_existing_tables())
    if "storage_objects" not in existing:
        op.create_table(
            "storage_objects",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("workspace_id", sa.String(), nullable=False),
            sa.Column("folder_id", sa.String(), nullable=True),
            sa.Column("session_id", sa.String(), nullable=True),
            sa.Column("object_type", sa.String(), nullable=False),
            sa.Column("path", sa.Text(), nullable=False),
            sa.Column("content_type", sa.String(), nullable=True),
            sa.Column("logical_size_bytes", sa.BigInteger(), nullable=False),
            sa.Column("physical_size_bytes", sa.BigInteger(), nullable=False),
            sa.Column("counted_size_bytes", sa.BigInteger(), nullable=False),
            sa.Column("quota_scope", sa.String(), nullable=False),
            sa.Column("is_counted", sa.Boolean(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("revision", sa.BigInteger(), nullable=False),
            sa.Column("metadata_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.BigInteger(), nullable=False),
            sa.Column("deleted_at", sa.BigInteger(), nullable=True),
            sa.Column("purged_at", sa.BigInteger(), nullable=True),
            sa.UniqueConstraint(
                "user_id", "workspace_id", "path", name="uq_storage_objects_owner_path"
            ),
        )
        op.create_index("ix_storage_objects_user_id", "storage_objects", ["user_id"])
        op.create_index(
            "ix_storage_objects_workspace_id", "storage_objects", ["workspace_id"]
        )
        op.create_index(
            "ix_storage_objects_owner_status",
            "storage_objects",
            ["user_id", "status"],
        )
        op.create_index(
            "ix_storage_objects_workspace_counted",
            "storage_objects",
            ["workspace_id", "is_counted"],
        )

    if "storage_ledger" not in existing:
        op.create_table(
            "storage_ledger",
            sa.Column("id", sa.String(), nullable=False, primary_key=True),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("workspace_id", sa.String(), nullable=False),
            sa.Column("object_id", sa.String(), nullable=False),
            sa.Column("delta_bytes", sa.BigInteger(), nullable=False),
            sa.Column("reason", sa.String(), nullable=False),
            sa.Column("idempotency_key", sa.String(), nullable=False),
            sa.Column("metadata_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.BigInteger(), nullable=False),
            sa.UniqueConstraint(
                "idempotency_key", name="uq_storage_ledger_idempotency"
            ),
        )
        op.create_index("ix_storage_ledger_user_id", "storage_ledger", ["user_id"])
        op.create_index(
            "ix_storage_ledger_workspace_id", "storage_ledger", ["workspace_id"]
        )
        op.create_index("ix_storage_ledger_object_id", "storage_ledger", ["object_id"])
        op.create_index(
            "ix_storage_ledger_owner_created",
            "storage_ledger",
            ["user_id", "created_at"],
        )
        op.create_index(
            "ix_storage_ledger_workspace_created",
            "storage_ledger",
            ["workspace_id", "created_at"],
        )


def downgrade() -> None:
    existing = set(get_existing_tables())
    if "storage_ledger" in existing:
        op.drop_table("storage_ledger")
    if "storage_objects" in existing:
        op.drop_table("storage_objects")
