"""Keep a group share's frozen publication apart from its list data.

Revision ID: f9a0b1c2d3e4
Revises: e8f9a0b1c2d3

`published_artifacts` and `published_parse` (whole translations, graphs and parse metadata, about
1.6 MB per share) move from `library_group_share.data` to a new nullable `published` column, so
group lists, tags and search no longer read them. Downgrade merges them back.

On PostgreSQL the column is compressed with lz4 when the server supports it: a group map
expands every snapshot it reads, and lz4 does that about four times faster than the default.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f9a0b1c2d3e4"
down_revision = "e8f9a0b1c2d3"
branch_labels = None
depends_on = None

KEYS = ("published_artifacts", "published_parse")
PUBLISHED = sa.JSON().with_variant(JSONB(), "postgresql")
shares = sa.table("library_group_share", sa.column("id", sa.String()), sa.column("data", sa.JSON()),
                  sa.column("published", PUBLISHED))


def _rows(bind):
    # One row at a time: each share's data may be megabytes.
    for (identity,) in bind.execute(sa.select(shares.c.id)).all():
        yield identity, bind.execute(sa.select(shares.c.data, shares.c.published).where(shares.c.id == identity)).one()


def upgrade():
    bind = op.get_bind()
    if "published" not in {column["name"] for column in sa.inspect(bind).get_columns("library_group_share")}:
        op.add_column("library_group_share", sa.Column("published", PUBLISHED, nullable=True))
    if bind.dialect.name == "postgresql" and "lz4" in (bind.exec_driver_sql(
            "SELECT enumvals FROM pg_settings WHERE name = 'default_toast_compression'").scalar() or []):
        # Set before the copy below, so every moved snapshot is written compressed this way.
        op.execute("ALTER TABLE library_group_share ALTER COLUMN published SET COMPRESSION lz4")
    for identity, (data, published) in _rows(bind):
        data = dict(data or {})
        moved = {key: data.pop(key) for key in KEYS if key in data}
        if moved:
            bind.execute(shares.update().where(shares.c.id == identity).values(
                data=data, published={**(published or {}), **moved}))


def downgrade():
    bind = op.get_bind()
    for identity, (data, published) in _rows(bind):
        if published:
            bind.execute(shares.update().where(shares.c.id == identity).values(data={**(data or {}), **published}))
    with op.batch_alter_table("library_group_share") as batch:
        batch.drop_column("published")
