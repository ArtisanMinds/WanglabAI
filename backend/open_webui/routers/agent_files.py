import asyncio
import hashlib
import json
import logging
import mimetypes
import uuid
import time
import httpx
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, status
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile
from sqlalchemy import and_, cast, func, literal, String, or_
from open_webui.internal.db import get_db
from open_webui.models.agents import AgentSession
from open_webui.models.chats import Chat, ChatFile
from open_webui.models.files import File as FileRecord, FileMeta
from open_webui.models.folders import Folders, folder_workspace_bindings
from open_webui.models.library_writing import personal_quota, personal_writing_bytes
from open_webui.models.projects import ProjectModel, ProjectsTable
from open_webui.models.storage import StorageLedger, StorageLedgerTable, StorageObject, storage_object_id
from open_webui.storage.provider import Storage, LocalStorageProvider
from open_webui.routers.terminals import proxy_terminal
from open_webui.env import DATA_DIR
from open_webui.utils.upload_limits import MAX_WORKSPACE_UPLOAD_BYTES, bounded_upload_request, validate_upload_headers
from open_webui.utils.auth import get_verified_user
from open_webui.utils.agent_terminal import get_agent_terminal_connection, mint_executor_route_token
from open_webui.utils.agent_workspace import (
    AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY,
    AGENT_WORKSPACE_ROOT,
    AGENT_WORKSPACE_PROJECTS_DIRECTORY,
    AGENT_CONVERSATION_WORKSPACE_DIRECTORY,
    general_workspace_path,
    conversation_execution_root,
    conversation_history_roots,
    conversation_private_workspace_root,
    conversation_workspace_path,
    normalize_workspace_root,
    project_workspace_path,
    workspace_key,
    workspace_move_entries,
)

router = APIRouter()
log = logging.getLogger(__name__)

DEFAULT_UPLOAD_DIRECTORY = AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY
Projects = ProjectsTable()
_workspace_roots_ready: set[tuple[str, str]] = set()
PRIVATE_WORKSPACE_DIRECTORIES = frozenset({".wangh", ".wangh-runtime", ".wangh-trash", ".dsh", ".cache", ".composer", "__pycache__"})
MAX_WORKSPACE_EDIT_BYTES = 50 * 1024 * 1024  # Same limit as native workspace previews.
MAX_WORKSPACE_ARCHIVE_ENTRIES = 50000
WORKSPACE_ARCHIVE_CHUNK_BYTES = 1024 * 1024
WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE = 256 * 1024 * 1024


def _agent_terminal_id(request: Request, user) -> str:
    return str(get_agent_terminal_connection(request, user)["id"])


def _relative_path(value: str, *, allow_root: bool = False) -> str:
    if allow_root and value == ".":
        return "."
    if not value or "\x00" in value or "\\" in value:
        raise HTTPException(status_code=400, detail="Invalid workspace path")
    path = PurePosixPath(value)
    parts = value.split("/")
    if path.is_absolute() or any(part in {"", ".", ".."} for part in parts):
        raise HTTPException(status_code=400, detail="Invalid workspace path")
    return str(path)


def _normalize_project_id(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    try:
        project_id = int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    if project_id <= 0:
        raise HTTPException(status_code=400, detail="Invalid WanglabAI project")
    return project_id


@dataclass(frozen=True)
class WorkspaceScope:
    user_id: str
    project_id: int | None
    project: ProjectModel | None
    root: str
    folder_id: str | None = None
    # Roots this conversation ran in before; readable only for history links.
    history_roots: tuple[str, ...] = ()
    # ``(from, to, root)`` records of files moved out of member chat dirs.
    moves: tuple[tuple[str, str, str], ...] = ()

    @property
    def metered(self) -> bool:
        return any(PurePosixPath(self.root).is_relative_to(f"{AGENT_WORKSPACE_ROOT}/{name}")
                   for name in (".projects", ".folders"))

    @property
    def storage_id(self) -> str:
        base = workspace_key(self.user_id)
        return base if self.project_id is None else f"{base}:project:{self.project_id}"

    def terminal_path(self, path: str) -> str:
        return self.root if path == "." else f"{self.root}/{path}"

    def ledger_path(self, path: str) -> str:
        """Keep project audit paths relative to the project, including subfolders."""
        if self.project_id is None:
            return path
        return PurePosixPath(self.terminal_path(path)).relative_to(
            project_workspace_path(self.project_id)
        ).as_posix()

    def relative_path(self, value: object) -> str:
        path = str(value or "")
        if path == self.root:
            return "."
        prefix = f"{self.root}/"
        if path.startswith(prefix):
            return _relative_path(path[len(prefix) :], allow_root=True)
        raise HTTPException(
            status_code=502, detail="Invalid Wanglab Harness workspace response"
        )


class TemporaryWorkspaceArchiveResponse(FileResponse):
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                os.unlink(self.path)
            except FileNotFoundError:
                pass


def _folder_workspace_scope(user, folder_id: str) -> WorkspaceScope:
    user_id = str(user.id)
    folders = Folders.get_folders_by_user_id(user_id) or []
    bindings = folder_workspace_bindings(folders)
    binding = bindings.get(folder_id)
    if binding is None:
        raise HTTPException(status_code=404, detail="Workspace folder not found")
    project = None
    if binding.project_id is not None:
        project = Projects.get_project_by_id(binding.project_id, user_id)
        if project is None:
            raise HTTPException(status_code=404, detail="WanglabAI project not found")
    # Project only the move records, never Chat.chat / native history / full
    # context state. Membership is read again for every file request.
    with get_db() as db:
        rows = db.query(
            AgentSession.context_state["workspace_moves"].label("workspace_moves"),
        ).join(
            Chat, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id),
        ).filter(Chat.user_id == user_id, Chat.folder_id == folder_id).order_by(Chat.id).all()
    # Links in a member's history may name files that moved into this root.
    moves = tuple(dict.fromkeys(entry for row in rows for entry in workspace_move_entries(row.workspace_moves)))
    return WorkspaceScope(user_id, binding.project_id, project, binding.root, folder_id, moves=moves)


def _session_location_columns():
    state = AgentSession.context_state
    return (
        state["workspace_root"].as_string().label("workspace_root"),
        state["workspace_private_root"].as_string().label("workspace_private_root"),
        state["workspace_folder_id"].as_string().label("workspace_folder_id"),
        state["workspace_folder_selected"].as_boolean().label("workspace_folder_selected"),
        state["workspace_roots"].label("workspace_roots"),
        state["workspace_moves"].label("workspace_moves"),
    )


def _location_state(row) -> dict:
    return {key: getattr(row, key) for key in (
        "workspace_root", "workspace_private_root", "workspace_folder_id",
        "workspace_folder_selected", "workspace_roots", "workspace_moves",
    ) if getattr(row, key, None) is not None}


def folder_conversation_private_roots(user_id: str, folder_id: str) -> dict[str, str]:
    """Map each chat in a folder to its own private directory (legacy trash only)."""
    with get_db() as db:
        rows = db.query(Chat.id, *_session_location_columns()).outerjoin(
            AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id),
        ).filter(Chat.user_id == user_id, Chat.folder_id == folder_id).all()
    roots = {}
    for row in rows:
        try:
            roots[row.id] = conversation_private_workspace_root(user_id, row.id, _location_state(row))
        except ValueError:
            continue
    return roots


def shared_folder_workspace_scope(user, chat_id: str, *, draft_folder_id: str | None = None) -> WorkspaceScope | None:
    """Refresh only current owner/folder membership for a retained native surface."""
    user_id = str(user.id)
    with get_db() as db:
        row = db.query(Chat.folder_id, *_session_location_columns()).outerjoin(
            AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id),
        ).filter(Chat.id == chat_id, Chat.user_id == user_id).first()
    folder_id = row.folder_id if row is not None else draft_folder_id
    if folder_id is None:
        return None
    scope = _folder_workspace_scope(user, folder_id)
    if row is None:
        return scope
    state = _location_state(row)
    own_moves = workspace_move_entries(state)
    return replace(scope,
        history_roots=conversation_history_roots(state, exclude=(scope.root,)),
        moves=tuple(dict.fromkeys((*own_moves, *scope.moves))))


async def validate_executor_workspace_root(
    request: Request, user, root: str, *, terminal_context_id: str = "default",
) -> None:
    """Verify a server-selected root with the existing executor resolver/stat."""
    from types import SimpleNamespace
    from open_webui.routers.dsh_web import _resolve_workspace_directory

    expected = conversation_workspace_path(None, str(user.id), workspace_root=root)
    # The validation capability is read within this account's private executor.
    # It never borrows a browser session/cwd, changes history, or writes files.
    context = SimpleNamespace(
        chat_id="workspace-root-validation", harness_session_id="workspace-root-validation",
        terminal_context_id=terminal_context_id, workspace_root=AGENT_WORKSPACE_ROOT,
    )
    resolved = await _resolve_workspace_directory(request, user, context, expected)
    if resolved != expected:
        raise HTTPException(status_code=403, detail="Workspace root must not be a symlink")


def _workspace_scope(
    user, project_id: object, project=None, *,
    chat_id: str | None = None, folder_id: str | None = None,
) -> WorkspaceScope:
    project_id = _normalize_project_id(project_id)
    user_id = str(user.id)
    if sum(value is not None for value in (project_id, chat_id, folder_id)) > 1:
        raise HTTPException(status_code=400, detail="Choose one workspace or conversation")
    if folder_id is not None:
        return _folder_workspace_scope(user, folder_id)
    if chat_id is not None:
        with get_db() as db:
            row = (
                db.query(Chat.id, Chat.folder_id, Chat.project_id,
                         AgentSession.context_state["workspace_root"].as_string().label("workspace_root"),
                         AgentSession.context_state["workspace_private_root"].as_string().label("workspace_private_root"),
                         AgentSession.context_state["workspace_folder_id"].as_string().label("workspace_folder_id"),
                         AgentSession.context_state["workspace_folder_selected"].as_boolean().label("workspace_folder_selected"))
                .outerjoin(AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id))
                .filter(Chat.id == chat_id, Chat.user_id == user_id)
                .first()
            )
        if row is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if row.folder_id is not None:
            return _folder_workspace_scope(user, row.folder_id)
        left_folder = row.workspace_folder_selected is True and not row.workspace_folder_id
        if row.project_id is not None and not left_folder:
            return _workspace_scope(user, row.project_id)
        # Show the directory this chat runs in, not a folder or project it has
        # left; the executor uses the same root for a chat outside any folder.
        root = conversation_execution_root(None, user_id, chat_id, {
            "workspace_root": row.workspace_root,
            "workspace_private_root": row.workspace_private_root,
            "workspace_folder_id": row.workspace_folder_id,
            "workspace_folder_selected": row.workspace_folder_selected is True,
        })
        return WorkspaceScope(user_id, None, None, root)
    if project_id is not None and project is None:
        project = Projects.get_project_by_id(project_id, user_id)
        if project is None:
            raise HTTPException(status_code=404, detail="WanglabAI project not found")
    root = (
        project_workspace_path(project_id)
        if project_id is not None
        else general_workspace_path(user_id)
    )
    return WorkspaceScope(user_id, project_id, project, root)


