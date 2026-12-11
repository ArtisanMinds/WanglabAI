"""Personal Library records; document bytes and source revisions are immutable.

Group publication will reference explicit revisions separately. None of these
records grant access through a shared content hash or a site administrator role.
"""

from sqlalchemy import BigInteger, Boolean, Column, Index, Integer, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import deferred, validates

from open_webui.internal.db import Base
from open_webui.utils.library.embedding_profiles import encode_vector

WRITING_DICTIONARY_KEY = "writing_dictionary"


class LibraryDocument(Base):
    __tablename__ = "library_document"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    sha256 = Column(String, nullable=False)
    storage_key = Column(String, nullable=False)
    filename = Column(Text, nullable=False)
    size = Column(BigInteger, nullable=False)
    page_count = Column(Integer, nullable=True)
    parse_version = Column(String, nullable=True)
    status = Column(String, nullable=False, default="uploaded")
    meta = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "sha256", name="uq_library_document_owner_hash"),)


class LibraryPaper(Base):
    __tablename__ = "library_paper"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    document_id = Column(String, nullable=False)
    folder_id = Column(String, nullable=True)
    title = Column(Text, nullable=False)
    tags = Column(JSON, nullable=False, default=list)
    favorite = Column(Boolean, nullable=False, default=False)
    read_progress = Column(JSON, nullable=False, default=dict)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    deleted_at = Column(BigInteger, nullable=True)
    # Lowercase title/translation/authors/venue/keywords/DOI/tags; JSON escapes CJK.
    search_text = Column(Text, nullable=True)
    __table_args__ = (
        Index("ix_library_paper_owner_updated", "user_id", "deleted_at", "updated_at"),
        Index("ix_library_paper_document", "document_id"),
        Index("ix_library_paper_owner_folder", "user_id", "folder_id", "deleted_at"),
    )


def detach_paper_chats(db, rows):
    """Drop only the paper-to-chat link in the same transaction as chat deletion."""
    from sqlalchemy import inspect, tuple_
    from open_webui.internal.db import DATABASE_SCHEMA

    keys = sorted({(row.user_id, row.id) for row in rows if not row.user_id.startswith("shared-")})
    if not keys or not inspect(db.connection()).has_table(LibraryPaper.__tablename__, schema=DATABASE_SCHEMA or None):
        return
    binding = tuple_(LibraryPaper.user_id, LibraryPaper.metadata_json["library_chat_id"].as_string())
    for offset in range(0, len(keys), 400):
        for paper in db.query(LibraryPaper).filter(binding.in_(keys[offset:offset + 400])).order_by(
            LibraryPaper.id
        ).with_for_update():
            paper.metadata_json = {k: v for k, v in paper.metadata_json.items()
                                   if k not in {"library_chat_id", "library_chat_model_id"}}


class LibraryBlock(Base):
    __tablename__ = "library_block"

    id = Column(String, primary_key=True)
    document_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    page_index = Column(Integer, nullable=False)
    block_index = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    kind = Column(String, nullable=False, default="text")
    bbox = Column(JSON, nullable=True)
    meta = Column(JSON, nullable=False, default=dict)
    parse_version = Column(String, nullable=False)
    __table_args__ = (
        Index("ix_library_block_document_page", "user_id", "document_id", "parse_version", "page_index"),
        UniqueConstraint("document_id", "parse_version", "page_index", "block_index", name="uq_library_block_position"),
    )


class LibraryArtifact(Base):
    __tablename__ = "library_artifact"

    id = Column(String, primary_key=True)
    paper_id = Column(String, nullable=False)
    document_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    cache_key = Column(String, nullable=False)
    model_id = Column(String, nullable=True)
    source_version = Column(String, nullable=False)
    data = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint("user_id", "paper_id", "cache_key", name="uq_library_artifact_cache"),
        Index("ix_library_artifact_paper_kind", "user_id", "paper_id", "kind", "created_at"),
    )


class LibraryNote(Base):
    __tablename__ = "library_note"

    id = Column(String, primary_key=True)
    paper_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    title = Column(Text, nullable=False, default="")
    content = Column(Text, nullable=False, default="")
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    __table_args__ = (Index("ix_library_note_owner_paper", "user_id", "paper_id", "updated_at"),)


class LibraryAnnotation(Base):
    __tablename__ = "library_annotation"

    id = Column(String, primary_key=True)
    paper_id = Column(String, nullable=False)
    document_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    kind = Column(String, nullable=False, default="highlight")
    page_index = Column(Integer, nullable=False)
    anchor = Column(JSON, nullable=False)
    content = Column(Text, nullable=False, default="")
    color = Column(String, nullable=False, default="yellow")
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    __table_args__ = (Index("ix_library_annotation_owner_page", "user_id", "paper_id", "page_index"),)


