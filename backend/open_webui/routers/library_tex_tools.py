"""CPU-only compilation and proofreading of an authorized Library project."""
import asyncio
import difflib
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import uuid
import time
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from typing import Literal

import aiohttp
from anyio import open_file
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from open_webui.env import DATA_DIR
from open_webui.internal.db import get_db
from open_webui.models.groups import Group, GroupMember
from open_webui.models.library_writing import iter_writing_blob
from open_webui.routers.agent_files import MAX_WORKSPACE_ARCHIVE_ENTRIES, WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE
from open_webui.routers.library_tex_collaboration import proofreading_event, publish_dictionary_word, publish_proofreading
from open_webui.routers.library_writing import (
    SourceRevision, _can_edit, _project, add_dictionary_word, dictionary_words, proofreading_source, relative_path, tool_source_rows,
)
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library import groups, writing_proofreading
from open_webui.utils.library.model_gateway import (
    json_response, library_model_catalog, writing_reasoning_effort, openwebui_complete, text_reasoning_levels,
)

router = APIRouter(prefix="/tex/projects")
slots = asyncio.Semaphore(max(1, int(os.environ.get("LIBRARY_TEX_CONCURRENCY", "8"))))
# Proofreading has its own service; it must not wait behind compiles for a TeX slot.
proofreading_slots = asyncio.Semaphore(4)
proofreading_jobs: dict[tuple[str, str, int], asyncio.Task] = {}
TEX_STAGING_DIR = Path(os.environ.get("LIBRARY_TEX_STAGING_DIR", str(DATA_DIR / "library-tex")))
TEX_BROKER_SOCKET = os.environ.get("LIBRARY_TEX_BROKER_SOCKET")
PROOFREADING_URL = os.environ.get("LIBRARY_TEX_PROOFREADING_URL")
SYNCTEX_MAX_AGE = 2 * 60 * 60
PDF_CACHE_BYTES = 256 * 1024**2


class ToolInput(BaseModel):
    entry: str = Field(default="main.tex", max_length=240)
    revisions: dict[str, int] = Field(max_length=MAX_WORKSPACE_ARCHIVE_ENTRIES)
    preview_key: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


class ProofreadingSpan(BaseModel):
    char_start: int = Field(ge=0, strict=True)
    char_end: int = Field(gt=0, strict=True)


class ProofreadingSkip(SourceRevision):
    rule: str = Field(min_length=1, max_length=200)
    span: ProofreadingSpan


class DictionaryWord(BaseModel):
    word: str = Field(min_length=1, max_length=200)


DictionaryScope = Literal["personal", "project", "group"]


class SuggestInput(ToolInput):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    model: str | None = Field(default=None, min_length=1, max_length=300)
    instruction: str = Field(min_length=1, max_length=2000)
    intent: Literal["edit", "ask"] = "edit"
    reasoning_effort: str | None = Field(default=None, max_length=16)
    include_diff: bool = False
    previous_question: str = Field(default="", max_length=2000)
    previous_answer: str = Field(default="", max_length=24000)
    search: bool = False


class SyncToPDF(ToolInput):
    path: str = Field(max_length=240)
    line: int = Field(gt=0, lt=2**31)


class SyncToSource(ToolInput):
    page: int = Field(gt=0, lt=2**31)
    x: float = Field(ge=-1_000_000, le=1_000_000)
    y: float = Field(ge=-1_000_000, le=1_000_000)


def snapshot_from_rows(form, rows):
    return form.model_copy(update={"revisions": {row.path: row.revision for row in rows}})


def current_compile_snapshot(user, project_id, form):
    with get_db() as db:
        rows = tool_source_rows(db, str(user.id), project_id, form.entry, None, whole_project=True)
        return snapshot_from_rows(form, rows)


def check_staging_space(directory, required=0):
    if shutil.disk_usage(directory).free < required + WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE:
        raise HTTPException(507, "Not enough temporary storage to compile this project")


def stage_sources(user, project_id, form, source_dir, stopped):
    with get_db() as db:
        rows = tool_source_rows(db, str(user.id), project_id, form.entry, None, whole_project=True)
        sizes = {row.blob_hash: row.size_bytes for row in rows}
        check_staging_space(source_dir, sum(sizes.values()))
        staged = {}
        written_since_check = 0
        for row in rows:
            if stopped.is_set():
                return
            if not relative_path(row.path):
                raise HTTPException(422, "Invalid TeX source path")
            target = source_dir / row.path
            target.parent.mkdir(parents=True, exist_ok=True)
            if row.blob_hash in staged:
                target.hardlink_to(staged[row.blob_hash])
                continue
            with target.open("xb") as output:
                for chunk in iter_writing_blob(db, row.blob_hash):
                    if stopped.is_set():
                        return
                    written_since_check += output.write(chunk)
                    if written_since_check >= 16 * 1024**2:
                        check_staging_space(source_dir)
                        written_since_check = 0
            target.chmod(0o644)
            staged[row.blob_hash] = target
        for directory, _, _ in os.walk(source_dir):
            os.chmod(directory, 0o755)
        return snapshot_from_rows(form, rows)