def _request_with(
    request: Request | WebSocket,
    *,
    method: str | None = None,
    query: dict[str, object] | None = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Request:
    scope = dict(request.scope)
    if scope["type"] == "websocket":
        # Workspace watchers also schedule file operations.  Derive an HTTP
        # request without consuming their WebSocket receive channel.
        scope["type"] = "http"
        scope["method"] = "GET"
        scope["scheme"] = {"ws": "http", "wss": "https"}.get(
            scope.get("scheme"), scope.get("scheme", "http")
        )
        scope.pop("subprotocols", None)
        if body is None:
            body = b""
    if method is not None:
        scope["method"] = method.upper()
    scope["query_string"] = urlencode(
        {key: value for key, value in (query or {}).items() if value is not None}
    ).encode("utf-8")

    # A method override to GET/HEAD creates a new internal request.  Reusing
    # the caller's receive channel in that case can deadlock after middleware
    # has already consumed a POST body (for example, warmup called with `{}`).
    # Multipart uploads do not override the method and still stream through
    # the original channel.
    if body is None and method is not None and method.upper() in {"GET", "HEAD"}:
        body = b""

    if headers:
        replacements = {key.lower().encode("latin-1") for key in headers}
        scope["headers"] = [
            (key, value)
            for key, value in scope.get("headers", [])
            if key.lower() not in replacements
        ] + [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in headers.items()
        ]

    if body is None:
        return Request(scope, receive=request.receive)

    headers = [
        (key, value)
        for key, value in scope.get("headers", [])
        if key.lower() not in {b"content-length", b"content-type"}
    ]
    if body:
        headers.extend(
            [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ]
        )
    scope["headers"] = headers
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive=receive)


async def _json_body(request: Request) -> dict:
    try:
        payload = await request.json()
    except (TypeError, ValueError):
        payload = None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")
    return payload


async def _proxy(request: Request, user, terminal_path: str):
    return await proxy_terminal(
        _agent_terminal_id(request, user),
        terminal_path,
        request,
        user,
    )


async def _response_body(response: Response, *, max_bytes: int | None = None) -> bytes:
    try:
        body = getattr(response, "body", None)
        if body is not None:
            if max_bytes is not None and len(body) > max_bytes:
                raise HTTPException(status_code=413, detail="Workspace file is too large to edit")
            return bytes(body)

        chunks = []
        size = 0
        async for chunk in response.body_iterator:
            chunk = chunk.encode("utf-8") if isinstance(chunk, str) else chunk
            size += len(chunk)
            if max_bytes is not None and size > max_bytes:
                raise HTTPException(status_code=413, detail="Workspace file is too large to edit")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        background = getattr(response, "background", None)
        if background is not None:
            response.background = None
            await background()


async def _proxy_json(request: Request, user, terminal_path: str) -> tuple[dict, int]:
    response = await _proxy(request, user, terminal_path)
    body = await _response_body(response)
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        payload = None

    if response.status_code >= 400:
        # Forward the service's own short message; a proxy page or traceback
        # (non-JSON body) is logged, never shown to the user.
        detail = payload.get("detail") or payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(detail, str):
            log.warning("Workspace service returned HTTP %s: %.500r", response.status_code, body)
            detail = "Workspace request failed"
        raise HTTPException(status_code=response.status_code, detail=detail)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="Invalid Wanglab Harness response")
    return payload, response.status_code


def _validate_workspace_text(content: bytes) -> None:
    try:
        content.decode("utf-8")
        if b"\x00" in content:
            raise ValueError()
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=415, detail="Workspace file is not UTF-8 text")


def _workspace_text_bytes(content: str) -> bytes:
    try:
        encoded = content.encode("utf-8")
    except UnicodeEncodeError:
        raise HTTPException(status_code=400, detail="Workspace file content must be UTF-8 text")
    _validate_workspace_text(encoded)
    return encoded


def _entry(directory: str, item: dict) -> dict:
    name = str(item.get("name") or "")
    path = name if directory == "." else f"{directory}/{name}"
    entry_type = "directory" if item.get("type") == "directory" else "workspace_file"
    return {
        "type": entry_type,
        "path": path,
        "name": name,
        "size": None if entry_type == "directory" else int(item.get("size") or 0),
        "content_type": (
            None if entry_type == "directory" else mimetypes.guess_type(name)[0]
        ),
        "status": "ready",
        "modified": item.get("modified"),
    }


async def _ensure_workspace_root(
    request: Request,
    user,
    scope: WorkspaceScope,
    *,
    session_id: str | None = None,
) -> None:
    cache_key = (scope.user_id, scope.root)
    if cache_key in _workspace_roots_ready:
        return
    create = _request_with(
        request,
        method="POST",
        body=json.dumps({"path": scope.root}).encode("utf-8"),
        headers={"X-Session-Id": session_id} if session_id else None,
    )
    await _proxy_json(create, user, "files/mkdir")
    _workspace_roots_ready.add(cache_key)


async def ensure_shared_folder_workspace(request: Request, user, scope: WorkspaceScope) -> dict:
    """Ensure the shared root exists without moving conversation-owned files."""
    if str(user.id) != scope.user_id or scope.folder_id is None:
        raise HTTPException(status_code=403, detail="Shared workspace ownership is required")
    await _ensure_workspace_root(request, user, scope)
    return {"root": scope.root, "supported": True, "imports": []}


async def resolve_imported_workspace_path(request: Request, user, scope: WorkspaceScope, path: str) -> str:
    """Resolve retained historical addresses without mutating either root."""
    if path == scope.root or path.startswith(f"{scope.root}/"):
        return path
    if not any(path == root or path.startswith(f"{root}/") for root in scope.history_roots):
        return path
    proxied = _request_with(request, method="GET", query={"root": scope.root, "path": path})
    try:
        value, _ = await _proxy_json(proxied, user, "files/import/resolve")
    except HTTPException as error:
        if error.status_code in {404, 405}:
            return path
        raise
    candidate = value.get("path")
    if candidate == path:
        return path
    if not isinstance(candidate, str) or not candidate.startswith(f"{scope.root}/") and candidate != scope.root:
        raise HTTPException(502, "Invalid workspace import address")
    scope.relative_path(candidate)
    return candidate


async def _list(request: Request, user, directory: str, scope: WorkspaceScope) -> dict:
    proxied = _request_with(
        request,
        method="GET",
        query={"directory": scope.terminal_path(directory)},
    )
    try:
        payload, _ = await _proxy_json(proxied, user, "files/list")
    except HTTPException as error:
        if error.status_code == 404 and directory == ".":
            return {"path": directory, "entries": []}
        raise
    return _directory_listing(directory, payload)


def _directory_listing(directory: str, payload: dict) -> dict:
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise HTTPException(
            status_code=502, detail="Invalid Wanglab Harness directory response"
        )
    projected = [
        _entry(directory, item)
        for item in entries
        if isinstance(item, dict) and item.get("name") not in PRIVATE_WORKSPACE_DIRECTORIES
    ]
    return {"path": directory, "entries": projected}


async def _list_many(request: Request, user, directories: list[tuple[WorkspaceScope, str]]) -> dict[str, dict]:
    """Batch user-owned directories using the same executor file reader."""
    listings = {}
    for start in range(0, len(directories), 256):
        batch = directories[start:start + 256]
        paths = [scope.terminal_path(directory) for scope, directory in batch]
        proxied = _request_with(request, method="POST", body=json.dumps({"directories": paths}).encode("utf-8"))
        try:
            payload, _ = await _proxy_json(proxied, user, "files/list/batch")
        except HTTPException as error:
            if error.status_code not in {404, 405}:
                raise
            # Executors remain alive across a WebUI update. Older instances use
            # the same reader until their normal lifecycle replaces them.
            limit = asyncio.Semaphore(8)

            async def read(scope, directory):
                async with limit:
                    return scope.terminal_path(directory), await _list(request, user, directory, scope)

            listings.update(await asyncio.gather(*(read(scope, directory) for scope, directory in directories[start:])))
            return listings
        values = payload.get("directories")
        if not isinstance(values, dict) or any(not isinstance(values.get(path), dict) for path in paths):
            raise HTTPException(status_code=502, detail="Invalid Wanglab Harness directory response")
        listings.update((scope.terminal_path(directory), _directory_listing(directory, values[scope.terminal_path(directory)]))
                        for scope, directory in batch)
    return listings


async def list_workspace_directory(
    request: Request, user, path: str, scope: WorkspaceScope, *, include_storage: bool = False,
) -> dict:
    """List one directory of the scope's physical root."""
    requests = [
        _list(request, user, path, scope),
        asyncio.to_thread(_stored_file_sources, scope.user_id, scope.root),
    ]
    if include_storage:
        requests.append(_listing_storage(_storage(request, user, scope, directory=path)))
    listing, stored_sources, *storage_results = await asyncio.gather(*requests)
    entries = []
    for item in listing["entries"]:
        entry = {**item, "absolute_path": scope.terminal_path(item["path"])}
        if item["path"] in stored_sources:
            source = stored_sources[item["path"]]
            if source["id"] is not None:
                entry["source_file_id"] = source["id"]
            if source["created_at"] is not None:
                entry["uploaded_at"] = source["created_at"]
                entry["created"] = source["created_at"]
        entries.append(entry)
    projected = {"path": path, "entries": entries}
    if include_storage:
        storage = storage_results[0]
        if storage is not None:
            for entry in entries:
                if entry["type"] == "directory":
                    entry["size"] = storage.get("directories", {}).get(entry["name"])
        projected["storage"] = storage
    return projected


