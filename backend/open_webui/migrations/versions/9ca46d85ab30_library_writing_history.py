"""Add writing recycling and content-addressed revision storage."""

import base64
import hashlib
from pathlib import PurePosixPath

import sqlalchemy as sa
from alembic import op

revision = "9ca46d85ab30"
down_revision = "73af104ce120"
branch_labels = None
depends_on = None

CHUNK_BYTES = 1024**2
FIGURES = {".png", ".jpg", ".jpeg", ".pdf"}


def _pages(db, table):
    last = None
    while True:
        query = sa.select(table).order_by(table.c.project_id, table.c.path).limit(16)
        if last is not None:
            query = query.where(sa.tuple_(table.c.project_id, table.c.path) > last)
        rows = db.execute(query).mappings().all()
        if not rows:
            return
        for row in rows:
            yield row
        last = (rows[-1]["project_id"], rows[-1]["path"])


def upgrade():
    db = op.get_bind()
    columns = {column["name"] for column in sa.inspect(db).get_columns("library_writing_file")}
    if "blob_hash" in columns and "content" not in columns:
        return
    op.add_column("library_writing_project", sa.Column("deleted_at", sa.BigInteger()))
    blob = op.create_table(
        "library_writing_blob",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
    )
    chunks = op.create_table(
        "library_writing_blob_chunk",
        sa.Column("blob_hash", sa.String(64), sa.ForeignKey("library_writing_blob.digest", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("data", sa.LargeBinary(), nullable=False),
    )
    revisions = op.create_table(
        "library_writing_revision",
        sa.Column("project_id", sa.String(), sa.ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("path", sa.String(), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("blob_hash", sa.String(64), sa.ForeignKey("library_writing_blob.digest"), nullable=False),
        sa.Column("created_at", sa.BigInteger()),
    )
    op.create_index("ix_library_writing_revision_blob_hash", revisions.name, ["blob_hash"])
    op.add_column("library_writing_file", sa.Column("blob_hash", sa.String(64)))
    files = sa.Table("library_writing_file", sa.MetaData(), autoload_with=db)
    for row in _pages(db, files):
        if row["revision"] <= 0:
            continue
        content = row["content"]
        raw = base64.b64decode(content) if PurePosixPath(row["path"]).suffix.lower() in FIGURES else content.encode()
        key = hashlib.sha256(raw).hexdigest()
        if db.scalar(sa.select(blob.c.digest).where(blob.c.digest == key)) is None:
            db.execute(blob.insert().values(digest=key, size_bytes=len(raw)))
            for position, start in enumerate(range(0, len(raw), CHUNK_BYTES)):
                db.execute(chunks.insert().values(blob_hash=key, position=position, data=raw[start:start + CHUNK_BYTES]))
        project_id, path, number = row["project_id"], row["path"], row["revision"]
        db.execute(revisions.insert().values(project_id=project_id, path=path, revision=number, blob_hash=key))
        db.execute(files.update().where(files.c.project_id == project_id, files.c.path == path).values(blob_hash=key))
    with op.batch_alter_table(files.name) as batch:
        batch.drop_column("content")
        batch.drop_column("size_bytes")
        batch.create_foreign_key("fk_library_writing_file_blob_hash", blob.name, ["blob_hash"], ["digest"])
        batch.create_index("ix_library_writing_file_blob_hash", ["blob_hash"])


def downgrade():
    db = op.get_bind()
    files_name = "library_writing_file"
    metadata = sa.MetaData()
    projects = sa.Table("library_writing_project", metadata, autoload_with=db)
    files = sa.Table(files_name, metadata, autoload_with=db)
    revisions = sa.Table("library_writing_revision", metadata, autoload_with=db)
    has_trash = db.scalar(sa.select(sa.exists().where(projects.c.deleted_at.is_not(None))))
    current_revision = sa.exists().where(
        files.c.project_id == revisions.c.project_id,
        files.c.path == revisions.c.path,
        files.c.revision == revisions.c.revision,
        files.c.blob_hash == revisions.c.blob_hash,
    )
    has_history = db.scalar(sa.select(sa.exists().where(~current_revision).select_from(revisions)))
    if has_trash or has_history:
        raise RuntimeError("Downgrading writing storage would discard recycled projects or revision history")
    op.add_column(files_name, sa.Column("content", sa.Text(), nullable=True))
    op.add_column(files_name, sa.Column("size_bytes", sa.BigInteger(), nullable=True))
    files = sa.Table(files_name, sa.MetaData(), autoload_with=db)
    chunks = sa.Table("library_writing_blob_chunk", sa.MetaData(), autoload_with=db)
    for row in _pages(db, files):
        raw = b"".join(db.scalars(sa.select(chunks.c.data).where(chunks.c.blob_hash == row["blob_hash"]).order_by(chunks.c.position)))
        content = base64.b64encode(raw).decode("ascii") if PurePosixPath(row["path"]).suffix.lower() in FIGURES else raw.decode()
        db.execute(files.update().where(files.c.project_id == row["project_id"], files.c.path == row["path"]).values(
            content=content, size_bytes=len(raw),
        ))
    with op.batch_alter_table(files_name) as batch:
        batch.drop_index("ix_library_writing_file_blob_hash")
        batch.drop_constraint("fk_library_writing_file_blob_hash", type_="foreignkey")
        batch.drop_column("blob_hash")
        batch.alter_column("content", nullable=False)
        batch.alter_column("size_bytes", nullable=False)
    op.drop_table("library_writing_revision")
    op.drop_table("library_writing_blob_chunk")
    op.drop_table("library_writing_blob")
    op.drop_column("library_writing_project", "deleted_at")