def lint_source(user, project_id, path, revisions, *, load=False, require_edit=False):
    with get_db() as db:
        return proofreading_source(db, str(user.id), project_id, path, revisions, load=load, require_edit=require_edit)


def preview_key(project_id, form, image_id):
    identity = json.dumps([project_id, form.entry, form.revisions, image_id], sort_keys=True).encode()
    return hashlib.sha256(identity).hexdigest()


async def broker_request(method, endpoint, payload=None):
    if not TEX_BROKER_SOCKET:
        raise HTTPException(503, "TeX compiler service is unavailable")
    timeout = aiohttp.ClientTimeout(total=330, connect=5)
    connector = aiohttp.UnixConnector(path=TEX_BROKER_SOCKET)
    try:
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            async with session.request(method, f"http://localhost{endpoint}", json=payload) as response:
                if response.status == 204:
                    return None
                if response.status not in (200, 422, 502, 503, 504, 507):
                    raise HTTPException(502, "TeX compiler service returned an invalid response")
                result = await response.json()
                if not isinstance(result, dict):
                    raise HTTPException(502, "TeX compiler service returned an invalid response")
                if response.status != 200:
                    detail = result.get("detail")
                    raise HTTPException(response.status, detail if isinstance(detail, str) else "TeX compiler service failed")
                return result
    except TimeoutError as error:
        raise HTTPException(504, "TeX compiler service timed out") from error
    except aiohttp.ClientConnectorError as error:
        raise HTTPException(503, "TeX compiler service is unavailable") from error
    except (aiohttp.ClientError, ValueError) as error:
        raise HTTPException(502, "TeX compiler service returned an invalid response") from error


def broker_image(result):
    if not result or not isinstance(result.get("image_id"), str) or not result["image_id"]:
        raise HTTPException(502, "TeX compiler service returned an invalid image")
    return result["image_id"]


async def compiler_image_id():
    return broker_image(await broker_request("GET", "/image"))


async def run_lint(source, entry):
    if not PROOFREADING_URL:
        raise HTTPException(503, "Proofreading service is unavailable")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45, connect=5)) as session:
            async with session.post(PROOFREADING_URL, json={"entry": entry, "source": source},
                                    allow_redirects=False) as response:
                if response.status not in (200, 400, 413, 422, 502, 503, 504):
                    raise HTTPException(502, "Proofreading service returned an invalid response")
                result = await response.json()
                if not isinstance(result, dict):
                    raise HTTPException(502, "Proofreading service returned an invalid response")
                if response.status != 200:
                    detail = result.get("detail")
                    raise HTTPException(response.status, detail if isinstance(detail, str) else "Proofreading service failed")
                return result
    except TimeoutError as error:
        raise HTTPException(504, "Proofreading timed out") from error
    except aiohttp.ClientConnectorError as error:
        raise HTTPException(503, "Proofreading service is unavailable") from error
    except (aiohttp.ClientError, ValueError) as error:
        raise HTTPException(502, "Proofreading service returned an invalid response") from error


def aux_cache_key(project_id, entry, image_id):
    return hashlib.sha256(json.dumps([project_id, entry, image_id]).encode()).hexdigest()


async def run_compiler(job_dir, entry, cache):
    return broker_image(await broker_request("POST", "/compile", {"job_id": job_dir.name, "entry": entry, "cache": cache}))


async def allocate_compiler_job():
    result = await broker_request("POST", "/jobs")
    job_id = result.get("job_id") if result else None
    if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(502, "TeX compiler service returned an invalid job")
    return job_id


async def remove_compiler_job(job_id):
    removing = asyncio.create_task(broker_request("DELETE", f"/jobs/{job_id}"))
    try:
        await asyncio.shield(removing)
    except asyncio.CancelledError:
        await removing
        raise


@asynccontextmanager
async def compiler_job():
    allocating = asyncio.create_task(allocate_compiler_job())
    try:
        job_id = await asyncio.shield(allocating)
    except asyncio.CancelledError:
        await remove_compiler_job(await allocating)
        raise
    try:
        yield TEX_STAGING_DIR / job_id
    finally:
        await remove_compiler_job(job_id)


