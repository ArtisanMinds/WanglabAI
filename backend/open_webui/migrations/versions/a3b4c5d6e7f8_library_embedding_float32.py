"""Store Library embedding rows as float32 bytes beside the JSON vectors.

Revision ID: a3b4c5d6e7f8
Revises: 71f86e4d2c35

Additive and nullable, so PostgreSQL only updates the catalog. The JSON column
stays populated for older images; existing rows are converted by
`python -m open_webui.utils.library.embedding_backfill --binary`.
"""

import sqlalchemy as sa
from alembic import op

revision = "a3b4c5d6e7f8"
down_revision = "71f86e4d2c35"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("library_embedding")}
    if "vector_f32" not in columns:
        op.add_column("library_embedding", sa.Column("vector_f32", sa.LargeBinary(), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        # Float32 noise does not compress; skip pglz attempts on write and read.
        op.execute("ALTER TABLE library_embedding ALTER COLUMN vector_f32 SET STORAGE EXTERNAL")


def downgrade():
    with op.batch_alter_table("library_embedding") as batch:
        batch.drop_column("vector_f32")
