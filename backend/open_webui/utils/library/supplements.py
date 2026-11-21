"""Supplementary materials: files of any type stored once by content (sha256).

Papers list them in metadata_json["supplements"]; a group share publishes its own list in
data["supplements"]. Removing a reference deletes the stored file only when nothing else
(any paper, deleted ones included, or active share) still lists the same bytes.
"""

import asyncio
import errno
import fcntl
import hashlib
import math
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request
from sqlalchemy import Text, cast, func

from open_webui.models.library import LibraryArtifact, LibraryBlock, LibraryDocument, LibraryEmbedding, LibraryGroupShare, LibraryJob, LibraryPaper
from open_webui.models.users import User
from open_webui.utils.library import service, storage
from open_webui.utils.upload_limits import MAX_SUPPLEMENT_BYTES, SUPPLEMENT_TOO_LARGE

MAX_SUPPLEMENTS = 100
KINDS = {
    "video": {"mp4", "webm", "mov", "m4v", "ogv", "mkv", "avi", "wmv", "flv", "mpg", "mpeg"},
    "audio": {"mp3", "m4a", "wav", "ogg", "oga", "opus", "aac", "flac", "weba"},
    "image": {"png", "jpg", "jpeg", "gif", "webp", "avif", "bmp", "tif", "tiff", "svg", "heic"},
    "pdf": {"pdf"},
    "document": {"doc", "docx", "ppt", "pptx", "odt", "odp", "rtf", "txt", "md", "tex", "epub", "pages", "key"},
    "data": {"csv", "tsv", "xls", "xlsx", "ods", "json", "xml", "parquet", "h5", "hdf5", "mat", "sav", "rds",
             "rdata", "dta", "npy", "npz", "sqlite", "db"},
    "archive": {"zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar", "zst"},
    "code": {"py", "ipynb", "r", "rmd", "m", "jl", "js", "ts", "c", "cpp", "h", "java", "sh", "sql", "do", "sas",
             "yaml", "yml", "toml", "html", "css"},
}
PLAYABLE = {"mp4", "webm", "mov", "m4v", "ogv", "mp3", "m4a", "wav", "ogg", "oga", "opus", "aac", "flac", "weba"}
# Served inline only when a browser renders them without running scripts.
INLINE_IMAGES = {"png", "jpg", "jpeg", "gif", "webp", "avif", "bmp"}
# Serve known video containers consistently, including attachments with legacy MIME metadata.
MEDIA_TYPES = {"mp4": "video/mp4", "mov": "video/mp4", "m4v": "video/mp4",
               "webm": "video/webm", "ogv": "video/ogg", "m4a": "audio/mp4"}
PROCESSING = ("translate", "archive", "index")
WECHAT_NAMES = re.compile(r"公众号|微信|推送|wechat", re.I)


@dataclass(frozen=True)
class Staged:
    path: Path
    name: str
    mime: str
    kind: str
    sha256: str
    size: int


