"""Store annotations on saved Library writing source selections."""

import sqlalchemy as sa
from alembic import op

revision = "6fb30472e195"
down_revision = "9ca46d85ab30"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "library_writing_annotation",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), sa.ForeignKey("library_writing_project.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_library_writing_annotation_project_path", "library_writing_annotation", ["project_id", "path", "created_at"])


def downgrade():
    op.drop_table("library_writing_annotation")