async def _listing_storage(operation):
    """Optional display statistics must not hide an otherwise readable directory."""
    try:
        return await operation
    except HTTPException as error:
        if error.status_code < 500:
            raise
        log.warning("Workspace display statistics unavailable: HTTP %s", error.status_code)
        return None


def _mutable_workspace_path(scope: WorkspaceScope, path: str) -> tuple[WorkspaceScope, str]:
    if path == ".":
        raise HTTPException(status_code=400, detail="The workspace root cannot be renamed or deleted")
    return scope, path


def _workspace_upload_namespace(root: str) -> str:
    return "workspace-uploads:" + hashlib.sha256(root.encode()).hexdigest()


def _record_workspace_upload(scope: WorkspaceScope, path: str, size: int, uploaded_at: int) -> None:
    """Retain direct uploads in the existing object table without charging bytes twice."""
    namespace = _workspace_upload_namespace(scope.root)
    with get_db() as db:
        db.merge(StorageObject(
            id=storage_object_id(scope.user_id, namespace, path), user_id=scope.user_id,
            workspace_id=namespace, path=path, object_type="file", folder_id=scope.folder_id,
            logical_size_bytes=size, physical_size_bytes=size, counted_size_bytes=0,
            is_counted=False, status="ready", revision=0, quota_scope="user",
            metadata_json={"source": "web.upload", "uploaded_at": uploaded_at},
            created_at=uploaded_at * 1000, updated_at=uploaded_at * 1000,
            deleted_at=None, purged_at=None,
        ))
        db.commit()


def _workspace_upload_lifecycle(scope: WorkspaceScope, operation: str, **kwargs) -> None:
    # Reuse the same rename/trash/restore/purge implementation as counted objects.
    with get_db() as db:
        getattr(StorageLedgerTable(), operation)(user_id=scope.user_id,
            workspace_id=_workspace_upload_namespace(scope.root), db=db, **kwargs)


def _stored_file_sources(user_id: str, root: str) -> dict[str, dict]:
    from open_webui.utils.dsh_file_attachments import committed_attachment_path

    target_key = f"workspace:{root}"
    with get_db() as db:
        originals = db.query(FileRecord.id, FileRecord.meta, FileRecord.created_at,
            literal(None).label("upload_path")).filter(
            FileRecord.user_id == user_id,
            or_(FileRecord.meta["library"]["root"].as_string() == root,
                FileRecord.meta["workspace"]["root"].as_string() == root,
                FileRecord.meta["data"]["destinations"][target_key]["path"].as_string().isnot(None)),
        )
        uploads = db.query(literal(None), StorageObject.metadata_json, StorageObject.created_at,
            StorageObject.path).filter(
            StorageObject.user_id == user_id,
            StorageObject.workspace_id == _workspace_upload_namespace(root),
            StorageObject.is_counted.is_(False), StorageObject.status == "ready",
        )
        rows = originals.union_all(uploads).order_by(FileRecord.created_at.desc(), FileRecord.id.desc()).all()
    sources = {}
    for row in rows:
        if row.upload_path is not None:
            continue
        metadata = row.meta or {}
        paths = [location["path"] for key in ("workspace", "library")
                 if (location := metadata.get(key)) and location.get("root") == root and location.get("path")]
        destination = (metadata.get("data") or {}).get("destinations", {}).get(target_key)
        absolute = committed_attachment_path(target_key, destination)
        if absolute is not None and PurePosixPath(absolute).is_relative_to(root):
            paths.append(str(PurePosixPath(absolute).relative_to(root)))
        for path in paths:
            sources.setdefault(path, {"id": row.id, "created_at": row.created_at})
    for upload in rows:
        if upload.upload_path is None:
            continue
        uploaded_at = (upload.meta or {}).get("uploaded_at")
        if isinstance(uploaded_at, int) and not isinstance(uploaded_at, bool) and uploaded_at >= 0:
            sources.setdefault(upload.upload_path, {"id": None, "created_at": uploaded_at})
    return sources


def _personal_file_sources(user_id: str, *, include_cache: bool = False) -> tuple[list[dict], dict[str, str | None]]:
    roots = {general_workspace_path(user_id): None}
    with get_db() as db:
        files = db.query(
            FileRecord.id, FileRecord.filename, FileRecord.meta,
            FileRecord.created_at, FileRecord.updated_at, FileRecord.path,
            (func.length(FileRecord.data["content"].as_string()) > 0).label("text_available"),
        ).filter(FileRecord.user_id == user_id).all()
        sessions = (
            db.query(Chat.id, Chat.project_id, AgentSession.context_state)
            .outerjoin(AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id))
            .filter(Chat.user_id == user_id, Chat.folder_id.is_(None))
            .all()
        )
    entries = []
    for file in files:
        cached = bool(((file.meta or {}).get("data") or {}).get("wangh_draft_attachment"))
        if cached and not include_cache:
            continue
        metadata = FileMeta.model_validate(file.meta or {})
        local = isinstance(Storage, LocalStorageProvider)
        local_size = Storage.get_file_size(file.path) if local else None
        entries.append({
            "file_id": file.id, "path": file.id, "name": file.filename,
            "type": "file", "size": local_size if local_size is not None else metadata.size or 0,
            "content_type": metadata.content_type,
            "created": file.created_at,
            "modified": file.updated_at,
            "stored_size": (local_size or 0) if local else metadata.size or 0,
            "content_available": local_size is not None if local else None,
            "text_available": bool(file.text_available),
            "cached": cached,
            "organized": bool((file.meta or {}).get("library")),
            "_library_location": (file.meta or {}).get("library"),
            "_workspace_paths": [
                str(PurePosixPath(item["root"], item["path"]))
                for item in [(file.meta or {}).get("workspace") or {}]
                if item.get("root") and item.get("path")
            ],
        })
    for session in sessions:
        state = session.context_state if isinstance(session.context_state, dict) else {}
        if session.project_id is not None and not (
            state.get("workspace_folder_selected") is True and not state.get("workspace_folder_id")
        ):
            continue  # Still runs in its project's workspace.
        root = conversation_execution_root(None, user_id, session.id, session.context_state)
        if PurePosixPath(root).is_relative_to(f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}"):
            roots[root] = session.id
    return entries, roots


def _file_availability(entries: list[dict]) -> dict:
    saved = [entry for entry in entries if not entry.get("cached")]
    cached = [entry for entry in entries if entry.get("cached")]
    missing = [entry for entry in saved if entry.get("content_available") is False]
    return {
        "record_count": len(saved),
        "available_count": sum(entry.get("content_available") is True for entry in saved),
        "cached_count": len(cached),
        "cached_bytes": sum(entry.get("stored_size") or 0 for entry in cached),
        "text_only_count": sum(bool(entry.get("text_available")) for entry in missing),
        "missing_count": len(missing),
        "missing_bytes": sum(entry.get("size") or 0 for entry in missing),
        "stored_bytes": sum(entry.get("stored_size") or 0 for entry in entries),
    }


def _overview_sources(user_id: str) -> tuple[list[dict], list[str], dict]:
    files, personal = _personal_file_sources(user_id, include_cache=True)
    folders = Folders.get_folders_by_user_id(user_id) or []
    bindings = folder_workspace_bindings(folders)
    workspaces = [
        {"key": f"folder:{folder.id}", "name": folder.name, "root": bindings[folder.id].root}
        for folder in folders if folder.id in bindings
    ]
    roots = {item["root"] for item in workspaces}
    for project in Projects.get_projects_by_user_id(user_id, include_archived=False):
        root = project_workspace_path(project.id)
        if root not in roots:
            workspaces.append({"key": f"project:{project.id}", "name": project.name, "root": root})
    return workspaces, list(personal), _file_availability(files)


def workspace_writing_bytes(user_id: str) -> int:
    with get_db() as db:
        return personal_writing_bytes(db, user_id)


async def workspace_storage_batch(request: Request, user, roots: list[str], *, service_auth=False) -> dict:
    if service_auth:
        connection = get_agent_terminal_connection(request, user)
        if str(connection.get("auth_type") or "bearer").strip().lower() != "bearer":
            raise HTTPException(503, "Wanglab Harness workspace is unavailable")
    proxied = _request_with(request, method="POST", body=json.dumps({"roots": roots}).encode())
    physical, _ = await _proxy_json(proxied, user, "workspace/storage/batch")
    return physical


async def read_workspace_storage(request: Request, user, roots: list[str]) -> tuple[dict, dict, int]:
    physical, writing_bytes = await asyncio.gather(
        workspace_storage_batch(request, user, roots),
        asyncio.to_thread(workspace_writing_bytes, str(user.id)),
    )
    return physical, personal_quota(physical, writing_bytes), writing_bytes


@router.get("/overview")
async def workspace_overview(request: Request, user=Depends(get_verified_user)):
    user_id = str(user.id)
    (workspaces, personal, native), present = await asyncio.gather(
        asyncio.to_thread(_overview_sources, user_id),
        _existing_chat_roots(request, user),
    )
    general = general_workspace_path(user_id)
    personal = [root for root in personal if root == general or root in present]
    roots = list(dict.fromkeys([*personal, *(item["root"] for item in workspaces)]))
    physical, quota, _ = await read_workspace_storage(request, user, roots)
    scopes = physical.pop("scopes")
    root_set = set(personal)
    personal_roots = [root for root in personal if not any(str(parent) in root_set for parent in PurePosixPath(root).parents)]
    return {
        **physical,
        **quota,
        "personal_bytes": native["stored_bytes"] + sum(scopes[root]["used_bytes"] for root in personal_roots),
        "personal_deleted_bytes": sum(scopes[root]["deleted_bytes"] for root in personal_roots),
        "personal_files": native,
        "workspaces": [{"key": item["key"], "name": item["name"], **scopes[item["root"]]} for item in workspaces],
    }