def open_compiler_file(path):
    try:
        output = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
    except OSError as error:
        raise HTTPException(502, "Invalid TeX compiler output") from error
    if not stat.S_ISREG(os.fstat(output.fileno()).st_mode):
        output.close()
        raise HTTPException(502, "Invalid TeX compiler output")
    return output


def sync_map(key):
    return TEX_STAGING_DIR / "previews" / f"{key}.synctex.gz"


def fresh_sync_map(key):
    path = sync_map(key)
    try:
        return path.stat().st_mtime >= time.time() - SYNCTEX_MAX_AGE
    except FileNotFoundError:
        return False


def retain_sync_map(source, key):
    if not source.exists():
        return
    target = sync_map(key)
    expires = time.time() - SYNCTEX_MAX_AGE
    for path in target.parent.glob("*.synctex.gz"):
        try:
            if path.stat().st_mtime < expires:
                path.unlink()
        except FileNotFoundError:
            pass
    with open_compiler_file(source) as mapping:
        if mapping.read(2) == b"\x1f\x8b":
            source.replace(target)


class CompiledPDFResponse(StreamingResponse):
    def __init__(self, path, size, key):
        self.path = path
        super().__init__(self.read_pdf(), media_type="application/pdf", headers={
            "Cache-Control": "private, no-store", "Content-Length": str(size), "X-Preview-Key": key,
        })

    async def read_pdf(self):
        async with await open_file(self.path, "rb") as pdf:
            while chunk := await pdf.read(256 * 1024):
                yield chunk

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await self.body_iterator.aclose()
            finally:
                os.unlink(self.path)


def compilation_log_path(project_id, key):
    digest = hashlib.sha256(f"{project_id}:{key}".encode()).hexdigest()
    return TEX_STAGING_DIR / "previews" / f"{digest}.log"


def failed_log_path(key):
    return TEX_STAGING_DIR / "previews" / f"failed-{key}.log"


def cached_failure(key):
    try:
        path = failed_log_path(key)
        if path.stat().st_mtime >= time.time() - SYNCTEX_MAX_AGE:
            return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        pass
    return None


def cached_pdf_path(key):
    return TEX_STAGING_DIR / "previews" / f"compiled-{key}.pdf"


def prune_cached_pdfs():
    expires = time.time() - SYNCTEX_MAX_AGE
    retained = []
    for path in (TEX_STAGING_DIR / "previews").glob("compiled-*.pdf"):
        info = path.stat()
        retained.append((info.st_mtime, info.st_size, path))
    total = 0
    for modified, size, path in sorted(retained, reverse=True):
        if modified < expires or total + size > PDF_CACHE_BYTES:
            path.unlink()
        else:
            total += size


def link_pdf(source):
    # An in-flight stream keeps its own link while the retained file can expire or be replaced.
    path = TEX_STAGING_DIR / "previews" / f"preview-{uuid.uuid4().hex}.pdf"
    os.link(source, path, follow_symlinks=False)
    return path


def preview_pdf_response(source, size, key, project_id):
    response = CompiledPDFResponse(link_pdf(source), size, key)
    if compilation_log_path(project_id, key).is_file():
        response.headers["X-Compile-Log"] = key
    return response


def retained_pdf(key):
    source = cached_pdf_path(key)
    try:
        info = source.stat()
    except FileNotFoundError:
        return None
    return (source, info.st_size) if info.st_mtime >= time.time() - SYNCTEX_MAX_AGE else None


def retained_pdf_response(project_id, key):
    if retained := retained_pdf(key):
        return preview_pdf_response(*retained, key, project_id)
    return None