class LibraryJob(Base):
    __tablename__ = "library_job"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    paper_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    status = Column(String, nullable=False, default="queued")
    model_id = Column(String, nullable=True)
    options = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    idempotency_key = Column(String, nullable=True)
    lease_until = Column(BigInteger, nullable=False, default=0)
    lease_token = Column(String, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_library_job_idempotency"),
        Index("ix_library_job_owner_paper", "user_id", "paper_id", "created_at"),
        Index("ix_library_job_status_lease", "status", "lease_until"),
    )


class LibrarySetting(Base):
    __tablename__ = "library_setting"

    user_id = Column(String, primary_key=True)
    data = Column(JSON, nullable=False, default=dict)
    updated_at = Column(BigInteger, nullable=False)


class LibraryGroupMember(Base):
    """Research-group role and profile; OpenWebUI GroupMember remains membership truth."""
    __tablename__ = "library_group_member"

    id = Column(String, primary_key=True)
    group_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    role = Column(String, nullable=False, default="member")
    profile = Column(JSON, nullable=False, default=dict)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_library_group_member"),
                      Index("ix_library_group_member_user", "user_id"))


class LibraryGroupShare(Base):
    """One immutable document revision published to a group."""
    __tablename__ = "library_group_share"

    id = Column(String, primary_key=True)
    group_id = Column(String, nullable=False)
    user_id = Column(String, nullable=True)
    paper_id = Column(String, nullable=False)
    document_id = Column(String, nullable=False)
    sha256 = Column(String, nullable=False)
    title = Column(Text, nullable=False)
    note = Column(Text, nullable=False, default="")
    data = Column(JSON, nullable=False, default=dict)
    # The frozen publication readers open (`published_artifacts`, `published_parse`): megabytes of
    # translations and graphs, kept out of `data` and loaded only when read, so lists stay light.
    # JSONB lets group queries pick graph entries without re-parsing it.
    published = deferred(Column(JSON().with_variant(JSONB(), "postgresql"), nullable=True))
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    revoked_at = Column(BigInteger, nullable=True)
    __table_args__ = (Index("ix_library_group_share_group", "group_id", "revoked_at", "created_at"),
                      Index("ix_library_group_share_paper", "user_id", "paper_id"))


class LibraryGroupComment(Base):
    __tablename__ = "library_group_comment"

    id = Column(String, primary_key=True)
    share_id = Column(String, nullable=False)
    group_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    parent_id = Column(String, nullable=True)
    page_index = Column(Integer, nullable=True)
    anchor = Column(JSON, nullable=True)
    content = Column(Text, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    deleted_at = Column(BigInteger, nullable=True)
    __table_args__ = (Index("ix_library_group_comment_share", "share_id", "created_at"),)


class LibraryGroupSetting(Base):
    """Group glossary and translation guidance maintained by its managers."""
    __tablename__ = "library_group_setting"

    group_id = Column(String, primary_key=True)
    data = Column(JSON, nullable=False, default=dict)
    updated_at = Column(BigInteger, nullable=False)
    updated_by = Column(String, nullable=True)


class LibraryGroupNotification(Base):
    """@mentions, replies and manager announcements addressed to one member."""
    __tablename__ = "library_group_notification"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    group_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    actor_id = Column(String, nullable=True)
    share_id = Column(String, nullable=True)
    comment_id = Column(String, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    read_at = Column(BigInteger, nullable=True)
    __table_args__ = (Index("ix_library_group_notification_user", "user_id", "read_at", "created_at"),)


class LibraryEmbedding(Base):
    __tablename__ = "library_embedding"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    document_id = Column(String, nullable=False)
    block_id = Column(String, nullable=False)
    source_version = Column(String, nullable=False)
    model_id = Column(String, nullable=False)
    model_revision = Column(String, nullable=False)
    dimension = Column(Integer, nullable=False)
    vector = Column(JSON, nullable=False)
    # Normalized little-endian float32 row read by recall; the JSON vector is kept for older images.
    vector_f32 = Column(LargeBinary, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint("user_id", "document_id", "block_id", "source_version", "model_id", "model_revision",
                         name="uq_library_embedding_revision"),
        Index("ix_library_embedding_owner_source", "user_id", "document_id", "source_version", "model_revision"),
    )

    @validates("vector")
    def _encode_vector(self, _key, vector):
        self.vector_f32 = encode_vector(vector)
        return vector
