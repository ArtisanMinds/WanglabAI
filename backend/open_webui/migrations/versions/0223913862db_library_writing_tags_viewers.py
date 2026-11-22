"""Add writing revision tags and read-only collaborators."""

import sqlalchemy as sa
from alembic import op

revision = "0223913862db"
down_revision = "aba47a33ed21"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("library_writing_revision", sa.Column("tag", sa.String(), nullable=True))
    op.create_table(
        "library_writing_viewer",
        sa.Column("project_id", sa.String(), sa.ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.String(), primary_key=True),
    )


def downgrade():
    op.drop_table("library_writing_viewer")
    op.drop_column("library_writing_revision", "tag")