def compiled_response(output_dir, key, project_id):
    with open_compiler_file(output_dir / "result.json") as metadata:
        try:
            if os.fstat(metadata.fileno()).st_size > 128 * 1024:
                raise ValueError("Compiler result is too large")
            result = json.load(metadata)
        except (UnicodeDecodeError, ValueError) as error:
            raise HTTPException(502, "Invalid TeX compiler output") from error
    log_file = output_dir / "result.log"
    if log_file.exists():
        failure = None
        with open_compiler_file(log_file) as log:
            if os.fstat(log.fileno()).st_size > 2 * 1024**2:
                raise HTTPException(502, "Compiler log exceeds its output limit")
            if isinstance(result, dict) and result.get("error") and not result.get("pdf"):
                failure = log.read().decode(errors="replace") or result["error"]
                if result["error"] == "TeX compilation failed":
                    # The same sources fail the same way, so a repeated compile returns this log at once.
                    failed_log_path(key).write_text(failure, encoding="utf-8")
        for old in (TEX_STAGING_DIR / "previews").glob("*.log"):
            try:
                if old.stat().st_mtime < time.time() - SYNCTEX_MAX_AGE:
                    old.unlink()
            except FileNotFoundError:
                pass
        if failure:
            raise HTTPException(422, failure)
        log_file.replace(compilation_log_path(project_id, key))
    if isinstance(result, dict) and isinstance(result.get("error"), str) and not result.get("pdf"):
        raise HTTPException(422, result["error"])
    if not isinstance(result, dict) or result.get("pdf") is not True:
        raise HTTPException(502, "Invalid TeX compiler output")

    source = output_dir / "result.pdf"
    with open_compiler_file(source) as pdf:
        if pdf.read(5) != b"%PDF-":
            raise HTTPException(502, "Invalid TeX compiler output")
        size = os.fstat(pdf.fileno()).st_size
    retain_sync_map(output_dir / "result.synctex.gz", key)
    link = link_pdf(source)
    try:
        if size <= PDF_CACHE_BYTES:
            source.replace(cached_pdf_path(key))
        prune_cached_pdfs()
        return link, size
    except BaseException:
        os.unlink(link)
        raise


class CompileJob:
    """One compilation of a project entry, shared by every request it satisfies."""

    def __init__(self):
        self.key = None  # unset while queued, so any newer save joins and the job compiles the latest one
        self.queued = False  # waiting for a TeX slot
        self.waiters = 0
        self.task = None


# Per (project, entry): the running job and at most one next job, which reads the newest sources when it starts.
compile_jobs: dict[tuple[str, str], list[CompileJob]] = {}


def forget_compile(entry, job):
    jobs = compile_jobs.get(entry, [])
    if job in jobs:
        jobs.remove(job)
        if not jobs:
            del compile_jobs[entry]


async def compile_project(user, project_id, form):
    snapshot = await asyncio.to_thread(current_compile_snapshot, user, project_id, form)
    key = preview_key(project_id, snapshot, await compiler_image_id())
    if key == form.preview_key and fresh_sync_map(key):
        return Response(status_code=204, headers={"Cache-Control": "private, no-store"})
    if response := retained_pdf_response(project_id, key):
        return response
    if failure := await asyncio.to_thread(cached_failure, key):
        raise HTTPException(422, failure)
    entry = project_id, form.entry
    jobs = compile_jobs.setdefault(entry, [])
    job = next((job for job in jobs if job.key in (key, None)), None)
    if job is None:
        job = CompileJob()
        job.key = None if jobs else key
        job.task = asyncio.create_task(compile_entry(job, jobs[-1].task if jobs else None, user, project_id, snapshot))
        job.task.add_done_callback(lambda _, job=job: forget_compile(entry, job))
        jobs.append(job)
    job.waiters += 1
    try:
        source, size, result_key = await asyncio.shield(job.task)
        return preview_pdf_response(source, size, result_key, project_id)
    finally:
        job.waiters -= 1
        if not job.waiters:
            if not job.task.done():
                forget_compile(entry, job)
                job.task.cancel()
            elif not job.task.cancelled() and job.task.exception() is None:
                os.unlink(job.task.result()[0])


async def compile_entry(job, previous, user, project_id, form):
    if previous:
        await asyncio.wait({previous})
        form = await asyncio.to_thread(current_compile_snapshot, user, project_id, form)
    image_id = await compiler_image_id()
    job.key = key = preview_key(project_id, form, image_id)
    if retained := retained_pdf(key):
        return link_pdf(retained[0]), retained[1], key
    if failure := await asyncio.to_thread(cached_failure, key):
        raise HTTPException(422, failure)
    job.queued = True
    async with slots:
        job.queued = False
        return await compile_snapshot(user, project_id, form, aux_cache_key(project_id, form.entry, image_id))


async def compile_snapshot(user, project_id, form, cache):
    pdf = None
    try:
        async with compiler_job() as job_dir:
            source_dir, output_dir = job_dir / "sources", job_dir / "output"
            stopped = Event()
            copying = asyncio.create_task(asyncio.to_thread(stage_sources, user, project_id, form, source_dir, stopped))
            try:
                form = await asyncio.shield(copying)
            except asyncio.CancelledError:
                stopped.set()
                await copying
                raise
            key = preview_key(project_id, form, await run_compiler(job_dir, form.entry, cache))
            pdf = compiled_response(output_dir, key, project_id)
        return *pdf, key
    except BaseException as error:
        if pdf:
            os.unlink(pdf[0])
        if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(507, "Not enough temporary storage to compile this project") from error
        raise


