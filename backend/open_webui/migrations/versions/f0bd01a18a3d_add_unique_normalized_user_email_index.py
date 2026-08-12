"""add unique normalized user email index

Revision ID: f0bd01a18a3d
Revises: c3d4e5f6a7b8
Create Date: 2026-07-27 04:41:12.708743

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op


# revision identifiers, used by Alembic.
revision: str = "f0bd01a18a3d"
down_revision: str | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "uq_user_email_lower"
NORMALIZED_EMAIL_COLUMN = "email_normalized"
EMAIL_IS_NOT_NULL = sa.text("email IS NOT NULL")
LOWER_EMAIL = sa.text("lower(email)")


def _index_exists() -> bool:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    return INDEX_NAME in {index["name"] for index in inspector.get_indexes("user")}


def _column_exists(column_name: str) -> bool:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    return column_name in {
        column["name"] for column in inspector.get_columns("user")
    }


def _duplicate_emails() -> list:
    conn = op.get_bind()
    user = sa.table("user", sa.column("email", sa.String()))
    normalized_email = sa.func.lower(user.c.email)
    duplicate_count = sa.func.count()

    statement = (
        sa.select(
            normalized_email.label("email"),
            duplicate_count.label("duplicate_count"),
        )
        .where(user.c.email.is_not(None))
        .group_by(normalized_email)
        .having(duplicate_count > 1)
        .order_by(normalized_email)
    )
    return conn.execute(statement).mappings().all()


def _create_index() -> None:
    dialect = op.get_context().dialect.name

    if dialect in {"mysql", "mariadb"}:
        if context.is_offline_mode() or not _column_exists(NORMALIZED_EMAIL_COLUMN):
            op.add_column(
                "user",
                sa.Column(
                    NORMALIZED_EMAIL_COLUMN,
                    sa.String(length=255),
                    sa.Computed("lower(email)", persisted=True),
                    nullable=True,
                ),
            )
        op.create_index(
            INDEX_NAME,
            "user",
            [NORMALIZED_EMAIL_COLUMN],
            unique=True,
        )
        return

    op.create_index(
        INDEX_NAME,
        "user",
        [LOWER_EMAIL],
        unique=True,
        postgresql_where=EMAIL_IS_NOT_NULL,
        sqlite_where=EMAIL_IS_NOT_NULL,
    )


def upgrade() -> None:
    if context.is_offline_mode():
        _create_index()
        return

    if _index_exists():
        return

    duplicates = _duplicate_emails()
    if duplicates:
        details = ", ".join(
            f"{row.email} (x{row.duplicate_count})" for row in duplicates
        )
        raise RuntimeError(
            "Cannot add unique normalized user email index because duplicate emails exist: "
            f"{details}. Merge or remove the duplicate users and rerun migrations."
        )

    _create_index()


def downgrade() -> None:
    dialect = op.get_context().dialect.name

    if context.is_offline_mode():
        op.drop_index(INDEX_NAME, table_name="user")
        if dialect in {"mysql", "mariadb"}:
            op.drop_column("user", NORMALIZED_EMAIL_COLUMN)
        return

    if _index_exists():
        op.drop_index(INDEX_NAME, table_name="user")

    if dialect in {"mysql", "mariadb"} and _column_exists(
        NORMALIZED_EMAIL_COLUMN
    ):
        op.drop_column("user", NORMALIZED_EMAIL_COLUMN)