def _source_chats(user, scope: WorkspaceScope, path: str, file_id: str | None, matched_ids: set[str]) -> list[dict]:
    user_id = str(user.id)
    target = PurePosixPath(scope.terminal_path(path))
    with get_db() as db:
        if file_id:
            if not db.query(FileRecord.id).filter(FileRecord.id == file_id, FileRecord.user_id == user_id).first():
                raise HTTPException(status_code=404, detail="File not found")
            linked = db.query(ChatFile.chat_id).filter(ChatFile.file_id == file_id)
            rows = db.query(Chat.id, Chat.title, Chat.created_at, Chat.updated_at).filter(
                Chat.user_id == user_id,
                Chat.id.in_(linked),
            ).order_by(Chat.updated_at.desc()).all()
            return [dict(row._mapping) for row in rows]
        if scope.folder_id is not None or scope.project_id is not None:
            query = db.query(Chat.id, Chat.title, Chat.created_at, Chat.updated_at).filter(
                Chat.user_id == user_id,
            )
            if scope.folder_id is not None:
                query = query.filter(Chat.folder_id == scope.folder_id)
            elif scope.project_id is not None:
                query = query.filter(Chat.project_id == scope.project_id)
            rows = query.order_by(Chat.updated_at.desc(), Chat.id).all()
            return [dict(row._mapping) for row in rows]
        sessions = db.query(Chat.id, Chat.title, Chat.created_at, Chat.updated_at, AgentSession.context_state).join(
            AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id)
        ).filter(Chat.user_id == user_id).order_by(Chat.updated_at.desc()).all()
        related = {}
        for row in sessions:
            root = (row.context_state or {}).get("workspace_root")
            if not root or not target.is_relative_to(root):
                continue
            if PurePosixPath(root).is_relative_to(f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}"):
                related[row.id] = {key: getattr(row, key) for key in ("id", "title", "created_at", "updated_at")}
            elif row.id in matched_ids:
                related[row.id] = {key: getattr(row, key) for key in ("id", "title", "created_at", "updated_at")}
        files = db.query(FileRecord.id, FileRecord.meta).filter(
            FileRecord.user_id == user_id,
            cast(FileRecord.meta, String).contains(target.name, autoescape=True),
        ).all()
        linked_files = set()
        linked_chats = set()
        for file in files:
            for key in ("workspace", "library"):
                workspace = (file.meta or {}).get(key) or {}
                if workspace.get("root") and workspace.get("path") and PurePosixPath(workspace["root"], workspace["path"]) == target:
                    linked_files.add(file.id)
            for destination, entry in ((file.meta or {}).get("data") or {}).get("destinations", {}).items():
                chat_id, _, root = destination.partition(":")
                if root and entry.get("path") and PurePosixPath(root, entry["path"]) == target:
                    linked_chats.add(chat_id)
        if linked_files or linked_chats:
            file_chats = db.query(ChatFile.chat_id).filter(ChatFile.file_id.in_(linked_files))
            rows = db.query(Chat.id, Chat.title, Chat.created_at, Chat.updated_at).filter(
                Chat.user_id == user_id,
                or_(Chat.id.in_(linked_chats), Chat.id.in_(file_chats)),
            ).order_by(Chat.updated_at.desc()).all()
            related.update((row.id, dict(row._mapping)) for row in rows)
        return sorted(related.values(), key=lambda row: row["updated_at"], reverse=True)


@router.get("/source-chats")
async def workspace_source_chats(
    request: Request, response: Response, path: str = Query(..., min_length=1, max_length=4096),
    file_id: str | None = None, project_id: int | None = None,
    folder_id: str | None = None, chat_id: str | None = None,
    user=Depends(get_verified_user),
):
    scope = await asyncio.to_thread(_workspace_scope, user, project_id, folder_id=folder_id, chat_id=chat_id)
    path = _relative_path(path, allow_root=True)
    related = await asyncio.to_thread(_source_chats, user, scope, path, file_id, set())
    partial: set[str] = set()
    if (
        not related
        and not file_id
        and scope.metered
        and scope.folder_id is None
        and scope.project_id is None
    ):
        from open_webui.routers.chats import _await_search_request, _search_harness_chats
        matched = set(await _await_search_request(request, _search_harness_chats(
            str(user.id), path, archived=None, workspace_path=scope.terminal_path(path),
            partial=partial,
        )))
        related = await asyncio.to_thread(_source_chats, user, scope, path, None, matched)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Search-Partial"] = str(bool(partial)).lower()
    return related


def _personal_trash_sources(user_id: str) -> dict[PurePosixPath, dict]:
    root = PurePosixPath(AGENT_WORKSPACE_ROOT)
    chats_root = root / AGENT_CONVERSATION_WORKSPACE_DIRECTORY
    projects = {project.id: project for project in Projects.get_projects_by_user_id(user_id)}
    folders = Folders.get_folders_by_user_id(user_id)
    bindings = folder_workspace_bindings(folders)
    sources = {PurePosixPath(general_workspace_path(user_id)): {}}
    for project in projects.values():
        sources[PurePosixPath(project_workspace_path(project.id))] = {
            "project_id": project.id, "workspace_name": project.name,
        }
    folder_sources = {}
    for folder in folders:
        binding = bindings[folder.id]
        if binding.project_id is not None and binding.project_id not in projects:
            continue
        folder_sources[folder.id] = {"folder_id": folder.id, "workspace_name": folder.name}
        sources[PurePosixPath(binding.root)] = folder_sources[folder.id]

    with get_db() as db:
        rows = db.query(Chat.id, Chat.folder_id, Chat.project_id, *_session_location_columns()).outerjoin(
            AgentSession, and_(AgentSession.chat_id == Chat.id, AgentSession.user_id == user_id),
        ).filter(Chat.user_id == user_id).all()
    for row in rows:
        state = _location_state(row)
        try:
            if row.folder_id is None:
                if row.project_id is not None and not (
                    state.get("workspace_folder_selected") is True and not state.get("workspace_folder_id")
                ):
                    continue
                chat_root = conversation_execution_root(None, user_id, row.id, state)
                source = {"chat_id": row.id}
            elif row.folder_id in folder_sources:
                chat_root = conversation_private_workspace_root(user_id, row.id, state)
                source = {**folder_sources[row.folder_id], "source_chat_id": row.id}
            else:
                continue
        except ValueError:
            # Historical route records can refer to an invalid retired path.
            continue
        path = PurePosixPath(chat_root)
        if chats_root in path.parents:
            sources.setdefault(path, source)
    return sources


async def _list_all_workspace_trash(request: Request, user) -> dict:
    sources = await asyncio.to_thread(_personal_trash_sources, str(user.id))
    workspace = PurePosixPath(AGENT_WORKSPACE_ROOT)
    catalog_roots = (
        workspace / AGENT_CONVERSATION_WORKSPACE_DIRECTORY,
        workspace / AGENT_WORKSPACE_PROJECTS_DIRECTORY,
        workspace / ".folders",
    )
    roots = {
        next((root for root in catalog_roots if source.is_relative_to(root)), source)
        for source in sources
    }

    async def list_trash(root: PurePosixPath) -> list[dict]:
        proxied = _request_with(request, method="GET", query={"root": str(root)})
        storage, _ = await _proxy_json(proxied, user, "workspace/storage")
        entries = []
        for item in storage["trash"]:
            original = root / _relative_path(item["path"])
            source = next((parent for parent in original.parents if parent in sources), None)
            if source is not None:
                entries.append({
                    **item, **sources[source], "path": original.relative_to(source).as_posix(),
                })
        return entries

    # Catalog roots cover their descendants, including nested folders.
    results = await asyncio.gather(*(list_trash(root) for root in sorted(roots)
        if not any(parent in roots for parent in root.parents)))
    return {"entries": [entry for result in results for entry in result], "unavailable_directories": 0}


@router.get("/files")
async def list_personal_files(
    request: Request, trash: bool = False, user=Depends(get_verified_user),
    all_workspaces: bool = False,
):
    if trash and all_workspaces:
        return await _list_all_workspace_trash(request, user)
    entries, roots = await asyncio.to_thread(_personal_file_sources, str(user.id))
    library_sources = {}
    for entry in entries:
        location = entry.pop("_library_location", None)
        if location and location.get("root") and location.get("path"):
            library_sources[str(PurePosixPath(location["root"], location["path"]))] = entry["file_id"]
    stored_paths = {path for entry in entries for path in entry.pop("_workspace_paths", [])}
    entries = [entry for entry in entries if not entry.pop("organized", False)]
    present = await _existing_chat_roots(request, user)
    roots = {root: chat_id for root, chat_id in roots.items() if chat_id is None or root in present}
    if trash:
        entries = []
    else:
        scopes = [WorkspaceScope(str(user.id), None, None, root) for root in roots]
        listings = await _list_many(request, user, [(scope, ".") for scope in scopes])
        attachments = await _list_many(request, user, [
            (scope, ".attachments") for scope in scopes
            if any(item["name"] == ".attachments" and item["type"] == "directory" for item in listings[scope.root]["entries"])
        ])
        sized_roots = []
        found_by_root = {}
        for scope in scopes:
            found = []
            for item in listings[scope.root]["entries"]:
                if item["name"] == ".attachments" and item["type"] == "directory":
                    found.extend(attachments[scope.terminal_path(".attachments")]["entries"])
                else:
                    found.append(item)
            found_by_root[scope.root] = found
            if any(item["type"] == "directory" for item in found):
                sized_roots.append(scope.root)
        sizes = {}
        if sized_roots:
            proxied = _request_with(request, method="POST", body=json.dumps({"roots": sized_roots}).encode("utf-8"))
            result = await _listing_storage(_proxy_json(proxied, user, "workspace/storage/batch"))
            if result is not None:
                sizes = result[0].get("scopes", {})
        for scope in scopes:
            for item in found_by_root[scope.root]:
                absolute = scope.terminal_path(item["path"])
                if absolute in stored_paths:
                    continue
                if item["type"] == "directory":
                    item["size"] = sizes.get(scope.root, {}).get("directories", {}).get(item["name"])
                entries.append({**item, "chat_id": roots[scope.root],
                                **({"source_file_id": library_sources[absolute]} if absolute in library_sources else {})})
        return {"entries": entries, "unavailable_directories": 0}
    limit = asyncio.Semaphore(8)

    async def list_trash(root: str, chat_id: str | None) -> list[dict]:
        async with limit:
            proxied = _request_with(request, method="GET", query={"root": root})
            result, _ = await _proxy_json(proxied, user, "workspace/storage")
            return [{**item, "chat_id": chat_id} for item in result["trash"]]

    results = await asyncio.gather(*(list_trash(root, chat_id) for root, chat_id in roots.items()), return_exceptions=True)
    failed = 0
    for result in results:
        if isinstance(result, HTTPException):
            if result.status_code < 500:
                raise result
            failed += 1
            log.warning("Workspace directory listing failed: %s", result.detail)
            continue
        if isinstance(result, BaseException):
            raise result
        entries.extend(result)
    return {"entries": entries, "unavailable_directories": failed}