async def cancel_on_disconnect(request, job):
    while (await request.receive())["type"] != "http.disconnect":
        pass
    job.cancel()


async def locate_preview(user, project_id, form, direction, position):
    # Like Overleaf, positions come from the last compiled PDF even after later saves.
    snapshot = await asyncio.to_thread(current_compile_snapshot, user, project_id, form)
    mapping = sync_map(form.preview_key)
    async with slots, compiler_job() as job:
        try:
            if not fresh_sync_map(form.preview_key):
                raise FileNotFoundError
            (job / "sources" / "result.synctex.gz").hardlink_to(mapping)
        except FileNotFoundError as error:
            raise HTTPException(409, "Compile to update source and PDF positions") from error
        await broker_request("POST", "/sync", {"job_id": job.name, "direction": direction, **position})
        with open_compiler_file(job / "output" / "result.json") as response:
            matches = json.load(response)
            if direction == "edit":
                matches = [item for item in matches if item["path"] in snapshot.revisions and item["line"] > 0]
            return matches


@router.get("/{project_id}/compilation-logs/{key}")
def read_compilation_log(project_id: str, key: str, user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise HTTPException(404, "Compilation log not found")
    path = compilation_log_path(project_id, key)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise HTTPException(404, "Compilation log not found")
    return Response(data, media_type="text/plain", headers={"Cache-Control": "private, no-store"})


@router.post("/{project_id}/tools/synctex/pdf")
async def locate_pdf(project_id: str, form: SyncToPDF, user=Depends(get_verified_user)):
    if form.path not in form.revisions or not relative_path(form.path) or not form.path.lower().endswith(".tex"):
        raise HTTPException(422, "Choose a TeX source file")
    matches = await locate_preview(user, project_id, form, "view", {"path": form.path, "line": form.line})
    return {"position": next(iter(matches), None)}


@router.post("/{project_id}/tools/synctex/source")
async def locate_source(project_id: str, form: SyncToSource, user=Depends(get_verified_user)):
    matches = await locate_preview(user, project_id, form, "edit", {"page": form.page, "x": form.x, "y": form.y})
    return {"position": next((item for item in matches if item["path"] in form.revisions and item["line"] > 0), None)}


@router.post("/{project_id}/tools/preview")
async def read_project_preview(project_id: str, form: ToolInput, user=Depends(get_verified_user)):
    form = await asyncio.to_thread(current_compile_snapshot, user, project_id, form)
    key = preview_key(project_id, form, await compiler_image_id())
    return retained_pdf_response(project_id, key) or Response(status_code=204, headers={"Cache-Control": "private, no-store"})


@router.get("/{project_id}/tools/compile")
def read_compile_queue(project_id: str, entry: str = Query(default="main.tex", max_length=240), user=Depends(get_verified_user)):
    with get_db() as db:
        _project(db, str(user.id), project_id)
    return {"queued": any(job.queued for job in compile_jobs.get((project_id, entry), ()))}


@router.get("/{project_id}/tools/lint")
async def get_proofreading(project_id: str, path: str = Query(max_length=240), revision: int = Query(gt=0),
                           user=Depends(get_verified_user)):
    await asyncio.to_thread(lint_source, user, project_id, path, {path: revision})
    return {"items": (await proofreading_event(project_id, path, revision, str(user.id)))["items"]}


@router.get("/{project_id}/tools/dictionaries/{scope}")
def read_writing_dictionary(request: Request, project_id: str, scope: DictionaryScope, user=Depends(get_verified_user)):
    result, _, _ = dictionary_words(request, user, project_id, scope)
    return result


@router.post("/{project_id}/tools/dictionaries/{scope}")
@router.delete("/{project_id}/tools/dictionaries/{scope}")
async def update_writing_dictionary(request: Request, project_id: str, scope: DictionaryScope, form: DictionaryWord,
                                    user=Depends(get_verified_user)):
    word = form.word.strip()
    if not word or any(character.isspace() or not character.isprintable() for character in word):
        raise HTTPException(422, "Enter a single word")
    result, scope_id, changed = await run_in_threadpool(
        dictionary_words, request, user, project_id, scope, word=word, remove=request.method == "DELETE")
    if changed:
        await publish_dictionary_word(scope, scope_id, word)
    return result


@router.post("/{project_id}/tools/lint/dictionary")
async def add_proofreading_word(request: Request, project_id: str, form: ProofreadingSkip,
                                user=Depends(get_verified_user)):
    key = (project_id, form.path, form.revision)
    word = await run_in_threadpool(add_dictionary_word, request, user, project_id, form, writing_proofreading.read(*key))
    await publish_dictionary_word("project", project_id, word)
    return {"items": (await proofreading_event(*key, str(user.id)))["items"]}


@router.post("/{project_id}/tools/lint/skip")
async def skip_proofreading(project_id: str, form: ProofreadingSkip, user=Depends(get_verified_user)):
    path, revision = form.path, form.revision
    await asyncio.to_thread(lint_source, user, project_id, path, {path: revision}, require_edit=True)
    items = writing_proofreading.read(project_id, path, revision)
    if items is None:
        raise HTTPException(409, "Run proofreading for this revision")
    span = form.span.model_dump()
    remaining = [item for item in items if item["rule"] != form.rule or item["span"] != span]
    if len(remaining) != len(items):
        writing_proofreading.store(project_id, path, revision, remaining)
        await publish_proofreading(project_id, path, revision)
    return {"items": (await proofreading_event(project_id, path, revision, str(user.id)))["items"]}


async def _check_proofreading(user, project_id, form, key):
    try:
        async with proofreading_slots:
            _, content = await asyncio.to_thread(lint_source, user, project_id, form.entry, form.revisions,
                                                load=True, require_edit=True)
            result = await run_lint(content, form.entry)
        items = result.get("items")
        if not isinstance(items, list):
            raise HTTPException(502, "Proofreading service returned an invalid response")
        await asyncio.to_thread(lint_source, user, project_id, form.entry, form.revisions, require_edit=True)
        writing_proofreading.store(*key, items)
        await publish_proofreading(*key)
    finally:
        proofreading_jobs.pop(key)


async def _proofread(user, project_id, form):
    revision = await asyncio.to_thread(lint_source, user, project_id, form.entry, form.revisions, require_edit=True)
    key = (project_id, form.entry, revision)
    if writing_proofreading.read(*key) is None:
        job = proofreading_jobs.get(key)
        if job is None:
            proofreading_jobs[key] = job = asyncio.create_task(_check_proofreading(user, project_id, form, key))
            job.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
        await asyncio.shield(job)
        await asyncio.to_thread(lint_source, user, project_id, form.entry, form.revisions, require_edit=True)
    return {"items": (await proofreading_event(*key, str(user.id)))["items"]}


@router.post("/{project_id}/tools/{action}")
async def run_project_tool(project_id: str, action: Literal["compile", "lint"], form: ToolInput, request: Request,
                           user=Depends(get_verified_user)):
    if action == "compile":
        job = asyncio.create_task(compile_project(user, project_id, form))
        disconnect = asyncio.create_task(cancel_on_disconnect(request, job))
        try:
            return await job
        except asyncio.CancelledError:
            if disconnect.done() and not disconnect.cancelled():
                return Response(status_code=499)
            raise
        finally:
            disconnect.cancel()
    return await _proofread(user, project_id, form)


def writing_payer(db, user, project_id):
    from open_webui.routers.library_groups import _payer
    project = _project(db, str(user.id), project_id)
    if not _can_edit(db, project, str(user.id)):
        raise HTTPException(403, "You have read-only access to this project")
    if project.group_id and (group := db.get(Group, project.group_id)) and groups.library_enabled(group) and db.query(GroupMember.id).filter_by(
        group_id=project.group_id, user_id=str(user.id),
    ).first():
        return _payer(db, project.group_id, user)
    return user


def writing_models(request, user, payer):
    catalog = library_model_catalog(request, user)
    if payer.id == user.id:
        return catalog
    permitted = library_model_catalog(request, payer)
    return {key: model for key, model in catalog.items() if key in permitted}


def preferred_writing_model(request, user, catalog):
    from open_webui.routers.dsh_web import _initial_authorized_model_id, _resolve_authorized_model_id, _user_settings_dict

    preferences = (_user_settings_dict(user).get("ui") or {}).get("models")
    if isinstance(preferences, list):
        for candidate in preferences:
            if model_id := _resolve_authorized_model_id(catalog, str(candidate or "").strip()):
                return model_id
    return _initial_authorized_model_id(request, catalog) or None


def _writing_search(request, payer, job_id):
    """Professional search for the writing assistant, charged to the writing payer per answered query."""
    from open_webui.utils.professional_search import load_professional_search

    config = load_professional_search()
    if not config.enabled or not config.key.get_secret_value():
        return None

    async def search(query, index):
        from decimal import Decimal

        from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
        from open_webui.utils.credit.utils import ensure_sufficient_credit
        from open_webui.utils.professional_search import query_professional_search

        await asyncio.to_thread(ensure_sufficient_credit, str(payer.id), request=request)
        try:
            result = await query_professional_search(config, query)
        except (HTTPException, aiohttp.ClientError, TimeoutError):
            return {"error": "Search unavailable"}
        price = config.price if result["total"] else Decimal(0)
        if price:
            receipt = f"library-writing-search:{job_id}:{index}"
            usage = {"configured_tool_request_id": receipt, "configured_tool_billing_source": "configured_tool",
                     "wanglab_credit_model_id": "web_research", "wanglab_web_tool": {"tool": "web_research", "quantity": 1},
                     "total_cost": str(price), "total_price": str(price), "price_source": "configured_tool"}
            await asyncio.to_thread(Credits.add_credit_by_user_id_once, AddCreditForm(
                user_id=payer.id, amount=-price, idempotency_key=receipt, occurred_at=int(time.time()),
                detail=SetCreditFormDetail(api_path="/api/v1/library/tex/projects/suggest",
                    api_params={"model": {"id": "web_research", "name": "web_research"}},
                    usage=usage, desc="Professional search")))
        # Keep each result set small enough for the writing model's context.
        items, size = [], 0
        for item in result["items"]:
            size += len(json.dumps(item, ensure_ascii=False))
            if size > 16000:
                break
            items.append(item)
        return {"items": items}

    return search


@router.get("/{project_id}/writing-models")
def get_writing_models(project_id: str, request: Request, user=Depends(get_verified_user)):
    with get_db() as db:
        payer = writing_payer(db, user, project_id)
    catalog = writing_models(request, user, payer)
    from open_webui.utils.professional_search import load_professional_search
    search = load_professional_search()
    return {"preferred": preferred_writing_model(request, user, catalog),
            "search": search.enabled and bool(search.key.get_secret_value()), "items": [
        {"value": key, "label": model.get("name") or key, "levels": text_reasoning_levels(model, key),
         "default": writing_reasoning_effort(model, key, user)}
        for key, model in catalog.items()
    ]}


@router.post("/{project_id}/suggest")
async def suggest(project_id: str, form: SuggestInput, request: Request, user=Depends(get_verified_user)):
    def saved_selection():
        from open_webui.models.library_writing import WritingFile, writing_content
        from open_webui.routers.library_writing import SOURCE_EXTENSIONS
        with get_db() as db:
            payer = writing_payer(db, user, project_id)
            row = db.get(WritingFile, (project_id, form.entry))
            if not row or row.revision <= 0 or Path(form.entry).suffix.lower() not in SOURCE_EXTENSIONS:
                raise HTTPException(404, "Writing source not found")
            if row.revision != form.revisions.get(form.entry):
                raise HTTPException(409, "The source changed. Select the text again.")
            return writing_content(db, row.blob_hash), payer

    text, payer = await asyncio.to_thread(saved_selection)
    catalog = await asyncio.to_thread(writing_models, request, user, payer)
    model_id = form.model if form.model is not None else preferred_writing_model(request, user, catalog)
    if model_id not in catalog:
        raise HTTPException(403, "Model unavailable")
    model = catalog[model_id]
    effort = form.reasoning_effort if form.reasoning_effort is not None else writing_reasoning_effort(model, model_id, user)
    if effort is not None and effort not in text_reasoning_levels(model, model_id):
        raise HTTPException(422, "Unsupported reasoning effort for this model")
    if form.end < form.start or form.end > len(text):
        raise HTTPException(422, "The document changed. Start the task again.")
    context = {"file": form.entry, "instruction": form.instruction, "before": text[max(0, form.start - 2500):form.start],
               "selection": text[form.start:form.end], "after": text[form.end:form.end + 1500]}
    if form.previous_question and form.previous_answer:
        context["previous_exchange"] = {"question": form.previous_question, "answer": form.previous_answer}
    from open_webui.utils.context_limits import get_context_limits
    from open_webui.utils.library.model_gateway import estimate_tokens
    prompt = json.dumps(context, ensure_ascii=False)
    max_context, _ = get_context_limits(model_id, (model.get("info") or {}).get("meta"))
    if estimate_tokens(prompt) + 4096 > max_context:
        raise HTTPException(422, "Choose a shorter passage for this model")
    job_id = str(uuid.uuid4())
    complete = openwebui_complete(request, payer, job_id=job_id, purpose="tex", reasoning_effort=effort)
    large_edit = form.end - form.start > 8000
    from open_webui.utils.library.writing_prompt import WRITING_SEARCH_LIMIT, build_writing_prompt
    search = _writing_search(request, payer, job_id) if form.search else None
    from open_webui.utils.library.model_gateway import OutputTruncated
    searches = []
    while True:
        searching = search is not None and len(searches) < WRITING_SEARCH_LIMIT
        system = build_writing_prompt(form.intent, large_edit, search=searching)
        try:
            response = json_response((await complete(model_id, system, prompt))["text"])
        except OutputTruncated as error:
            raise HTTPException(422, "Choose a shorter passage for this model") from error
        except ValueError as error:
            raise HTTPException(502, "Invalid writing suggestion") from error
        query = response.get("search")
        if not searching or set(response) != {"search"} or not isinstance(query, str) or not query.strip():
            break
        query = query.strip()[:500]
        context.setdefault("search_results", []).append({"query": query, **await search(query, len(searches))})
        searches.append(query)
        prompt = json.dumps(context, ensure_ascii=False)
        if estimate_tokens(prompt) + 4096 > max_context:
            raise HTTPException(422, "Choose a shorter passage for this model")
    if form.intent == "ask":
        if not isinstance(response.get("answer"), str) or not response["answer"].strip():
            raise HTTPException(502, "Invalid writing suggestion")
        return {"answer": response["answer"], **({"searches": searches} if searches else {})}
    if large_edit:
        source = context["selection"]
        edits = response.get("edits")
        if not isinstance(edits, list):
            raise HTTPException(502, "Invalid writing suggestion")
        parts, offset = [], 0
        for edit in edits:
            if not isinstance(edit, dict) or not isinstance(edit.get("find"), str) or not isinstance(edit.get("replace"), str):
                raise HTTPException(502, "Invalid writing suggestion")
            original = edit["find"]
            start = source.find(original, offset)
            if not original or start < 0 or source.count(original) != 1:
                raise HTTPException(422, "The suggested edit could not be matched to the source. Select a shorter passage.")
            parts.extend((source[offset:start], edit["replace"]))
            offset = start + len(original)
        replacement = "".join(parts) + source[offset:]
    else:
        replacement = response.get("replacement")
    if not isinstance(replacement, str):
        raise HTTPException(502, "Invalid writing suggestion")
    result = {"replacement": replacement, **({"searches": searches} if searches else {})}
    if form.include_diff:
        result["diff"] = list(difflib.unified_diff(context["selection"].splitlines(), replacement.splitlines(),
                                                  form.entry, form.entry, n=2, lineterm=""))[2:]
    return result


class ConversationCreate(BaseModel):
    model_id: str | None = Field(None, max_length=300)


@router.post("/{project_id}/conversation")
def writing_conversation(request: Request, project_id: str, form: ConversationCreate, user=Depends(get_verified_user)):
    """The project's writing conversation, opened like a paper's conversation."""
    from open_webui.models.agents import AgentRun, AgentSession
    from open_webui.models.chats import Chat
    from open_webui.models.users import Users
    from open_webui.routers.dsh_web import _authorized_model_catalog, _initial_authorized_model_id, _is_dsh_draft_id
    from open_webui.utils.library import workspace
    from open_webui.utils.library.writing_tools import linked_writing_chat

    authorized = _authorized_model_catalog(request, user, include_images=False)
    if form.model_id and form.model_id not in authorized:
        raise HTTPException(404, "Conversation model not found")
    with get_db() as db:
        _project(db, str(user.id), project_id)
        linked_id = linked_writing_chat(db, str(user.id), project_id)
        linked = db.query(Chat.id, Chat.folder_id).filter_by(id=linked_id, user_id=str(user.id)).first() if linked_id else None
        # Like a paper conversation: a saved chat counts once the runtime admitted it; a draft until first send.
        if _is_dsh_draft_id(linked_id) or linked and db.query(AgentRun.id).filter_by(
                user_id=str(user.id), chat_id=linked_id).first():
            session_model = db.query(AgentSession.model_id).filter_by(user_id=str(user.id), chat_id=linked_id).scalar()
            model_id = (_initial_authorized_model_id(request, authorized, session_model or "")
                        or _initial_authorized_model_id(request, authorized, form.model_id or ""))
            return {"chat_id": linked_id, "model_id": model_id or None,
                    "folder_id": linked.folder_id if linked else workspace.library_folder_id(str(user.id))}
        model_id = (_initial_authorized_model_id(request, authorized, form.model_id or "")
                    or (_initial_authorized_model_id(request, authorized) if not form.model_id else ""))
        if not model_id:
            raise HTTPException(409, "No conversation model is available")
        folder_id = workspace.ensure_library_folder(db, str(user.id)).id
        db.commit()
    # A concurrent first open may have linked its conversation first; both callers then open that one.
    chat_id = Users.set_wangh_writing_chat_by_id(str(user.id), project_id, f"draft-{uuid.uuid4().hex}", linked_id)
    return {"chat_id": chat_id, "model_id": model_id, "folder_id": folder_id}
