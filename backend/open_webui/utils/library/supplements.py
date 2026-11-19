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

from open_webui.models.library import LibraryDocument, LibraryGroupShare, LibraryJob, LibraryPaper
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
# QuickTime H.264 plays in every browser when announced as MP4.
MEDIA_TYPES = {"mov": "video/mp4", "m4v": "video/mp4", "m4a": "audio/mp4"}
PROCESSING = ("translate", "archive")
# Administrative PDFs (certificates, permits, ethics approvals, consent forms, contracts) are kept, not translated.
ARCHIVE_NAMES = re.compile(
    r"certific|licen[cs]|permit|approv|ethic|consent|biosafety|bio-safety|(?<![a-z])irb(?![a-z])|iacuc"
    r"|animal[\s_-]*(?:use[\s_-]*)?protocol|证书|证明|许可|批件|批复|批准|伦理|知情同意|备案|资质|合同|协议|授权", re.I)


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


def default_processing(name: str, kind: str) -> str:
    """Translate (parse, index, AI guide) ordinary PDF supplements; keep everything else as an archive."""
    return "translate" if kind == "pdf" and not ARCHIVE_NAMES.search(Path(name).stem) else "archive"


def processing_of(item: dict) -> str:
    return item.get("processing") or default_processing(item["name"], item["kind"])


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


def entry(staged: Staged, user_id: str, processing: str | None = None) -> dict:
    return {"id": uuid.uuid4().hex, "name": staged.name, "size": staged.size, "mime": staged.mime,
            "kind": staged.kind, "sha256": staged.sha256, "note": "", "added_at": int(time.time()),
            "added_by": user_id,
            "processing": (processing or default_processing(staged.name, staged.kind)) if staged.kind == "pdf" else "archive"}


def summary(item: dict) -> dict:
    return {key: item.get(key) for key in ("name", "size", "kind")}


def items_of(record) -> list[dict]:
    data = record.metadata_json if isinstance(record, LibraryPaper) else record.data
    return list((data or {}).get("supplements") or [])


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


def translated(item: dict) -> bool:
    return item["kind"] == "pdf" and processing_of(item) == "translate"


def _one_line(text, limit=200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def processing_states(db, user_id: str, sha256s, *, processor_id: str | None = None) -> dict[str, dict]:
    """By PDF sha256: the viewer's own paper for it (`paper_id`), and the processing that counts (`state`,
    a one-line `summary` from its AI guide). That processing is the viewer's own unless `processor_id`
    names the account that processes them (a group's funding manager); the viewer's copy shows where that
    account has none."""
    from open_webui.utils.library.groups import processing_state

    sha256s = set(sha256s)
    if not sha256s:
        return {}
    own = opened_papers(db, user_id, sha256s)
    processed = {**own, **(opened_papers(db, processor_id, sha256s) if processor_id and processor_id != user_id else {})}
    rows = {row.id: row for row in db.query(
        LibraryPaper.id, LibraryPaper.user_id, LibraryPaper.metadata_json["guide"].label("guide"),
        LibraryPaper.metadata_json["bib"]["summary"].as_string().label("summary"),
    ).filter(LibraryPaper.id.in_(set(processed.values())))} if processed else {}
    active = {paper_id for paper_id, owner in db.query(LibraryJob.paper_id, LibraryJob.user_id).filter(
        LibraryJob.paper_id.in_(list(rows)), LibraryJob.status.in_(("queued", "running")))
        if rows[paper_id].user_id == owner} if rows else set()
    result = {}
    for sha256 in sha256s:
        row = rows.get(processed.get(sha256))
        guide = row.guide if row is not None and isinstance(row.guide, dict) else {}
        sections = [section for section in guide.get("sections") or [] if isinstance(section, dict)]
        result[sha256] = {
            "paper_id": own.get(sha256),
            "state": processing_state(guide, {"active_job": row.id in active}) if row is not None else "none",
            "summary": _one_line((row.summary if row is not None else "") or (sections[0].get("content") if sections else "")),
        }
    return result


def public_items(db, user_id: str, items: list[dict], *, processor_id: str | None = None) -> list[dict]:
    """`state` is the processing of a PDF to translate: AI guide done, running, or none (see processing_states).
    `paper_id` is the viewer's own reading of it, if any."""
    names = {row.id: row.name for row in db.query(User.id, User.name).filter(
        User.id.in_({item.get("added_by") for item in items}))} if items else {}
    states = processing_states(db, user_id, [item["sha256"] for item in items if item["kind"] == "pdf"],
                               processor_id=processor_id)
    result = []
    for item in items:
        state = states.get(item["sha256"]) or {"paper_id": None, "state": "none", "summary": ""}
        result.append({**{key: item.get(key) for key in ("id", "name", "size", "mime", "kind", "note", "added_at", "added_by")},
                       "added_by_name": names.get(item.get("added_by"), ""), "preview": preview(item),
                       "duration": item.get("duration"), "processing": processing_of(item), **state})
    return result


def composition(items: list[dict]) -> dict | None:
    """Count, total size and kinds (in a fixed order) of a list; None without files."""
    if not items:
        return None
    order = [*KINDS, "other"]
    kinds = {}
    for item in sorted(items, key=lambda entry: order.index(entry["kind"]) if entry["kind"] in order else len(order)):
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
    return {"count": len(items), "size": sum(int(item.get("size") or 0) for item in items), "kinds": kinds}


def summaries(db, user_id: str, lists: dict[str, list[dict]], *, processor_id: str | None = None) -> dict[str, dict | None]:
    """A compact summary per paper or share, with one processing state for its PDFs to translate:
    running if any runs, done when all are done, none otherwise, and None when none is translated."""
    states = processing_states(db, user_id, [item["sha256"] for items in lists.values() for item in items if translated(item)],
                               processor_id=processor_id)
    result = {}
    for key, items in lists.items():
        summary = composition(items)
        if summary is not None:
            tracked = [states[item["sha256"]]["state"] for item in items if translated(item)]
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


def add_to_paper(db, user_id: str, paper_id: str, staged: Staged, processing: str | None = None) -> dict:
    paper = service.require_paper(db, user_id, paper_id, lock=True)
    if (paper.metadata_json or {}).get("group_share_id"):
        raise HTTPException(409, "Add supplementary materials to papers in your own library")
    items = items_of(paper)
    if len(items) >= MAX_SUPPLEMENTS:
        raise HTTPException(409, "This paper already has 100 supplementary materials")
    item = entry(staged, user_id, processing)
    paper.metadata_json = {**(paper.metadata_json or {}), "supplements": [*items, item]}
    paper.updated_at = int(time.time())
    return item


def update_on_paper(db, user_id: str, paper_id: str, supplement_id: str, changes: dict) -> dict:
    paper = service.require_paper(db, user_id, paper_id, lock=True)
    items = items_of(paper)
    item = find(items, supplement_id)
    if "name" in changes:
        changes["name"] = clean_name(changes["name"])
        if extension(changes["name"]) != extension(item["name"]):
            raise HTTPException(422, "Keep the file extension")
    check_processing(item, changes.get("processing"))
    updated = {**item, **changes}
    paper.metadata_json = {**(paper.metadata_json or {}),
                           "supplements": [updated if entry is item else entry for entry in items]}
    paper.updated_at = int(time.time())
    return updated


def check_processing(item: dict, processing: str | None):
    if processing == "translate" and item["kind"] != "pdf":
        raise HTTPException(422, "Only PDF supplementary materials are translated")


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