async def _existing_chat_roots(request: Request, user) -> set[str]:
    chat_root = WorkspaceScope(
        str(user.id), None, None,
        f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}",
    )
    directories = await _list(request, user, ".", chat_root)
    return {
        chat_root.terminal_path(item["path"])
        for item in directories["entries"] if item["type"] == "directory"
    }


@router.post("/upload")
@router.post("/create")
async def upload_workspace_file(
    request: Request,
    directory: str = Query(
        default=DEFAULT_UPLOAD_DIRECTORY, min_length=1, max_length=4096
    ),
    relative_path: str | None = None,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    folder_id: str | None = None,
    chat_id: str | None = None,
):
    scope = _workspace_scope(user, project_id, folder_id=folder_id, chat_id=chat_id)
    directory = _relative_path(directory, allow_root=True)
    if scope.folder_id is not None and directory == DEFAULT_UPLOAD_DIRECTORY:
        directory = "."
    if relative_path is not None:
        relative_path = _relative_path(relative_path)
        if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in relative_path.split("/")):
            raise HTTPException(status_code=400, detail="Invalid upload path")
        parent = str(PurePosixPath(relative_path).parent)
        if parent != ".":
            directory = parent if directory == "." else f"{directory}/{parent}"
    result = await upload_to_workspace(request, user, directory, scope)
    if relative_path is not None and "/" in relative_path:
        result["folders_changed"] = await asyncio.to_thread(
            Folders.register_workspace_directories, scope.user_id, scope.root, [directory], scope.project_id)
    return result


@router.post("/folders/sync")
async def sync_uploaded_workspace_folders(request: Request, user=Depends(get_verified_user)):
    """Expose earlier directory uploads through the same native folder catalog."""
    user_id = str(user.id)
    owned = await asyncio.to_thread(Folders.get_folders_by_user_id, user_id)
    bindings = folder_workspace_bindings(owned)
    scopes = {binding.root: WorkspaceScope(user_id, binding.project_id, None, binding.root, folder_id)
              for folder_id, binding in bindings.items()}
    scopes.setdefault(general_workspace_path(user_id), WorkspaceScope(user_id, None, None, general_workspace_path(user_id)))
    def read_upload_metadata():
        with get_db() as db:
            sessions = db.query(AgentSession.chat_id, AgentSession.context_state).filter(AgentSession.user_id == user_id).all()
            uploads = db.query(StorageObject.workspace_id, StorageObject.path).filter(
                StorageObject.user_id == user_id, StorageObject.status == "ready",
                StorageObject.workspace_id.like("workspace-uploads:%")).all()
        return sessions, uploads

    sessions, uploads = await asyncio.to_thread(read_upload_metadata)
    for session in sessions:
        if not session.chat_id:
            continue
        state = session.context_state or {}
        root = conversation_execution_root(None, user_id, session.chat_id, state)
        scopes.setdefault(root, WorkspaceScope(user_id, None, None, root))
    namespaces = {_workspace_upload_namespace(root): scope for root, scope in scopes.items()}
    candidates = {}
    for namespace, path in uploads:
        scope = namespaces.get(namespace)
        directory = str(PurePosixPath(path).parent)
        if scope is None or directory == "." or any(part.startswith(".") or part in PRIVATE_WORKSPACE_DIRECTORIES for part in directory.split("/")):
            continue
        absolute = scope.terminal_path(directory)
        if absolute not in scopes:
            candidates[absolute] = (scope, directory)
    # Only catalog directories that still exist; a shell deletion must not resurrect them.
    parents = {(scope.root, str(PurePosixPath(directory).parent)): scope for scope, directory in candidates.values()}
    listings = await _list_many(request, user, [(scope, parent) for (_, parent), scope in parents.items()]) if parents else {}
    grouped = {}
    for scope, directory in candidates.values():
        parent = scope.terminal_path(str(PurePosixPath(directory).parent))
        if any(entry["type"] == "directory" and entry["name"] == PurePosixPath(directory).name
               for entry in listings.get(parent, {}).get("entries", [])):
            grouped.setdefault(scope.root, []).append(directory)
    changed = False
    for root, directories in grouped.items():
        scope = scopes[root]
        changed = await asyncio.to_thread(Folders.register_workspace_directories,
            user_id, root, directories, scope.project_id) or changed
    return {"changed": changed}


async def _create_empty_workspace_file(
    request: Request, user, directory: str, scope: WorkspaceScope, *, session_id: str | None,
) -> dict:
    """Use the established exclusive writer, including in retained Executors."""
    from open_webui.routers.dsh_web import (
        _resolve_terminal_target, _terminal_auth_token, _terminal_http, _terminal_json_object,
    )

    async with bounded_upload_request(request).form(max_files=1, max_fields=0) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            raise HTTPException(status_code=400, detail="File name is required")
        name = _relative_path(file.filename)
        if "/" in name:
            raise HTTPException(status_code=400, detail="Invalid workspace path")
        if await file.read(1):
            raise HTTPException(status_code=400, detail="New files must be empty")
    path = scope.terminal_path(name if directory == "." else f"{directory}/{name}")
    target = await _resolve_terminal_target(request, user)
    if not target.direct:
        raise HTTPException(status_code=503, detail="A direct workspace route is required")
    identity = session_id or f"workspace:{scope.storage_id}"
    capability = mint_executor_route_token(
        _terminal_auth_token(target), run_id=f"workspace:{scope.storage_id}",
        session_id=identity, cwd=scope.root, expires_at=int(time.time()) + 60,
    )
    code, body = await _terminal_http(
        replace(target, headers={"Authorization": f"Bearer {capability}"}),
        "POST", "executor/v1/fs", identity,
        payload={"action": "writeText", "target": path, "content": "", "expected": {"kind": "createIfAbsent"}},
    )
    if code >= 400:
        raise HTTPException(status_code=code, detail=(
            "A file with this name already exists" if code == 409 else "Workspace file could not be created"
        ))
    result = _terminal_json_object(body)
    if not result or result.get("operation") != "create":
        raise HTTPException(status_code=502, detail="Invalid workspace file response")
    return {"path": path, "size": 0}


async def upload_to_workspace(
    request: Request,
    user,
    directory: str,
    scope: WorkspaceScope,
    *,
    session_id: str | None = None,
) -> dict:
    """Stream one multipart file into an already-authorized workspace scope."""
    validate_upload_headers(request, max_bytes=MAX_WORKSPACE_UPLOAD_BYTES)
    directory = _relative_path(directory, allow_root=True)
    if session_id:
        await _ensure_workspace_root(request, user, scope, session_id=session_id)
    else:
        await _ensure_workspace_root(request, user, scope)
    if request.url.path.endswith("/create"):
        payload = await _create_empty_workspace_file(request, user, directory, scope, session_id=session_id)
    else:
        headers = {"X-Session-Id": session_id} if session_id else {}
        if scope.metered:
            headers["X-Writing-Storage-Bytes"] = str(await asyncio.to_thread(workspace_writing_bytes, scope.user_id))
        proxied = _request_with(
            request,
            query={"directory": scope.terminal_path(directory)},
            headers=headers,
        )
        payload, _ = await _proxy_json(proxied, user, "files/upload")
    path = scope.relative_path(payload.get("path"))
    size = int(payload.get("size") or 0)
    entry = {
        "type": "workspace_file",
        "path": path,
        "name": PurePosixPath(path).name,
        "size": size,
        "content_type": mimetypes.guess_type(path)[0],
        "status": "ready",
        "metered": scope.metered,
    }
    uploaded_at = int(time.time())
    await asyncio.to_thread(_record_workspace_upload, scope, path, size, uploaded_at)
    entry["uploaded_at"] = uploaded_at
    if scope.project_id is None:
        return entry
    StorageLedger.record_file(
        user_id=scope.user_id,
        workspace_id=scope.storage_id,
        path=scope.ledger_path(path),
        size_bytes=size,
        content_type=mimetypes.guess_type(path)[0],
        metadata={"source": "web.upload"},
    )
    return entry


@router.post("/prepare")
async def prepare_folder_workspace(
    request: Request,
    folder_id: str = Query(..., min_length=1, max_length=255),
    user=Depends(get_verified_user),
):
    """Explicitly materialize folder files before its first standalone view."""
    scope = await asyncio.to_thread(_workspace_scope, user, None, folder_id=folder_id)
    prepared = await ensure_shared_folder_workspace(request, user, scope)
    if prepared.get("supported") is False:
        raise HTTPException(status_code=503, detail="Folder files are temporarily unavailable. Please try again.")
    return prepared


@router.get("/list")
async def list_workspace_files(
    request: Request,
    path: str = Query(default=".", min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    chat_id: str | None = None,
    folder_id: str | None = None,
    include_storage: bool = False,
):
    path = _relative_path(path, allow_root=True)
    scope = await asyncio.to_thread(
        _workspace_scope, user, project_id, chat_id=chat_id, folder_id=folder_id
    )
    if scope.folder_id is not None:
        from open_webui.utils.conversation_file_move import schedule_folder_file_migration

        # Chats filed before 0.9 left their files in private dirs.
        schedule_folder_file_migration(request, user, scope.folder_id)
    return await list_workspace_directory(request, user, path, scope, include_storage=include_storage)


@router.get("/stat")
async def stat_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    folder_id: str | None = None,
    chat_id: str | None = None,
):
    scope = _workspace_scope(user, project_id, folder_id=folder_id, chat_id=chat_id)
    path = _relative_path(path)
    parsed = PurePosixPath(path)
    listing = await list_workspace_directory(request, user, str(parsed.parent), scope)
    entry = next(
        (item for item in listing["entries"] if item["name"] == parsed.name), None
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Workspace path not found")
    return entry


@router.get("/read")
async def read_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    start_line: int | None = Query(default=None, ge=1),
    end_line: int | None = Query(default=None, ge=1),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    folder_id: str | None = None,
    chat_id: str | None = None,
):
    scope = _workspace_scope(user, project_id, folder_id=folder_id, chat_id=chat_id)
    path = _relative_path(path)
    proxied = _request_with(
        request,
        query={
            "path": scope.terminal_path(path),
            "start_line": start_line,
            "end_line": end_line,
        },
    )
    payload, _ = await _proxy_json(proxied, user, "files/read")
    payload["path"] = scope.relative_path(payload.get("path"))
    return payload


