"""Store Library writing projects, sources and collaborators."""

import sqlalchemy as sa
from alembic import op

revision = "73af104ce120"
down_revision = "f9a0b1c2d3e4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "library_writing_project",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column("group_id", sa.String()),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_library_writing_owner", "library_writing_project", ["owner_id", "group_id", "updated_at"], if_not_exists=True)
    op.create_index("ix_library_writing_group", "library_writing_project", ["group_id", "updated_at"], if_not_exists=True)
    op.create_table(
        "library_writing_member",
        sa.Column("project_id", sa.String(), sa.ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("membership_id", sa.String(), sa.ForeignKey("group_member.id", ondelete="CASCADE"), primary_key=True),
        if_not_exists=True,
    )
    op.create_table(
        "library_writing_file",
        sa.Column("project_id", sa.String(), sa.ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("path", sa.String(), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        if_not_exists=True,
    )


def downgrade():
    op.drop_table("library_writing_file")
    op.drop_table("library_writing_member")
    op.drop_table("library_writing_project")
