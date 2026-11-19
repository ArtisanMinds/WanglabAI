"""Add private Library documents, reading state and on-demand task records.

Revision ID: c5e6f7a8b9d0
Revises: b4d5e6f7a8b9

This additive schema does not change existing files, conversations or balances.
"""

from alembic import op
import sqlalchemy as sa

revision = "c5e6f7a8b9d0"
down_revision = "b4d5e6f7a8b9"
branch_labels = None
depends_on = None


def _column(name, type_=sa.String, nullable=False, **kwargs):
    return sa.Column(name, type_(), nullable=nullable, **kwargs)


def _schema():
    # Keep this snapshot independent of future application model changes.
    metadata = sa.MetaData()
    table = lambda name, *columns: sa.Table(name, metadata, *columns)
    identity = lambda: _column("id", primary_key=True)
    owner = lambda: _column("user_id")
    created = lambda: _column("created_at", sa.BigInteger)
    updated = lambda: _column("updated_at", sa.BigInteger)
    table("library_document", identity(), owner(), _column("sha256"), _column("storage_key"),
          _column("filename", sa.Text), _column("size", sa.BigInteger),
          _column("page_count", sa.Integer, nullable=True), _column("parse_version", nullable=True),
          _column("status"), _column("meta", sa.JSON), created(),
          sa.UniqueConstraint("user_id", "sha256", name="uq_library_document_owner_hash"))
    table("library_paper", identity(), owner(), _column("document_id"), _column("folder_id", nullable=True), _column("title", sa.Text),
          _column("tags", sa.JSON), _column("favorite", sa.Boolean), _column("read_progress", sa.JSON),
          _column("metadata_json", sa.JSON), created(), updated(), _column("deleted_at", sa.BigInteger, nullable=True))
    table("library_block", identity(), _column("document_id"), owner(),
          _column("page_index", sa.Integer), _column("block_index", sa.Integer),
          _column("text", sa.Text), _column("kind"), _column("bbox", sa.JSON, nullable=True),
          _column("meta", sa.JSON), _column("parse_version"),
          sa.UniqueConstraint("document_id", "parse_version", "page_index", "block_index", name="uq_library_block_position"))
    table("library_artifact", identity(), _column("paper_id"), _column("document_id"), owner(),
          _column("kind"), _column("cache_key"), _column("model_id", nullable=True),
          _column("source_version"), _column("data", sa.JSON), created(),
          sa.UniqueConstraint("user_id", "paper_id", "cache_key", name="uq_library_artifact_cache"))
    table("library_note", identity(), _column("paper_id"), owner(), _column("title", sa.Text),
          _column("content", sa.Text), _column("revision", sa.Integer), created(), updated())
    table("library_annotation", identity(), _column("paper_id"), _column("document_id"), owner(),
          _column("kind"), _column("page_index", sa.Integer), _column("anchor", sa.JSON),
          _column("content", sa.Text), _column("color"), _column("revision", sa.Integer), created(), updated())
    table("library_job", identity(), owner(), _column("paper_id"), _column("kind"), _column("status"),
          _column("model_id", nullable=True), _column("options", sa.JSON), _column("result", sa.JSON, nullable=True),
          _column("error", sa.Text, nullable=True), _column("idempotency_key", nullable=True),
          _column("lease_until", sa.BigInteger), _column("lease_token", nullable=True), created(), updated(),
          sa.UniqueConstraint("user_id", "idempotency_key", name="uq_library_job_idempotency"))
    table("library_setting", _column("user_id", primary_key=True), _column("data", sa.JSON), updated())
    table("library_embedding", identity(), owner(), _column("document_id"), _column("block_id"),
          _column("source_version"), _column("model_id"), _column("model_revision"),
          _column("dimension", sa.Integer), _column("vector", sa.JSON), created(),
          sa.UniqueConstraint("user_id", "document_id", "block_id", "source_version", "model_id", "model_revision",
                              name="uq_library_embedding_revision"))
    indexes = {
        "library_paper": [("ix_library_paper_owner_updated", ["user_id", "deleted_at", "updated_at"]),
                          ("ix_library_paper_document", ["document_id"]),
                          ("ix_library_paper_owner_folder", ["user_id", "folder_id", "deleted_at"])],
        "library_block": [("ix_library_block_document_page", ["user_id", "document_id", "parse_version", "page_index"])],
        "library_artifact": [("ix_library_artifact_paper_kind", ["user_id", "paper_id", "kind", "created_at"])],
        "library_note": [("ix_library_note_owner_paper", ["user_id", "paper_id", "updated_at"])],
        "library_annotation": [("ix_library_annotation_owner_page", ["user_id", "paper_id", "page_index"])],
        "library_job": [("ix_library_job_owner_paper", ["user_id", "paper_id", "created_at"]),
                        ("ix_library_job_status_lease", ["status", "lease_until"])],
        "library_embedding": [("ix_library_embedding_owner_source", ["user_id", "document_id", "source_version", "model_revision"])],
    }
    for name, specs in indexes.items():
        for index_name, columns in specs:
            sa.Index(index_name, *(metadata.tables[name].c[column] for column in columns))
    return metadata


def upgrade():
    _schema().create_all(op.get_bind(), checkfirst=True)


def downgrade():
    _schema().drop_all(op.get_bind(), checkfirst=True)