@router.api_route("/download", methods=["GET", "HEAD"])
async def download_workspace_file(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    chat_id: str | None = None,
    folder_id: str | None = None,
    trash_id: str | None = Query(default=None, pattern=r"^[0-9a-f]{32}$"),
    archive: bool = False,
    archive_name: str | None = Query(default=None, max_length=255),
    source_chat_id: str | None = None,
):
    scope = _workspace_scope(user, project_id, chat_id=chat_id, folder_id=folder_id)
    path = _relative_path(path, allow_root=True)
    if archive:
        if trash_id is not None:
            raise HTTPException(status_code=400, detail="Deleted folders cannot be downloaded as ZIP")
        if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in PurePosixPath(path).parts):
            raise HTTPException(status_code=404, detail="Private workspace files are unavailable")
        return await _download_workspace_archive(
            request, user, scope, path, archive_name=archive_name,
        )
    if trash_id is not None:
        scope = _trash_source_scope(scope, {"source_chat_id": source_chat_id})
        proxied = _request_with(request, query={"trash_id": trash_id, "workspace_root": scope.root})
        return await _proxy(proxied, user, "files/trash/download")
    proxied = _request_with(
        request,
        query={"path": scope.terminal_path(path), "root": scope.root},
    )
    response = await _proxy(proxied, user, "files/download")
    if response.status_code in {200, 206}:
        response.headers["Content-Disposition"] = (
            f"attachment; filename*=UTF-8''{quote(PurePosixPath(path).name, safe='')}"
        )
    return response


async def _workspace_archive_entries(request: Request, user, scope: WorkspaceScope, directory: str):
    pending = [directory]
    seen_directories = {directory}
    entries: list[tuple[str, dict]] = []
    while pending:
        batch = pending[:256]
        del pending[:256]
        limit = asyncio.Semaphore(8)

        async def list_one(parent: str):
            async with limit:
                return parent, await list_workspace_directory(request, user, parent, scope)

        listings = await asyncio.gather(*(list_one(parent) for parent in batch))
        for parent, listing in listings:
            for item in listing.get("entries", []):
                relative = _relative_path(str(item.get("path") or ""))
                if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in PurePosixPath(relative).parts):
                    continue
                entry_type = "directory" if item.get("type") == "directory" else "workspace_file"
                entries.append((relative, item))
                if len(entries) > MAX_WORKSPACE_ARCHIVE_ENTRIES:
                    raise HTTPException(status_code=413, detail="Folder contains too many items to download")
                if entry_type == "directory" and relative not in seen_directories:
                    seen_directories.add(relative)
                    pending.append(relative)
    return entries


def _archive_relative_path(path: str, directory: str) -> str:
    candidate = PurePosixPath(path)
    base = PurePosixPath(directory)
    try:
        relative = candidate.relative_to(base) if directory != "." else candidate
    except ValueError as error:
        raise HTTPException(status_code=502, detail="Workspace listing escaped its folder") from error
    return relative.as_posix()


def _archive_timestamp(value: object) -> tuple[int, int, int, int, int, int] | None:
    try:
        timestamp = float(value)
        if timestamp > 1e12:
            timestamp /= 1000
        parts = time.gmtime(timestamp)
        year = min(2107, max(1980, parts.tm_year))
        return (year, parts.tm_mon, parts.tm_mday, parts.tm_hour, parts.tm_min, parts.tm_sec)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


async def _download_workspace_archive(
    request: Request, user, scope: WorkspaceScope, directory: str, *, archive_name: str | None,
):
    entries = await _workspace_archive_entries(request, user, scope, directory)
    requested_name = archive_name or (PurePosixPath(directory).name if directory != "." else "workspace")
    requested_name = PurePosixPath(requested_name).name.strip().strip(".")
    if not requested_name or requested_name in {".", ".."} or any(ord(char) < 32 for char in requested_name):
        raise HTTPException(status_code=400, detail="Invalid archive name")

    archive_dir = Path(DATA_DIR)
    archive_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(archive_dir).free < WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE:
        raise HTTPException(status_code=507, detail="Not enough temporary storage to create this download")
    descriptor, temporary = tempfile.mkstemp(prefix="workspace-", suffix=".zip", dir=archive_dir)
    os.close(descriptor)
    archive = zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True)
    written = 0
    try:
        prefix = requested_name
        root_info = zipfile.ZipInfo(f"{prefix}/")
        root_info.create_system = 3
        root_info.external_attr = 0o40755 << 16
        root_info.compress_type = zipfile.ZIP_STORED
        await asyncio.to_thread(archive.writestr, root_info, b"")

        for path, item in entries:
            relative = _archive_relative_path(path, directory)
            archive_path = f"{prefix}/{relative}"
            if item.get("type") == "directory":
                info = zipfile.ZipInfo(f"{archive_path.rstrip('/')}/")
                info.create_system = 3
                info.external_attr = 0o40755 << 16
                info.compress_type = zipfile.ZIP_STORED
                modified = _archive_timestamp(item.get("modified"))
                if modified:
                    info.date_time = modified
                await asyncio.to_thread(archive.writestr, info, b"")
                continue

            info = zipfile.ZipInfo(archive_path)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            info._compresslevel = 1
            modified = _archive_timestamp(item.get("modified"))
            if modified:
                info.date_time = modified
            proxied = _request_with(
                request,
                method="GET",
                query={"path": scope.terminal_path(path), "root": scope.root},
            )
            proxied.scope["headers"] = [
                (key, value)
                for key, value in proxied.scope.get("headers", [])
                if key.lower() not in {b"range", b"if-range", b"if-none-match"}
            ]
            response = await _proxy(proxied, user, "files/download")
            destination = None
            try:
                if response.status_code != 200:
                    body = await _response_body(response)
                    log.warning("Workspace download returned HTTP %s: %.500r", response.status_code, body)
                    raise HTTPException(status_code=response.status_code, detail="Workspace file download failed")

                destination = await asyncio.to_thread(archive.open, info, "w", force_zip64=True)

                async def write_chunk(chunk: bytes):
                    nonlocal written
                    if not chunk:
                        return
                    written += len(chunk)
                    await asyncio.to_thread(destination.write, chunk)
                    if written % (16 * 1024 * 1024) < len(chunk):
                        free = await asyncio.to_thread(lambda: shutil.disk_usage(archive_dir).free)
                        if free < WORKSPACE_ARCHIVE_FREE_SPACE_RESERVE:
                            raise HTTPException(status_code=507, detail="Temporary storage is full while creating this download")

                body = getattr(response, "body", None)
                if body is not None:
                    await write_chunk(bytes(body))
                else:
                    async for chunk in response.body_iterator:
                        await write_chunk(chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk))
            finally:
                if destination is not None and not destination.closed:
                    await asyncio.to_thread(destination.close)
                background = getattr(response, "background", None)
                if background is not None:
                    response.background = None
                    await background()

        await asyncio.to_thread(archive.close)
        archive = None
        return TemporaryWorkspaceArchiveResponse(
            temporary,
            media_type="application/zip",
            filename=f"{requested_name}.zip",
            headers={"Cache-Control": "private, no-store"},
        )
    except BaseException:
        if archive is not None:
            await asyncio.to_thread(archive.close)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


