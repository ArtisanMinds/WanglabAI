"""TeX source projects and explicit research-group collaborators."""

import hashlib
from uuid import uuid4

from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, false, func, text

from open_webui.internal.db import Base


class WritingProject(Base):
    __tablename__ = "library_writing_project"

    id = Column(String, primary_key=True)
    owner_id = Column(String, nullable=False)
    group_id = Column(String, nullable=True)
    title = Column(Text, nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)
    deleted_at = Column(BigInteger, nullable=True)
    __table_args__ = (
        Index("ix_library_writing_owner", "owner_id", "group_id", "updated_at"),
        Index("ix_library_writing_group", "group_id", "updated_at"),
    )


class WritingMember(Base):
    __tablename__ = "library_writing_member"

    project_id = Column(String, ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True)
    # The invitation expires with this particular membership, including after leaving and rejoining.
    membership_id = Column(String, ForeignKey("group_member.id", ondelete="CASCADE"), primary_key=True)


class WritingViewer(Base):
    __tablename__ = "library_writing_viewer"

    # Collaborators listed here can read the project but not edit it.
    project_id = Column(String, ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(String, primary_key=True)


class WritingFile(Base):
    __tablename__ = "library_writing_file"

    project_id = Column(String, ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True)
    # A trailing slash and revision 0 identify a directory. Negative revisions are deleted files.
    path = Column(String, primary_key=True)
    blob_hash = Column(String(64), ForeignKey("library_writing_blob.digest"), nullable=True, index=True)
    revision = Column(Integer, nullable=False)


class WritingBlob(Base):
    __tablename__ = "library_writing_blob"

    digest = Column(String(64), primary_key=True)
    size_bytes = Column(BigInteger, nullable=False)


class WritingBlobChunk(Base):
    __tablename__ = "library_writing_blob_chunk"

    blob_hash = Column(String(64), ForeignKey("library_writing_blob.digest", ondelete="CASCADE"), primary_key=True)
    position = Column(Integer, primary_key=True)
    data = Column(LargeBinary, nullable=False)


class WritingRevision(Base):
    __tablename__ = "library_writing_revision"

    project_id = Column(String, ForeignKey("library_writing_project.id", ondelete="CASCADE"), primary_key=True)
    path = Column(String, primary_key=True)
    revision = Column(Integer, primary_key=True)
    blob_hash = Column(String(64), ForeignKey("library_writing_blob.digest"), nullable=False, index=True)
    created_at = Column(BigInteger, nullable=True)
    history_key = Column(String, default=lambda: uuid4().hex)
    recorded = Column(Boolean, nullable=False, server_default=false())
    tag = Column(String, nullable=True)
    __table_args__ = (
        Index("ix_library_writing_revision_history_key", "project_id", "history_key", unique=True),
        Index("ix_library_writing_revision_timeline", "project_id", "recorded", "created_at", "history_key"),
    )


class WritingChange(Base):
    __tablename__ = "library_writing_change"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    project_id = Column(String, ForeignKey("library_writing_project.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(BigInteger, nullable=False)
    action = Column(String(32), nullable=False)
    actors = Column(JSON, nullable=False)
    files = Column(JSON, nullable=False)
    context = Column(JSON, nullable=True)
    __table_args__ = (Index("ix_library_writing_change_timeline", "project_id", "created_at", "id"),)


class WritingAnnotation(Base):
    __tablename__ = "library_writing_annotation"

    id = Column(String, primary_key=True)
    project_id = Column(String, ForeignKey("library_writing_project.id", ondelete="CASCADE"), nullable=False)
    path = Column(String, nullable=False)
    revision = Column(Integer, nullable=False)
    start_offset = Column(Integer, nullable=False)
    end_offset = Column(Integer, nullable=False)
    quote = Column(Text, nullable=False)
    content = Column(Text, nullable=False)
    user_id = Column(String, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    __table_args__ = (Index("ix_library_writing_annotation_project_path", "project_id", "path", "created_at"),)


WRITING_BLOB_CHUNK_BYTES = 1024**2
LEGACY_DICTIONARY_PATH = ".harper-dictionary.txt"


def writing_blob_digest(open_source, size: int) -> str:
    digest = hashlib.sha256()
    received = 0
    with open_source() as source:
        while chunk := source.read(WRITING_BLOB_CHUNK_BYTES):
            digest.update(chunk)
            received += len(chunk)
    if received != size:
        raise ValueError("Writing source size changed while reading")
    return digest.hexdigest()


def lock_writing_blob(db, digest: str) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": "writing-blob:" + digest})


def store_writing_blob(db, open_source, size: int, digest: str) -> None:
    lock_writing_blob(db, digest)
    if db.get(WritingBlob, digest) is not None:
        return
    db.execute(WritingBlob.__table__.insert().values(digest=digest, size_bytes=size))
    with open_source() as source:
        position = 0
        while chunk := source.read(WRITING_BLOB_CHUNK_BYTES):
            db.execute(WritingBlobChunk.__table__.insert().values(blob_hash=digest, position=position, data=chunk))
            position += 1


def iter_writing_blob(db, digest: str):
    rows = db.query(WritingBlobChunk.data).filter_by(blob_hash=digest).order_by(WritingBlobChunk.position).yield_per(1)
    for (chunk,) in rows:
        yield chunk


def iter_writing_blobs(db, digests):
    """(digest, chunk) for several blobs in one ordered query; a blob without chunks is empty."""
    rows = db.query(WritingBlobChunk.blob_hash, WritingBlobChunk.data).filter(
        WritingBlobChunk.blob_hash.in_(list(digests))).order_by(
        WritingBlobChunk.blob_hash, WritingBlobChunk.position).yield_per(1)
    yield from rows


def writing_contents(db, digests) -> dict[str, str]:
    parts = {digest: [] for digest in digests}
    for digest, chunk in iter_writing_blobs(db, parts):
        parts[digest].append(chunk)
    return {digest: b"".join(chunks).decode() for digest, chunks in parts.items()}


def writing_content(db, digest: str, figure: bool = False) -> str:
    from base64 import b64encode

    content = b"".join(iter_writing_blob(db, digest))
    return b64encode(content).decode("ascii") if figure else content.decode()


def writing_blob_scope(db, user_id: str | None, group_id: str | None):
    query = db.query(WritingRevision.blob_hash).join(WritingProject, WritingRevision.project_id == WritingProject.id)
    query = query.filter(WritingProject.group_id == group_id)
    if group_id is None:
        query = query.filter(WritingProject.owner_id == user_id)
    return query


def personal_writing_bytes(db, user_id: str) -> int:
    return db.query(func.coalesce(func.sum(WritingBlob.size_bytes), 0)).filter(
        WritingBlob.digest.in_(writing_blob_scope(db, user_id, None)),
    ).scalar()


def personal_quota(physical: dict, writing_bytes: int) -> dict:
    quota = physical["quota_bytes"]
    used = physical["quota_used_bytes"] + writing_bytes
    return {"quota_bytes": quota, "quota_used_bytes": used,
            "available_bytes": max(0, quota - used) if quota else 0}
