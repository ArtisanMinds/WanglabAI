"""Match native attachment references to the owner's retained upload originals."""

import hashlib
import os
import re
import stat
import time
from functools import lru_cache
from pathlib import PurePosixPath

from sqlalchemy import or_

from open_webui.internal.db import get_db
from open_webui.models.files import File, FileModel
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES


def native_file_reference(value: object) -> dict | None:
    """Validate the durable DSH file identity without accepting a path as authority."""
    if not isinstance(value, dict):
        return None
    attachment_id, name, size = (value.get(key) for key in ("attachmentId", "name", "bytes"))
    try:
        name_size = len(name.encode("utf-8")) if isinstance(name, str) else 0
    except UnicodeEncodeError:
        return None
    if (
        not isinstance(attachment_id, str)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", attachment_id) is None
        or not isinstance(name, str) or not name or name_size > 255
        or name in {".", ".."} or any(character in name for character in ("/", "\\", "\x00"))
        or isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_UPLOAD_BYTES
    ):
        return None
    return {"attachmentId": attachment_id, "name": name, "bytes": size}


@lru_cache(maxsize=512)
def _original_digest(path: str, identity: tuple[int, ...]) -> str | None:
    """Cache only a digest whose original file's inode and timestamps still match."""
    try:
        with open(path, "rb") as source:
            before = os.fstat(source.fileno())
            if _stat_identity(before) != identity or before.st_size > MAX_UPLOAD_BYTES:
                return None
            digest = hashlib.sha256()
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
            if _stat_identity(os.fstat(source.fileno())) != identity:
                return None
            return "sha256:" + digest.hexdigest()
    except OSError:
        return None


def _stat_identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def retained_attachment_reference(record) -> dict | None:
    """Read an admitted original identity, hashing legacy originals by revision."""
    metadata = record.meta if isinstance(record.meta, dict) else {}
    data = metadata.get("data") if isinstance(metadata.get("data"), dict) else {}
    for key in ("native_file_ref", "original_file_ref"):
        if (reference := native_file_reference(data.get(key))) is not None:
            return reference
    try:
        info = os.stat(record.path)
    except (OSError, TypeError):
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size != metadata.get("size"):
        return None
    digest_for_revision = (
        _original_digest
        if max(info.st_mtime_ns, info.st_ctime_ns) < time.time_ns() - 2_000_000_000
        else _original_digest.__wrapped__
    )
    digest = digest_for_revision(record.path, _stat_identity(info))
    return native_file_reference({"attachmentId": digest, "name": record.filename, "bytes": info.st_size})


def lookup_owned_native_attachment_refs(user_id: str, refs: list[dict]) -> list[tuple[FileModel, dict]]:
    """Return exact owned receipt records, verifying older originals by their digest.

    The caller separately authorizes a committed Executor destination. Native
    references written by upload admission are already digest-verified; older
    records are checked once per original file revision without editing them.
    """
    references = {}
    for value in refs:
        if (ref := native_file_reference(value)) is not None:
            references[(ref["attachmentId"], ref["name"], ref["bytes"])] = ref
    if not references:
        return []
    names = {ref["name"] for ref in references.values()}
    with get_db() as db:
        rows = db.query(File).filter(
            File.user_id == str(user_id),
            File.meta["data"]["native_receipt_id"].as_string().isnot(None),
            or_(File.filename.in_(names), File.meta["data"]["native_file_ref"]["name"].as_string().in_(names)),
        ).all()
        records = [FileModel.model_validate(row) for row in rows]

    found = []
    for record in records:
        metadata = record.meta if isinstance(record.meta, dict) else {}
        data = metadata.get("data") if isinstance(metadata.get("data"), dict) else {}
        if record.user_id != str(user_id) or not data.get("native_receipt_id"):
            continue
        saved = native_file_reference(data.get("native_file_ref"))
        if saved is not None:
            key = saved["attachmentId"], saved["name"], saved["bytes"]
            if key in references:
                found.append((record, references[key]))
            continue
        matching = [ref for ref in references.values()
                    if ref["name"] == record.filename and ref["bytes"] == metadata.get("size")]
        if not matching or not record.path:
            continue
        try:
            info = os.stat(record.path)
        except OSError:
            continue
        if info.st_size != metadata.get("size"):
            continue
        # A just-written file can change again before the filesystem clock ticks.
        digest_for_revision = (
            _original_digest
            if max(info.st_mtime_ns, info.st_ctime_ns) < time.time_ns() - 2_000_000_000
            else _original_digest.__wrapped__
        )
        digest = digest_for_revision(record.path, _stat_identity(info))
        for ref in matching:
            if digest == ref["attachmentId"]:
                found.append((record, ref))
    return found


def committed_attachment_path(key: object, destination: object) -> str | None:
    """Recover one canonical destination from current and older commit receipts."""
    if not isinstance(destination, dict):
        return None
    path = destination.get("absolute_path")
    if path is None and isinstance(key, str) and ":/" in key:
        root = key[key.index(":/") + 1:]
        relative = destination.get("path")
        if isinstance(relative, str) and relative and not relative.startswith("/"):
            path = str(PurePosixPath(root) / relative)
    if (
        not isinstance(path, str) or not path.startswith("/")
        or "\x00" in path or "\\" in path or ".." in path.split("/")
        or str(PurePosixPath(path)) != path
    ):
        return None
    return path