@router.post("/mkdir")
async def create_workspace_directory(
    request: Request,
    user=Depends(get_verified_user),
):
    payload = await _json_body(request)
    if not any(payload.get(key) is not None for key in ("project_id", "folder_id", "chat_id")):
        raise HTTPException(status_code=400, detail="Choose a folder before creating a subfolder")
    scope = _workspace_scope(user, payload.get("project_id"), folder_id=payload.get("folder_id"), chat_id=payload.get("chat_id"))
    path = _relative_path(str(payload.get("path") or ""))
    scope, path = _mutable_workspace_path(scope, path)
    await _ensure_workspace_root(request, user, scope)
    proxied = _request_with(
        request,
        body=json.dumps({"path": scope.terminal_path(path)}).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/mkdir")
    normalized_result_path = scope.relative_path(result.get("path"))
    await asyncio.to_thread(Folders.register_workspace_directories,
        scope.user_id, scope.root, [normalized_result_path], scope.project_id)
    if scope.project_id is not None:
        StorageLedger.record_file(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            path=scope.ledger_path(normalized_result_path),
            size_bytes=0,
            object_type="directory",
            metadata={"source": "web.mkdir"},
        )
    return {
        "type": "directory",
        "path": normalized_result_path,
        "name": PurePosixPath(path).name,
        "size": None,
        "content_type": None,
        "status": "ready",
        "metered": scope.metered,
    }


@router.post("/write")
async def write_workspace_file(request: Request, user=Depends(get_verified_user)):
    """Update an existing UTF-8 regular file in the authorized workspace."""
    payload = await _json_body(request)
    if not any(payload.get(key) is not None for key in ("project_id", "folder_id", "chat_id")):
        raise HTTPException(status_code=400, detail="Choose a folder before writing a file")
    scope = await asyncio.to_thread(_workspace_scope, user, payload.get("project_id"), folder_id=payload.get("folder_id"), chat_id=payload.get("chat_id"))
    path = _relative_path(str(payload.get("path") or ""))
    scope, path = _mutable_workspace_path(scope, path)
    if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in PurePosixPath(path).parts):
        raise HTTPException(status_code=404, detail="Private workspace files are unavailable")
    content = payload.get("content")
    if not isinstance(content, str):
        raise HTTPException(status_code=400, detail="Workspace file content is required")
    encoded = _workspace_text_bytes(content)
    if len(encoded) > MAX_WORKSPACE_EDIT_BYTES:
        raise HTTPException(status_code=413, detail="Workspace file is too large to edit")
    # Read through the executor first so missing, binary, and non-regular paths
    # cannot be recreated by the write endpoint. This is intentionally a
    # save-time check; concurrent replacement between read and write remains
    # governed by the executor and is reported as its write result.
    check = _request_with(request, method="GET", query={"path": scope.terminal_path(path), "root": scope.root, "max_bytes": MAX_WORKSPACE_EDIT_BYTES})
    response = await _proxy(check, user, "files/download")
    original = await _response_body(response, max_bytes=MAX_WORKSPACE_EDIT_BYTES)
    if response.status_code != 200:
        raise HTTPException(status_code=response.status_code if response.status_code >= 400 else 502,
                            detail="Workspace file could not be opened for saving")
    _validate_workspace_text(original)
    growth = len(encoded) - len(original)
    if growth > 0 and scope.metered:
        writing_bytes = await asyncio.to_thread(workspace_writing_bytes, scope.user_id)
        if writing_bytes:
            physical = await workspace_storage_batch(request, user, [scope.root])
            if not any(PurePosixPath(scope.root).is_relative_to(root) for root in physical["exempt_roots"]):
                quota = personal_quota(physical, writing_bytes)
                if quota["quota_bytes"] and growth > quota["available_bytes"]:
                    raise HTTPException(413, "Harness workspace quota exceeded")
    proxied = _request_with(
        request,
        body=json.dumps({"path": scope.terminal_path(path), "content": content}).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/write")
    normalized = scope.relative_path(result.get("path"))
    size = len(encoded)
    if scope.project_id is not None:
        StorageLedger.observe_file(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            path=scope.ledger_path(normalized),
            size_bytes=size,
            metadata={"source": "web.write"},
        )
    return {"type": "workspace_file", "path": normalized, "size": size, "status": "ready", "metered": scope.metered}


@router.post("/move")
async def move_workspace_entry(
    request: Request,
    user=Depends(get_verified_user),
):
    payload = await _json_body(request)
    scope = _workspace_scope(user, payload.get("project_id"), folder_id=payload.get("folder_id"), chat_id=payload.get("chat_id"))
    destination_scope = payload.get("destination_scope")
    if destination_scope is not None and not isinstance(destination_scope, dict):
        raise HTTPException(status_code=400, detail="Invalid destination workspace")
    target = scope if destination_scope is None else _workspace_scope(
        user, destination_scope.get("project_id"), folder_id=destination_scope.get("folder_id"),
        chat_id=destination_scope.get("chat_id"),
    )
    source = _relative_path(str(payload.get("source") or ""))
    destination = _relative_path(str(payload.get("destination") or ""))
    scope, source = _mutable_workspace_path(scope, source)
    target, destination = _mutable_workspace_path(target, destination)
    if payload.get("file_id"):
        return await _move_stored_file(request, user, target, str(payload["file_id"]), destination)
    await _ensure_workspace_root(request, user, target)
    headers = {"X-Writing-Storage-Bytes": str(await asyncio.to_thread(workspace_writing_bytes, target.user_id))} if target.metered else None
    proxied = _request_with(
        request,
        headers=headers,
        body=json.dumps(
            {
                "source": scope.terminal_path(source),
                "destination": target.terminal_path(destination),
            }
        ).encode("utf-8"),
    )
    result, _ = await _proxy_json(proxied, user, "files/move")
    normalized_source = scope.relative_path(result.get("source"))
    normalized_destination = target.relative_path(result.get("destination"))
    await asyncio.to_thread(_move_file_locations, scope.user_id, scope.root, normalized_source, target.root, normalized_destination)
    if scope.project_id is not None:
        if target.project_id is not None:
            await asyncio.to_thread(
                StorageLedger.move_prefix,
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                source=scope.ledger_path(normalized_source),
                destination=target.ledger_path(normalized_destination),
                destination_workspace_id=target.storage_id,
            )
        else:
            await asyncio.to_thread(
                StorageLedger.purge_prefix,
                user_id=scope.user_id, workspace_id=scope.storage_id,
                path=scope.ledger_path(normalized_source), ready_only=True,
            )
    return {
        "source": normalized_source,
        "destination": normalized_destination,
        "metered": target.metered,
    }


def move_file_locations(user_id: str, source_root: str, source: str, target_root: str, destination: str) -> None:
    """Relocate owned file metadata after an authorized physical file/directory move."""
    from open_webui.utils.dsh_file_attachments import committed_attachment_path

    old_path = PurePosixPath(source_root, source)
    new_path = PurePosixPath(target_root, destination)

    def relocated(root, path):
        if not root or not path:
            return None
        current = PurePosixPath(root, path)
        if not current.is_relative_to(old_path):
            return None
        return str((new_path / current.relative_to(old_path)).relative_to(target_root))

    with get_db() as db:
        rows = db.query(FileRecord).filter(
            FileRecord.user_id == user_id,
        ).with_for_update().all()
        for row in rows:
            metadata = dict(row.meta or {})
            changed = False
            for key in ("library", "workspace"):
                location = metadata.get(key) or {}
                path = relocated(location.get("root"), location.get("path"))
                if path is not None:
                    metadata[key] = {**location, "root": target_root, "path": path}
                    changed = True
            data = metadata.get("data") or {}
            destinations = dict(data.get("destinations") or {})
            for key, location in list(destinations.items()):
                absolute = committed_attachment_path(key, location)
                if absolute is not None and PurePosixPath(absolute).is_relative_to(old_path):
                    moved = new_path / PurePosixPath(absolute).relative_to(old_path)
                    path = str(moved.relative_to(target_root))
                    # Folder receipts expose a UI alias as well as the physical
                    # absolute path; preserve that alias on an in-folder rename.
                    if source_root == target_root and str(location.get("path", "")).startswith(".folder-files/"):
                        path = ".folder-files/" + path
                    prefix = key.partition(":")[0]
                    del destinations[key]
                    destinations[f"{prefix}:{target_root}"] = {
                        **location, "path": path, "absolute_path": str(moved),
                    }
                    changed = True
            if changed:
                if destinations:
                    metadata["data"] = {**data, "destinations": destinations}
                row.meta = metadata
                row.updated_at = int(time.time())
        StorageLedgerTable().move_prefix(user_id=user_id,
            workspace_id=_workspace_upload_namespace(source_root), source=source, destination=destination,
            destination_workspace_id=_workspace_upload_namespace(target_root), db=db)
        moved_roots = Folders.relocate_workspace_directories(user_id, str(old_path), str(new_path), db=db)
        from open_webui.env import ENABLE_LIBRARY
        if ENABLE_LIBRARY:
            from open_webui.utils.library.workspace import relocate_papers
            relocate_papers(db, user_id, str(old_path), str(new_path))
        for previous, current in moved_roots:
            namespace = _workspace_upload_namespace(previous)
            # Uploads made while a child folder was selected have their own namespace.
            prefixes = {row[0].split("/")[0] for row in db.query(StorageObject.path).filter(
                StorageObject.user_id == user_id, StorageObject.workspace_id == namespace,
                StorageObject.status == "ready").all()}
            for prefix in prefixes:
                StorageLedgerTable().move_prefix(user_id=user_id, workspace_id=namespace,
                    source=prefix, destination=prefix,
                    destination_workspace_id=_workspace_upload_namespace(current), db=db)
        db.commit()


# Keep the existing internal entry point for management moves and integrations.
_move_file_locations = move_file_locations


async def _move_stored_file(request: Request, user, target: WorkspaceScope, file_id: str, destination: str) -> dict:
    """Organize an attachment without changing the original URL used by chats."""
    with get_db() as db:
        file = db.query(FileRecord).filter_by(id=file_id, user_id=str(user.id)).with_for_update().first()
        if file is None or not file.path:
            raise HTTPException(status_code=404, detail="File not found")
        if (file.meta or {}).get("library"):
            raise HTTPException(status_code=409, detail="The file has already moved; refresh the folder")
        local = Path(Storage.get_file(file.path))
        if not local.is_file():
            raise HTTPException(status_code=404, detail="Original file is unavailable")
        parent = str(PurePosixPath(destination).parent)
        listing = await _list(request, user, parent, target)
        if any(item["path"] == destination for item in listing["entries"]):
            raise HTTPException(status_code=409, detail="Destination already exists")
        with local.open("rb") as original:
            multipart = httpx.Request("POST", "http://workspace/upload", files={
                "file": (PurePosixPath(destination).name, original, (file.meta or {}).get("content_type") or "application/octet-stream"),
            })
            chunks = iter(multipart.stream)
            async def receive():
                chunk = await asyncio.to_thread(next, chunks, None)
                return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}
            upload = _request_with(request, headers=dict(multipart.headers))
            upload = Request(upload.scope, receive=receive)
            result = await upload_to_workspace(upload, user, parent, target)
        file.meta = {**(file.meta or {}), "library": {"root": target.root, "path": result["path"]}}
        file.updated_at = int(time.time())
        db.commit()
    return {"source": file_id, "destination": result["path"], "metered": target.metered}


async def trash_folder_workspace(request: Request, user, folder_id: str) -> int:
    """Move a folder's files to the recycle bin before the folder row is deleted.

    Subfolders are promoted, and a subfolder's directory can live inside its
    parent's; entries containing another folder's root therefore stay. The
    recycle bin's 30-day retention owns final deletion. Returns the number of
    entries moved; read failures leave the files in place.
    """
    scope = await asyncio.to_thread(_folder_workspace_scope, user, folder_id)
    others = [
        PurePosixPath(binding.root)
        for other_id, binding in folder_workspace_bindings(Folders.get_folders_by_user_id(str(user.id)) or []).items()
        if other_id != folder_id
    ]
    root = PurePosixPath(scope.root)
    if root in others:
        return 0  # Another folder still owns this directory.
    listing = await _list(request, user, ".", scope)
    moved = 0
    for item in listing.get("entries") or []:
        name = item.get("name")
        if not isinstance(name, str) or not name or name in {".", ".."} or "/" in name:
            continue
        if any(other.is_relative_to(root / name) for other in others):
            continue
        await delete_workspace_entry(request, path=name, purge=False, project_id=None,
            user=user, chat_id=None, folder_id=folder_id)
        moved += 1
    return moved