def extension(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def classify(name: str, mime: str) -> str:
    ext = extension(name)
    for kind, extensions in KINDS.items():
        if ext in extensions:
            return kind
    major = mime.split("/")[0]
    return major if major in {"video", "audio", "image"} else "pdf" if mime == "application/pdf" else "other"


def default_processing(name: str, kind: str, *, legacy: bool = True) -> str:
    """Older WeChat PDFs used filenames in place of an explicit category."""
    if kind != "pdf":
        return "archive"
    stem = Path(name).stem
    if legacy and WECHAT_NAMES.search(stem):
        return "index"
    return "archive"


def processing_of(item: dict) -> str:
    return "archive" if item.get("processing") == "translate" else item.get("processing") or default_processing(item["name"], item["kind"])


def is_wechat(item: dict) -> bool:
    return item.get("category") == "wechat" or (
        "sequence" not in item and item["kind"] == "pdf" and processing_of(item) == "index"
        and bool(WECHAT_NAMES.search(item["name"]))
    )


def clean_name(name: str) -> str:
    name = Path((name or "").replace("\\", "/")).name.strip()
    if not name or name in {".", ".."} or "\x00" in name or len(name) > 255:
        raise HTTPException(422, "Invalid file name")
    return name


def blob_path(sha256: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise ValueError("Invalid supplementary material")
    return storage.library_root() / "supplements" / sha256[:2] / sha256


@contextmanager
def blob_lock():
    """Serialize publishing and releasing stored files across workers."""
    path = storage.library_root() / "supplements" / ".lock"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(path, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def declared_size(request: Request) -> int | None:
    declared = None
    for header, limit in (("x-file-size", MAX_SUPPLEMENT_BYTES), ("content-length", MAX_SUPPLEMENT_BYTES)):
        raw = request.headers.get(header)
        if raw is None:
            continue
        if not raw.isdigit():
            raise HTTPException(400, "Invalid upload size")
        if int(raw) > limit:
            raise HTTPException(413, SUPPLEMENT_TOO_LARGE)
        declared = declared if declared is not None else int(raw)
    return declared


async def stage(request: Request, name: str) -> Staged:
    """Stream the raw request body to a staging file, never holding it in memory."""
    name = clean_name(name)
    declared = declared_size(request)
    directory = storage.library_root() / "staging"
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True, mode=0o700)
    available = (await asyncio.to_thread(shutil.disk_usage, directory)).free
    if declared and declared > available:
        raise HTTPException(507, "Insufficient storage space")
    descriptor, temporary = tempfile.mkstemp(dir=directory)
    path, digest, size = Path(temporary), hashlib.sha256(), 0
    try:
        with os.fdopen(descriptor, "wb") as output:
            buffer = bytearray()
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_SUPPLEMENT_BYTES:
                    raise HTTPException(413, SUPPLEMENT_TOO_LARGE)
                if size > available:
                    raise HTTPException(507, "Insufficient storage space")
                digest.update(chunk)
                buffer += chunk
                if len(buffer) >= 4 * 1024 * 1024:
                    await asyncio.to_thread(output.write, bytes(buffer))
                    buffer.clear()
            await asyncio.to_thread(output.write, bytes(buffer))
            await asyncio.to_thread(os.fsync, output.fileno())
        if size == 0:
            raise HTTPException(400, "The file is empty")
    except BaseException as error:
        path.unlink(missing_ok=True)
        if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(507, "Insufficient storage space") from error
        raise
    mime = mimetypes.guess_type(name)[0] or request.headers.get("content-type", "").split(";")[0].strip()
    mime = mime if re.fullmatch(r"[\w.+-]+/[\w.+-]+", mime or "") else "application/octet-stream"
    return Staged(path, name, mime, classify(name, mime), digest.hexdigest(), size)


def retain(staged: Staged, commit):
    """Commit the reference, then publish the file; a failed commit leaves nothing behind."""
    with blob_lock():
        try:
            result = commit()
            target = blob_path(staged.sha256)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if target.is_file():
                staged.path.unlink(missing_ok=True)
            else:
                os.replace(staged.path, target)
            return result
        except BaseException:
            staged.path.unlink(missing_ok=True)
            raise


def references(db, sha256: str) -> int:
    pattern = f"%{sha256}%"
    rows = [*db.query(LibraryPaper.metadata_json).filter(cast(LibraryPaper.metadata_json, Text).like(pattern)),
            *db.query(LibraryGroupShare.data).filter(LibraryGroupShare.revoked_at.is_(None),
                                                     cast(LibraryGroupShare.data, Text).like(pattern))]
    return sum(item.get("sha256") == sha256 for (data,) in rows for item in (data or {}).get("supplements") or [])


def release(db, sha256s) -> None:
    """Call after committing the removal of references."""
    for sha256 in set(sha256s):
        with blob_lock():
            if not references(db, sha256):
                blob_path(sha256).unlink(missing_ok=True)


def attachment_prefix(kind: str, wechat: bool) -> str:
    return "wechat" if wechat else {"pdf": "supplement", "other": "file"}.get(kind, kind)


def assigned_name(kind: str, wechat: bool, original_name: str, items: list[dict], sequences=None) -> tuple[str, int]:
    prefix = attachment_prefix(kind, wechat)
    siblings = [item for item in items if attachment_prefix(item["kind"], is_wechat(item)) == prefix]
    sequence = max((sequences or {}).get(prefix, 0), len(siblings),
                   max((item.get("sequence", 0) for item in siblings), default=0)) + 1
    names = {Path(item["name"]).stem.casefold() for item in items}
    while f"{prefix}{sequence}" in names:
        sequence += 1
    return f"{prefix}{sequence}{Path(original_name).suffix.lower()}", sequence


def entry(staged: Staged, user_id: str, processing: str | None = None, category: str | None = None,
          *, items: list[dict], sequences=None) -> dict:
    if category == "wechat":
        if staged.kind != "pdf":
            raise HTTPException(422, "Choose a PDF file")
        processing = "index"
    name, sequence = assigned_name(staged.kind, category == "wechat", staged.name, items, sequences)
    return {"id": uuid.uuid4().hex, "name": name, "original_name": staged.name,
            "sequence": sequence, "size": staged.size, "mime": staged.mime,
            "kind": staged.kind, "sha256": staged.sha256, "note": "", "added_at": int(time.time()),
            "added_by": user_id, **({"category": category} if category else {}),
            "processing": "index" if staged.kind == "pdf" and processing == "index" else "archive"}


def summary(item: dict) -> dict:
    return {key: item.get(key) for key in ("name", "size", "kind")}


def items_of(record) -> list[dict]:
    data = record.metadata_json if isinstance(record, LibraryPaper) else record.data
    return list((data or {}).get("supplements") or [])


def add_entry(data: dict | None, staged: Staged, user_id: str, processing: str | None, category: str | None):
    data = data or {}
    items = data.get("supplements") or []
    sequences = data.get("supplement_sequences") or {}
    item = entry(staged, user_id, processing, category, items=items, sequences=sequences)
    prefix = attachment_prefix(staged.kind, category == "wechat")
    return item, {**data, "supplements": [*items, item], "supplement_sequences": {**sequences, prefix: item["sequence"]}}


def find(items: list[dict], supplement_id: str) -> dict:
    item = next((item for item in items if item.get("id") == supplement_id), None)
    if item is None:
        raise HTTPException(404, "Supplementary material not found")
    return item


def opened_papers(db, user_id: str, sha256s) -> dict[str, str]:
    """The viewer's own papers with these PDF bytes, by sha256."""
    if not sha256s:
        return {}
    rows = db.query(LibraryDocument.sha256, LibraryPaper.id).join(
        LibraryPaper, LibraryPaper.document_id == LibraryDocument.id).filter(
        LibraryPaper.user_id == user_id, LibraryPaper.deleted_at.is_(None), LibraryDocument.sha256.in_(set(sha256s)),
        func.coalesce(LibraryPaper.metadata_json["group_share_id"].as_string(), "") == "",
    ).order_by(LibraryPaper.created_at.desc())
    return dict(rows.all())


def indexed(item: dict) -> bool:
    return item["kind"] == "pdf" and processing_of(item) == "index"


def processing_states(db, user_id: str, sha256s, *, processor_id: str | None = None) -> dict[str, dict]:
    """Local index readiness for requested PDF hashes in the viewer or group scope."""
    from open_webui.utils.library import semantic

    sha256s = set(sha256s)
    if not sha256s:
        return {}
    own = opened_papers(db, user_id, sha256s)
    processed = {**own, **(opened_papers(db, processor_id, sha256s) if processor_id and processor_id != user_id else {})}
    rows = {row.id: row for row in db.query(
        LibraryPaper.id, LibraryPaper.user_id,
    ).filter(LibraryPaper.id.in_(set(processed.values())))} if processed else {}
    jobs = [(paper_id, kind) for paper_id, owner, kind in db.query(LibraryJob.paper_id, LibraryJob.user_id, LibraryJob.kind).filter(
        LibraryJob.paper_id.in_(list(rows)), LibraryJob.status.in_(("queued", "running")))
        if rows[paper_id].user_id == owner] if rows else []
    indexing = {paper_id for paper_id, kind in jobs if kind in {"parse", "embed"}}
    graphs = db.query(LibraryArtifact.paper_id).join(
        LibraryDocument, LibraryDocument.id == LibraryArtifact.document_id,
    ).filter(LibraryArtifact.paper_id.in_(rows), LibraryArtifact.kind == "graph",
        LibraryArtifact.source_version == LibraryDocument.sha256 + ":" + LibraryDocument.parse_version)
    if rows and semantic.configured():
        current_vectors = db.query(LibraryEmbedding.id).filter(
            LibraryEmbedding.block_id == LibraryBlock.id,
            LibraryEmbedding.user_id == LibraryBlock.user_id,
            LibraryEmbedding.document_id == LibraryBlock.document_id,
            LibraryEmbedding.source_version == LibraryArtifact.source_version,
            LibraryEmbedding.model_id == semantic.EMBED_MODEL, LibraryEmbedding.model_revision == semantic.EMBED_REVISION,
            LibraryEmbedding.dimension == semantic.DIMENSION).correlate(LibraryBlock, LibraryArtifact)
        missing = db.query(LibraryBlock.id).filter(
            LibraryBlock.document_id == LibraryDocument.id, LibraryBlock.user_id == LibraryDocument.user_id,
            LibraryBlock.parse_version == LibraryDocument.parse_version, func.length(func.trim(LibraryBlock.text)) > 0,
            ~current_vectors.exists()).correlate(LibraryDocument, LibraryArtifact)
        graphs = graphs.filter(~missing.exists())
    indexed_papers = {paper_id for paper_id, in graphs} if rows else set()
    result = {}
    for sha256 in sha256s:
        row = rows.get(processed.get(sha256))
        result[sha256] = {
            "paper_id": own.get(sha256),
            "state": "running" if row is not None and row.id in indexing else (
                "done" if row is not None and row.id in indexed_papers else "none"),
        }
    return result


def file_info(item: dict) -> dict:
    return {**{key: item.get(key) for key in ("id", "name", "size", "mime", "kind", "note", "added_at", "added_by")},
            "preview": preview(item), "duration": item.get("duration"), "processing": processing_of(item),
            "category": "wechat" if is_wechat(item) else None}


def public_items(db, user_id: str, items: list[dict], *, processor_id: str | None = None) -> list[dict]:
    """Expose local index readiness only for indexed attachments."""
    names = {row.id: row.name for row in db.query(User.id, User.name).filter(
        User.id.in_({item.get("added_by") for item in items}))} if items else {}
    states = processing_states(db, user_id, [item["sha256"] for item in items if indexed(item)],
                               processor_id=processor_id)
    result = []
    for item in items:
        state = states.get(item["sha256"]) if indexed(item) else None
        state = state or {"paper_id": None, "state": "none"}
        result.append({**file_info(item), "added_by_name": names.get(item.get("added_by"), ""), **state})
    return result


def composition(items: list[dict]) -> dict | None:
    """Count, total size and kinds (in a fixed order) of a list; None without files."""
    if not items:
        return None
    kinds = dict.fromkeys((*KINDS, "other"), 0)
    wechat = size = 0
    for item in items:
        kind = item["kind"]
        kinds[kind] = kinds.get(kind, 0) + 1
        size += int(item.get("size") or 0)
        wechat += is_wechat(item)
    videos = kinds["video"] + kinds["audio"]
    return {"count": len(items), "size": size, "kinds": {k: n for k, n in kinds.items() if n},
            "tabs": {"data": len(items) - videos - wechat, "videos": videos, "wechat": wechat}}


def summaries(db, user_id: str, lists: dict[str, list[dict]], *, processor_id: str | None = None) -> dict[str, dict | None]:
    """Summarize file types and local indexes without loading paper guide records."""
    states = processing_states(db, user_id, [item["sha256"] for items in lists.values() for item in items if indexed(item)],
                               processor_id=processor_id)
    result = {}
    for key, items in lists.items():
        summary = composition(items)
        if summary is not None:
            tracked = [states[item["sha256"]]["state"]
                       for item in items if indexed(item)]
            summary["state"] = None if not tracked else "running" if "running" in tracked else (
                "done" if all(state == "done" for state in tracked) else "none")
        result[key] = summary
    return result


MEDIA = {"video", "audio"}
MAX_PROBES = 20


def probe_duration(path: Path) -> float | None:
    """Seconds of a video or audio file, read from its container by ffprobe; None when unknown."""
    try:
        output = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                                capture_output=True, text=True, timeout=30, check=False).stdout
        seconds = float(output.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return round(seconds, 1) if math.isfinite(seconds) and seconds > 0 else None


def unmeasured(items: list[dict]) -> bool:
    return any(item["kind"] in MEDIA and "duration" not in item for item in items)


def measure(model, record_id: str) -> None:
    """Background task: keep each media file's duration in its item, measured once (None when unknown)."""
    with service.get_db() as db:
        record = db.get(model, record_id)
        pending = [item for item in items_of(record) if item["kind"] in MEDIA and "duration" not in item][:MAX_PROBES] if record else []
    durations = {}
    for item in pending:
        try:
            durations[item["id"]] = probe_duration(blob_path(item["sha256"]))
        except ValueError:
            durations[item["id"]] = None
    if not durations:
        return
    with service.get_db() as db:
        record = db.query(model).filter_by(id=record_id).with_for_update().first()
        if record is None:
            return
        items = [{**item, "duration": durations[item["id"]]} if item["id"] in durations and "duration" not in item else item
                 for item in items_of(record)]
        if model is LibraryPaper:
            record.metadata_json = {**(record.metadata_json or {}), "supplements": items}
        else:
            record.data = {**(record.data or {}), "supplements": items}
        db.commit()


def preview(item: dict) -> str | None:
    """How the browser shows the file in place: a player, an image, a PDF viewer, or not at all (download)."""
    ext = extension(item["name"])
    if item["kind"] in {"video", "audio"}:
        return item["kind"] if ext in PLAYABLE else None
    return "image" if ext in INLINE_IMAGES else "pdf" if item["kind"] == "pdf" else None


def response(item: dict, *, download: bool = False):
    from open_webui.utils.opened_file_response import OpenedFileResponse

    inline = not download and preview(item) is not None
    media_type = MEDIA_TYPES.get(extension(item["name"]), item["mime"]) if inline else "application/octet-stream"
    try:
        source = open(blob_path(item["sha256"]), "rb")
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(404, "Supplementary material not found") from error
    try:
        return OpenedFileResponse(source, media_type=media_type, filename=item["name"],
            content_disposition_type="inline" if inline else "attachment",
            headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
                     # Browser PDF viewers need scripts; other inline files never run any.
                     **({} if item["kind"] == "pdf" else {"Content-Security-Policy": "sandbox"})})
    except BaseException:
        source.close()
        raise


def add_to_paper(db, user_id: str, paper_id: str, staged: Staged, processing: str | None = None, category: str | None = None) -> dict:
    paper = service.require_paper(db, user_id, paper_id, lock=True)
    if (paper.metadata_json or {}).get("group_share_id"):
        raise HTTPException(409, "Add supplementary materials to papers in your own library")
    items = items_of(paper)
    if len(items) >= MAX_SUPPLEMENTS:
        raise HTTPException(409, "This paper already has 100 supplementary materials")
    item, paper.metadata_json = add_entry(paper.metadata_json, staged, user_id, processing, category)
    paper.updated_at = int(time.time())
    return item


def update_on_paper(db, user_id: str, paper_id: str, supplement_id: str, changes: dict) -> dict:
    paper = service.require_paper(db, user_id, paper_id, lock=True)
    items = items_of(paper)
    item = find(items, supplement_id)
    updated = updated_entry(item, changes, items)
    if updated["name"] != item["name"]:
        rename_readings(db, paper_id, item["id"], updated["name"], shared=False)
    paper.metadata_json = {**(paper.metadata_json or {}),
                           "supplements": [updated if entry is item else entry for entry in items]}
    paper.updated_at = int(time.time())
    return updated


def updated_entry(item: dict, changes: dict, items: list[dict]) -> dict:
    if "name" in changes:
        changes["name"] = clean_name(changes["name"])
        if extension(changes["name"]) != extension(item["name"]):
            raise HTTPException(422, "Keep the file extension")
        if any(other["id"] != item["id"] and other["name"].casefold() == changes["name"].casefold() for other in items):
            raise HTTPException(409, "A file with this name already exists")
    check_processing(item, changes.get("processing"))
    updated = {**item, **changes}
    if is_wechat(item):
        updated["category"] = "wechat"
    return updated


def rename_readings(db, owner_id: str, supplement_id: str, name: str, *, shared: bool):
    origin = LibraryPaper.metadata_json["supplement_of"]
    for paper in db.query(LibraryPaper).filter(
        origin["share_id" if shared else "paper_id"].as_string() == owner_id,
        origin["supplement_id"].as_string() == supplement_id, LibraryPaper.deleted_at.is_(None),
    ):
        paper.title = Path(name).stem or name
        service.refresh_search(paper)


def check_processing(item: dict, processing: str | None):
    if processing and processing != "index" and is_wechat(item):
        raise HTTPException(422, "WeChat PDFs are indexed in their original language")
    if processing == "translate":
        raise HTTPException(422, "AI guides are available for main papers only")
    if processing == "index" and item["kind"] != "pdf":
        raise HTTPException(422, "Only PDF supplementary materials are indexed")


def save_local_graph(db, paper, document, blocks) -> bool:
    from open_webui.utils.library.graph_index import local_passage_graph
    from open_webui.utils.library.model_gateway import cache_key

    version = f"{document.sha256}:{document.parse_version}"
    existing = db.query(LibraryArtifact.id).filter_by(user_id=paper.user_id, paper_id=paper.id,
        source_version=version, kind="graph").first()
    if existing or not blocks:
        return bool(existing)
    data = local_passage_graph(blocks, user_id=paper.user_id, document_id=document.id,
                               parse_version=document.parse_version)
    db.add(LibraryArtifact(id=str(uuid.uuid4()), user_id=paper.user_id, paper_id=paper.id,
        document_id=document.id, kind="graph", cache_key=cache_key("supplement-local-graph-v1", version),
        source_version=version, data=data, created_at=int(time.time())))
    return True


def index_paper(db, user_id: str, item: dict, origin: dict, *, folder_id: str | None = None) -> list[dict]:
    from open_webui.utils.library import semantic

    paper, document, _, _ = open_as_paper(db, user_id, item, origin, folder_id=folder_id, parse=False)
    paper = service.require_paper(db, user_id, paper.id, lock=True)
    current = db.query(LibraryJob.kind, LibraryJob.options["local_index"].as_boolean()).filter_by(user_id=user_id, paper_id=paper.id).filter(
        LibraryJob.kind.in_(("parse", "embed")), LibraryJob.status.in_(("queued", "running"))).all()
    active = {kind for kind, _ in current}
    if "parse" in active or not document.parse_version or document.status in {"uploaded", "no_text", "needs_ocr"}:
        if any(kind == "parse" and local for kind, local in current):
            return []
        return [service.record_dict(service.enqueue_job(db, user_id, paper.id, "parse", options={"local_index": True}))]
    blocks = [service.record_dict(block) for block in db.query(LibraryBlock).filter_by(
        user_id=user_id, document_id=document.id, parse_version=document.parse_version)]
    save_local_graph(db, paper, document, blocks)
    if "embed" in active or not blocks or not semantic.configured():
        return []
    status = semantic.readiness(db, user_id, paper_ids=[paper.id])
    if status["status"] == "ready":
        return []
    return [service.record_dict(service.enqueue_job(db, user_id, paper.id, "embed"))]


def remove_from_paper(db, user_id: str, paper_id: str, supplement_id: str) -> str:
    paper = service.require_paper(db, user_id, paper_id, lock=True)
    items = items_of(paper)
    item = find(items, supplement_id)
    paper.metadata_json = {**(paper.metadata_json or {}), "supplements": [entry for entry in items if entry is not item]}
    paper.updated_at = int(time.time())
    return item["sha256"]


def open_as_paper(db, user_id: str, item: dict, origin: dict, *, folder_id: str | None = None, parse: bool = True):
    """Return (paper, document, job, created): the reader's own paper for these PDF bytes.

    The bytes are referenced, not copied: an existing stored document with the same content,
    otherwise a hard link to the supplementary file. `parse=False` leaves the text to be copied
    from processing done elsewhere.
    """
    from open_webui.utils.library.workspace import ensure_library_folder, require_library_folder

    if item["kind"] != "pdf":
        raise HTTPException(415, "Only PDF supplementary materials open as papers")
    existing = opened_papers(db, user_id, [item["sha256"]]).get(item["sha256"])
    if existing:
        paper = service.require_paper(db, user_id, existing)
        return paper, service.require_document(db, paper), None, False
    source = db.query(LibraryDocument).filter_by(sha256=item["sha256"]).order_by(LibraryDocument.created_at).first()
    if source is not None and storage.get_document_path(source).is_file():
        stored = storage.StoredPDF(source.storage_key, item["name"], item["sha256"], item["size"], shared=True)
    else:
        try:
            stored = storage.link_pdf(blob_path(item["sha256"]), item["name"], item["sha256"], item["size"])
        except FileNotFoundError as error:
            raise HTTPException(404, "Supplementary material not found") from error
    try:
        folder = require_library_folder(db, user_id, folder_id) if folder_id else ensure_library_folder(db, user_id)
        paper, document, _ = service.create_paper(db, user_id, stored, source={"kind": "supplement", **origin},
                                                  folder_id=folder.id, duplicate_policy="add")
        paper.title = (Path(item["name"]).stem or item["name"])[:1000]
        paper.metadata_json = {**(paper.metadata_json or {}), "supplement_of": origin}
        service.refresh_search(paper)
        job = service.enqueue_job(db, user_id, paper.id, "parse") if parse and document.status == "uploaded" else None
        db.flush()
        return paper, document, job, True
    except BaseException:
        storage.discard_staged_pdf(stored)
        raise