@router.delete("/delete")
async def delete_workspace_entry(
    request: Request,
    path: str = Query(..., min_length=1, max_length=4096),
    purge: bool = Query(default=False),
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    chat_id: str | None = None,
    folder_id: str | None = None,
):
    scope = _workspace_scope(user, project_id, chat_id=chat_id, folder_id=folder_id)
    path = _relative_path(path)
    scope, path = _mutable_workspace_path(scope, path)
    await _ensure_workspace_root(request, user, scope)
    trash_id = uuid.uuid4().hex
    if purge:
        trash_ids = (
            StorageLedger.deleted_trash_ids(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=scope.ledger_path(path),
            )
            if scope.project_id is not None
            else []
        )
        if trash_ids:
            proxied = _request_with(
                request,
                method="POST",
                body=json.dumps({"trash_ids": trash_ids, "workspace_root": scope.root}).encode("utf-8"),
            )
            await _proxy_json(proxied, user, "files/trash/purge")
            count = StorageLedger.purge_prefix(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=scope.ledger_path(path),
            )
            await asyncio.to_thread(_workspace_upload_lifecycle, scope, "purge_prefix", path=path)
            return {
                "status": True,
                "path": path,
                "storage_status": "purged",
                "purged": count,
            }
        proxied = _request_with(
            request,
            query={"path": scope.terminal_path(path)},
        )
        payload, _ = await _proxy_json(proxied, user, "files/delete")
        normalized_path = scope.relative_path(payload.get("path"))
        is_directory = payload.get("type") in {"directory", "folder"}
        if scope.project_id is not None:
            if is_directory:
                StorageLedger.purge_prefix(
                    user_id=scope.user_id,
                    workspace_id=scope.storage_id,
                    path=scope.ledger_path(normalized_path),
                )
            else:
                StorageLedger.purge_path(
                    user_id=scope.user_id,
                    workspace_id=scope.storage_id,
                    path=scope.ledger_path(normalized_path),
                )
        await asyncio.to_thread(_workspace_upload_lifecycle, scope, "purge_prefix", path=normalized_path)
        return {
            "status": True,
            "path": normalized_path,
            "type": payload.get("type"),
            "storage_status": "purged",
            "metered": scope.metered,
        }

    proxied = _request_with(
        request,
        method="POST",
        body=json.dumps(
            {
                "path": scope.terminal_path(path),
                "trash_id": trash_id,
                "workspace_root": scope.root,
            }
        ).encode("utf-8"),
    )
    payload, _ = await _proxy_json(proxied, user, "files/trash")
    normalized_path = scope.relative_path(payload.get("path"))
    if scope.project_id is None:
        await asyncio.to_thread(_workspace_upload_lifecycle, scope, "mark_deleted_prefix",
            path=normalized_path, metadata={"trash_id": trash_id, "trash_root_path": normalized_path})
        return {
            "status": True,
            "path": normalized_path,
            "type": payload.get("type"),
            "storage_status": "deleted",
            "trash_id": trash_id,
            "metered": scope.metered,
        }
    try:
        is_directory = payload.get("type") in {"directory", "folder"}
        trash_metadata = {"trash_id": trash_id, "trash_root_path": scope.ledger_path(normalized_path)}
        if is_directory:
            StorageLedger.mark_deleted_prefix(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=scope.ledger_path(normalized_path),
                metadata=trash_metadata,
            )
        else:
            StorageLedger.mark_deleted(
                user_id=scope.user_id,
                workspace_id=scope.storage_id,
                path=scope.ledger_path(normalized_path),
                metadata=trash_metadata,
            )
    except Exception as error:
        # Keep the database and filesystem lifecycle aligned. If the ledger
        # cannot commit `deleted`, restore the physical entry before failing.
        try:
            restore = _request_with(
                request,
                method="POST",
                body=json.dumps({"trash_id": trash_id, "workspace_root": scope.root}).encode("utf-8"),
            )
            await _proxy_json(restore, user, "files/trash/restore")
        except Exception:
            log.critical(
                "Could not restore workspace entry %s after ledger failure",
                normalized_path,
                exc_info=True,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wanglab workspace recycle bin is unavailable",
        ) from error
    await asyncio.to_thread(_workspace_upload_lifecycle, scope, "mark_deleted_prefix",
        path=normalized_path, metadata={"trash_id": trash_id, "trash_root_path": normalized_path})
    return {
        "status": True,
        "path": normalized_path,
        "type": payload.get("type"),
        "storage_status": "deleted",
        "trash_id": trash_id,
        "metered": True,
    }


@router.get("/storage")
@router.get("/quota")
async def get_workspace_quota(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    chat_id: str | None = None,
    folder_id: str | None = None,
    include_conversation_trash: bool = False,
):
    scope = await asyncio.to_thread(
        _workspace_scope, user, project_id, chat_id=chat_id, folder_id=folder_id
    )
    storage = await _storage(request, user, scope)
    if include_conversation_trash and scope.folder_id is not None:
        # Entries deleted from member chat dirs before their files moved here.
        roots = await asyncio.to_thread(folder_conversation_private_roots, scope.user_id, scope.folder_id)

        async def conversation_trash(chat_id, root):
            result = await _storage(request, user, WorkspaceScope(scope.user_id, None, None, root))
            return [{**entry, "source_chat_id": chat_id} for entry in result.get("trash", [])]

        results = await asyncio.gather(*(conversation_trash(chat_id, root) for chat_id, root in roots.items()))
        storage["trash"] = [*storage.get("trash", []), *(entry for entries in results for entry in entries)]
    return storage


def _trash_source_scope(scope: WorkspaceScope, body: dict) -> WorkspaceScope:
    chat_id = body.get("source_chat_id")
    if chat_id is None:
        return scope
    root = (folder_conversation_private_roots(scope.user_id, scope.folder_id).get(chat_id)
            if scope.folder_id is not None and isinstance(chat_id, str) else None)
    if root is None:
        raise HTTPException(status_code=404, detail="Conversation files are no longer in this folder")
    return WorkspaceScope(scope.user_id, None, None, root)


async def _storage(request: Request, user, scope: WorkspaceScope, *, directory: str = ".") -> dict:
    proxied = _request_with(request, method="GET", query={"root": scope.root, "directory": scope.terminal_path(directory)})
    physical, _ = await _proxy_json(proxied, user, "workspace/storage")
    metered = physical["quota_bytes"] > 0
    writing_bytes = await asyncio.to_thread(workspace_writing_bytes, scope.user_id) if metered else 0
    return {
        **physical,
        **personal_quota(physical, writing_bytes),
        "user_id": scope.user_id,
        "workspace_id": scope.storage_id,
        "metered": metered,
    }


@router.post("/restore")
async def restore_workspace_entry(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    chat_id: str | None = None,
    user=Depends(get_verified_user),
    folder_id: str | None = None,
):
    folder_scope = _workspace_scope(user, project_id, chat_id=chat_id, folder_id=folder_id)
    body = await _json_body(request)
    scope = _trash_source_scope(folder_scope, body)
    trash_id = body.get("trash_id")
    if not isinstance(trash_id, str):
        raise HTTPException(status_code=400, detail="Trash entry is required")
    proxied = _request_with(
        request, method="POST",
        body=json.dumps({"trash_id": trash_id, "workspace_root": scope.root}).encode("utf-8"),
    )
    restored, _ = await _proxy_json(proxied, user, "files/trash/restore")
    if scope.project_id is not None:
        StorageLedger.restore_trash(user_id=scope.user_id, workspace_id=scope.storage_id, trash_id=trash_id)
    await asyncio.to_thread(_workspace_upload_lifecycle, scope, "restore_trash", trash_id=trash_id)
    path = scope.relative_path(restored["path"])
    if scope is not folder_scope and path != ".":
        # A chat dir in a folder is not shown anywhere; put the restored entry
        # where the folder's files are, like the rest of that chat's files.
        from open_webui.utils.conversation_file_move import move_chat_files_into_folder
        from open_webui.utils.agent_workspace import translate_moved_path, workspace_move_entries

        moves = await move_chat_files_into_folder(request, user, chat_id=body["source_chat_id"],
            state={"workspace_private_root": scope.root}, target=folder_scope,
            names={PurePosixPath(path).parts[0]})
        moved = translate_moved_path(scope.terminal_path(path), workspace_move_entries(moves))
        if moved is not None:
            return {"status": True, "path": folder_scope.relative_path(moved[0])}
    return {"status": True, "path": path}


@router.post("/purge-deleted")
async def purge_deleted_workspace_entries(
    request: Request,
    project_id: int | None = Query(default=None, ge=1),
    user=Depends(get_verified_user),
    chat_id: str | None = None,
    folder_id: str | None = None,
):
    scope = _workspace_scope(user, project_id, chat_id=chat_id, folder_id=folder_id)
    raw = await request.body()
    body = await _json_body(request) if raw else {}
    scope = _trash_source_scope(scope, body)
    trash_ids = body.get("trash_ids")
    if trash_ids is not None and (
        not isinstance(trash_ids, list) or not trash_ids
        or any(not isinstance(item, str) or not item for item in trash_ids)
    ):
        raise HTTPException(status_code=400, detail="Select files to delete permanently")
    purge = {"workspace_root": scope.root}
    if trash_ids is not None:
        purge["trash_ids"] = trash_ids
    proxied = _request_with(request, method="POST", body=json.dumps(purge).encode("utf-8"))
    physical, _ = await _proxy_json(proxied, user, "files/trash/purge")
    count = (
        StorageLedger.purge_deleted(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            path=scope.ledger_path(".") if folder_id is not None else None,
            trash_ids=trash_ids,
        )
        if scope.project_id is not None
        else 0
    )
    await asyncio.to_thread(_workspace_upload_lifecycle, scope, "purge_deleted", trash_ids=trash_ids)
    return {
        "status": True,
        "purged": count,
        "physical_entries": int(physical.get("purged") or 0),
    }
