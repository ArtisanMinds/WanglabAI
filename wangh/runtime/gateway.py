import asyncio
import fcntl
import base64
import errno
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import signal
import socket
import stat as stat_module
import subprocess
import tempfile
import threading
import time
import uuid
from functools import lru_cache, wraps
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import AsyncIterator, BinaryIO, Iterator, NoReturn
from urllib.parse import quote, urlsplit

if os.name == "posix":
    import fcntl
    import pty
    import struct
    import termios

import httpx
from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

logger = logging.getLogger(__name__)
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from websockets.asyncio.client import connect as websocket_connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus


TERMINAL_ORIGIN = "http://127.0.0.1:8001"
HARNESS_ORIGIN = "http://127.0.0.1:8765"
# Keep the terminal transport bounded; DSH history snapshots are server-generated
# and can exceed the ASGI inbound limit (which does not limit outgoing frames).
WEBSOCKET_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
HARNESS_EPOCH = str(uuid.uuid4())
GATEWAY_MODE = os.environ.get("AGENT_GATEWAY_MODE", "executor").strip().lower()
if GATEWAY_MODE not in {"executor", "dsh-worker"}:
    raise RuntimeError("AGENT_GATEWAY_MODE must be executor or dsh-worker")
HAS_TERMINAL = GATEWAY_MODE == "executor"
HAS_HARNESS = GATEWAY_MODE == "dsh-worker"
HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10, read=None, write=None, pool=10),
        limits=httpx.Limits(max_connections=128, max_keepalive_connections=32, keepalive_expiry=4),
    )
    try:
        yield
    finally:
        await _shutdown_executor_terminals()
        await _shutdown_executor_processes()
        await app.state.client.aclose()


app = FastAPI(lifespan=lifespan)

UPLOAD_CHUNK_BYTES = 1024 * 1024
MAX_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_MULTIPART_BYTES = MAX_UPLOAD_BYTES + 1024 * 1024
UPLOAD_TOO_LARGE = "File exceeds the 512 MiB upload limit"
SHARED_IMPORT_RECEIPT_NAME = "shared-folder-imports"
SHARED_IMPORT_EXCLUDED_DIRECTORIES = frozenset(
    {".wangh", ".wangh-runtime", ".wangh-trash", ".dsh", ".cache", ".composer", "__pycache__"}
)
PROMPT_RECEIPT_LIMIT = 4096
PROMPT_HISTORY_PAGE_SIZE = 200
PROMPT_HISTORY_MAX_PAGES = 50
BUNDLED_SKILLS_ROOT = Path("/opt/wangh/bundled-skills")
MUTATION_RECOVERY_GRACE_SECONDS = 2.0
MUTATION_RECOVERY_POLL_SECONDS = 0.2
_prompt_receipt_lock = asyncio.Lock()
_prompt_receipt_rpc_lock_guard = asyncio.Lock()
_prompt_receipt_rpc_locks: dict[str, tuple[asyncio.Lock, int]] = {}
_fork_receipt_lock = asyncio.Lock()
_workspace_upload_lock = asyncio.Lock()
_workspace_trash_lock = asyncio.Lock()
_executor_file_lock_guard = threading.Lock()
_executor_file_locks: dict[Path, tuple[threading.Lock, int]] = {}
_prompt_receipts: dict[str, dict[str, object]] | None = None
_RECEIPT_METHODS = {"session/prompt", "session/fork"}


@asynccontextmanager
async def _prompt_receipt_rpc_lock(rpc_id: str) -> AsyncIterator[None]:
    async with _prompt_receipt_rpc_lock_guard:
        lock, users = _prompt_receipt_rpc_locks.get(
            rpc_id, (asyncio.Lock(), 0)
        )
        _prompt_receipt_rpc_locks[rpc_id] = (lock, users + 1)
    await lock.acquire()
    try:
        yield
    finally:
        lock.release()
        async with _prompt_receipt_rpc_lock_guard:
            current = _prompt_receipt_rpc_locks.get(rpc_id)
            if current is not None and current[0] is lock:
                remaining = current[1] - 1
                if remaining <= 0:
                    _prompt_receipt_rpc_locks.pop(rpc_id, None)
                else:
                    _prompt_receipt_rpc_locks[rpc_id] = (lock, remaining)


def _upstream(path: str) -> tuple[str, str, bool]:
    if path == "agent" or path.startswith("agent/"):
        if not HAS_HARNESS:
            raise HTTPException(status_code=404, detail="DSH is not hosted here")
        relative = path[5:].lstrip("/")
        return HARNESS_ORIGIN, relative, True
    if not HAS_TERMINAL:
        raise HTTPException(status_code=404, detail="Terminal is not hosted here")
    return TERMINAL_ORIGIN, path, False


@lru_cache(maxsize=2)
def _read_harness_cookie(path: Path, generation: tuple[int, int, int]) -> str:
    """Read an atomically published private cookie once per file generation."""
    value = json.loads(path.read_text(encoding="utf-8"))
    cookie = value.get("cookie") if isinstance(value, dict) else None
    if not isinstance(cookie, str) or not re.fullmatch(r"dsh-auth-[A-Za-z0-9_-]+=[A-Za-z0-9_.-]+", cookie):
        raise ValueError("Invalid internal DSH session")
    return cookie


def _harness_auth_headers() -> dict[str, str]:
    path = Path(os.environ.get("DSH_HOME", "/home/user/.wangh")) / "gateway-auth.json"
    try:
        info = path.stat()
        cookie = _read_harness_cookie(path, (info.st_ino, info.st_mtime_ns, info.st_size))
    except (OSError, ValueError, TypeError) as error:
        raise HTTPException(status_code=503, detail="DSH is starting") from error
    return {"host": "127.0.0.1:8765", "origin": HARNESS_ORIGIN, "cookie": cookie}


def _request_headers(request: Request, harness: bool) -> dict[str, str]:
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in HOP_HEADERS and key.lower() != "host"
    }
    if harness:
        headers.pop("authorization", None)
        headers.update(_harness_auth_headers())
    else:
        headers["host"] = "127.0.0.1:8001"
    return headers


def _response_headers(
    response: httpx.Response,
    *,
    body_rewritten: bool = False,
) -> dict[str, str]:
    omitted = set(HOP_HEADERS)
    if body_rewritten:
        # httpx transparently decodes buffered responses returned by
        # mutation forwarding.  Do not advertise the upstream encoding or
        # compressed length for the decoded bytes sent to the browser.
        omitted.update({"content-encoding", "content-length"})
    return {
        key: value
        for key, value in response.headers.items()
        if key.lower() not in omitted
    }


async def _harness_ready(client: httpx.AsyncClient) -> bool:
    try:
        response = await client.post(
            f"{HARNESS_ORIGIN}/api/session/modelCatalog",
            headers=_harness_auth_headers(),
            json={
                "type": "client-request",
                "rpcId": "wangh-health",
                "method": "session/modelCatalog",
                "payload": {"args": {}},
            },
            timeout=2,
        )
        decoded = response.json()
        result = decoded.get("result") if isinstance(decoded, dict) else None
        return response.status_code == 200 and isinstance(result, dict) and result.get("ok") is True
    except (httpx.HTTPError, HTTPException, ValueError, TypeError):
        return False


@app.get("/health")
async def health(request: Request) -> JSONResponse:
    terminal = None
    if HAS_TERMINAL:
        terminal = False
        try:
            response = await request.app.state.client.get(
                f"{TERMINAL_ORIGIN}/health", timeout=2
            )
            terminal = response.status_code == 200
        except httpx.HTTPError:
            pass
    harness = await _harness_ready(request.app.state.client) if HAS_HARNESS else None
    ready = bool((terminal is not False) and (harness is not False))
    return JSONResponse(
        {
            "status": ready,
            "terminal": terminal,
            "harness": harness,
            "harness_epoch": HARNESS_EPOCH,
            "mode": GATEWAY_MODE,
        },
        status_code=200 if ready else 503,
    )


@app.get("/epoch")
async def epoch() -> JSONResponse:
    """Return the DSH process identity without running readiness probes.

    A full ``/health`` request intentionally checks both OpenTerminal and DSH,
    which is useful while provisioning a container but unnecessarily expensive
    on every turn.  WangH uses this endpoint after Terminals has already
    confirmed readiness; the UUID changes whenever this gateway process is
    recreated, so it still provides the restart boundary needed for recovery.
    """

    return JSONResponse({"status": True, "harness_epoch": HARNESS_EPOCH})


def _workspace_root() -> Path:
    return Path(os.environ.get("AGENT_WORKSPACE", "/home/user/workspace")).resolve()


TRASH_DIRECTORY_NAME = ".wangh-trash"


def _trash_root() -> Path:
    return _workspace_root() / TRASH_DIRECTORY_NAME


def _locked_trash_operation(operation):
    @wraps(operation)
    def locked(*args, **kwargs):
        root = _trash_root()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The storage manager uses this same lock for offline retention cleanup.
        descriptor = os.open(root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return operation(*args, **kwargs)
    return locked


def _workspace_entry(value: str, workspace_root: str | None = None) -> tuple[Path, str]:
    root = _workspace_root()
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve(strict=False)
    try:
        relative = resolved.relative_to(root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace path escapes its root",
        ) from exc
    if not relative.parts or relative.parts[0] == TRASH_DIRECTORY_NAME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reserved WangH workspace path",
        )
    if workspace_root is not None:
        scope, _ = _workspace_entry(workspace_root)
        if resolved == scope or not resolved.is_relative_to(scope):
            raise HTTPException(status_code=403, detail="Path escapes the conversation workspace")
    # Validate the target, but recycle or rename the link itself.
    entry = candidate.parent.resolve(strict=False) / candidate.name
    return entry, entry.relative_to(root).as_posix()


def _trash_bucket(trash_id: str) -> Path:
    if len(trash_id) != 32 or any(character not in "0123456789abcdef" for character in trash_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid WangH trash id",
        )
    return _trash_root() / trash_id


def _write_trash_metadata(bucket: Path, metadata: dict[str, object]) -> None:
    temporary = bucket / ".metadata.json.tmp"
    target = bucket / "metadata.json"
    temporary.write_text(
        json.dumps(metadata, ensure_ascii=True, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary, target)


@_locked_trash_operation
def _trash_workspace_entry(path: str, trash_id: str, workspace_root: str | None = None) -> dict[str, object]:
    source, relative = _workspace_entry(path, workspace_root)
    if not source.exists() and not source.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace path not found",
        )
    bucket = _trash_bucket(trash_id)
    if bucket.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WangH trash id already exists",
        )
    trash_root = _trash_root()
    trash_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    bucket.mkdir(mode=0o700)
    payload = bucket / "payload"
    is_directory = source.is_dir() and not source.is_symlink()
    try:
        _write_trash_metadata(
            bucket,
            {
                "version": 1,
                "trash_id": trash_id,
                "original_path": relative,
                "type": "directory" if is_directory else "file",
                "deleted_at": int(time.time() * 1000),
            },
        )
        os.replace(source, payload)
    except BaseException:
        shutil.rmtree(bucket, ignore_errors=True)
        raise
    return {
        "path": str(source),
        "workspace_path": relative,
        "type": "directory" if is_directory else "file",
        "trash_id": trash_id,
    }


@_locked_trash_operation
def _restore_workspace_entry(trash_id: str, workspace_root: str | None = None) -> dict[str, object]:
    bucket = _trash_bucket(trash_id)
    try:
        metadata = json.loads((bucket / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WangH trash entry not found",
        ) from exc
    original = metadata.get("original_path") if isinstance(metadata, dict) else None
    if isinstance(metadata, dict) and metadata.get("purged_at"):
        raise HTTPException(status_code=404, detail="Trash entry has expired")
    if not isinstance(original, str):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WangH trash metadata is invalid",
        )
    destination, relative = _workspace_entry(original, workspace_root)
    payload = bucket / "payload"
    if not payload.exists() and not payload.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WangH trash payload is missing",
        )
    if destination.exists() or destination.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace restore destination already exists",
        )
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.replace(payload, destination)
    shutil.rmtree(bucket)
    return {"path": str(destination), "workspace_path": relative, "trash_id": trash_id}


def _workspace_trash(workspace_root: str) -> list[dict[str, object]]:
    scope = _workspace_root() if workspace_root == str(_workspace_root()) else _workspace_entry(workspace_root)[0]
    root = _trash_root()
    entries = []
    for bucket in root.iterdir() if root.exists() else []:
        if not bucket.is_dir() or bucket.is_symlink():
            continue
        try:
            metadata = json.loads((bucket / "metadata.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue  # A trash operation has not committed its metadata yet.
        if metadata.get("purged_at"):
            continue
        original = (_workspace_root() / metadata["original_path"]).resolve(strict=False)
        if not original.is_relative_to(scope) or original == scope:
            continue
        payload = bucket / "payload"
        try:
            size, count = _directory_usage(payload) if payload.is_dir() and not payload.is_symlink() else (
                (payload.stat().st_size, 1) if payload.is_file() and not payload.is_symlink() else (0, 0)
            )
        except FileNotFoundError:
            continue
        entries.append({
            "trash_id": bucket.name, "path": original.relative_to(scope).as_posix(),
            "name": original.name, "type": metadata["type"], "size": size,
            "file_count": count, "deleted_at": metadata["deleted_at"],
        })
    return sorted(entries, key=lambda item: item["deleted_at"], reverse=True)


@_locked_trash_operation
def _purge_trash_entries(trash_ids: list[str] | None, workspace_root: str | None = None) -> dict[str, int]:
    root = _trash_root()
    if workspace_root is not None:
        eligible = {entry["trash_id"] for entry in _workspace_trash(workspace_root)}
        if trash_ids is not None and any(trash_id not in eligible for trash_id in trash_ids):
            raise HTTPException(status_code=403, detail="Trash entry is outside the workspace")
        trash_ids = sorted(eligible) if trash_ids is None else trash_ids
    if trash_ids is None:
        candidates = [entry for entry in root.iterdir() if re.fullmatch(r"[0-9a-f]{32}", entry.name)] if root.exists() else []
    else:
        candidates = [_trash_bucket(trash_id) for trash_id in dict.fromkeys(trash_ids)]
    purged = 0
    for candidate in candidates:
        if candidate.parent != root or not candidate.exists():
            continue
        if candidate.is_dir() and not candidate.is_symlink():
            shutil.rmtree(candidate)
        else:
            candidate.unlink(missing_ok=True)
        purged += 1
    return {"purged": purged}


def _directory_usage(root: Path) -> tuple[int, int]:
    total = 0
    count = 0
    pending = [root]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                    except (FileNotFoundError, PermissionError):
                        continue
        except (FileNotFoundError, PermissionError):
            continue
    return total, count


def _workspace_used_bytes(root: Path) -> int:
    return _directory_usage(root)[0]


def _directory_sizes(roots: list[Path]) -> dict[Path, tuple[int, int]]:
    """Measure overlapping roots once and roll file sizes up to each directory."""
    unique_roots = set(roots)
    scan_roots = [root for root in unique_roots if not any(parent in unique_roots for parent in root.parents)]
    sizes: dict[Path, tuple[int, int]] = {}
    pending = list(scan_roots)
    while pending:
        directory = pending.pop()
        total = count = 0
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                    except FileNotFoundError:
                        continue
        except FileNotFoundError:
            continue
        sizes[directory] = (total, count)
    for directory in sorted(sizes, key=lambda path: len(path.parts), reverse=True):
        if directory.parent in sizes:
            parent_bytes, parent_count = sizes[directory.parent]
            size, count = sizes[directory]
            sizes[directory.parent] = (parent_bytes + size, parent_count + count)
    return sizes


@app.post("/workspace/storage/batch")
async def workspace_storage_batch(request: Request) -> dict[str, object]:
    _verify_terminal_key(request)
    body = await request.json()
    roots = body.get("roots") if isinstance(body, dict) else None
    if not isinstance(roots, list) or any(not isinstance(root, str) for root in roots):
        raise HTTPException(status_code=400, detail="Workspace roots are required")
    directories = [_workspace_entry(root)[0] for root in dict.fromkeys(roots)]
    quota_roots = _quota_accounting_roots()
    exempt = tuple(root for root in _quota_exempt_roots() if any(root.is_relative_to(base) for base in quota_roots))
    async with _workspace_trash_lock:
        sizes, trash = await asyncio.gather(
            asyncio.to_thread(_directory_sizes, [*directories, *quota_roots, *exempt]),
            asyncio.to_thread(_workspace_trash, str(_workspace_root())),
        )
    deleted = [(Path(_workspace_root() / entry["path"]), entry) for entry in trash]
    quota_used = sum(sizes.get(root, (0, 0))[0] for root in quota_roots) - sum(sizes.get(root, (0, 0))[0] for root in exempt)
    if _workspace_quota_scope() == "projects":
        quota_used += sum(entry["size"] for path, entry in deleted
                          if any(path.is_relative_to(root) for root in quota_roots) and not _exempt(path, exempt))
    quota_used = max(0, quota_used)
    scopes = {}
    for directory in directories:
        active_bytes, count = sizes.get(directory, (0, 0))
        deleted_bytes = sum(entry["size"] for path, entry in deleted if path.is_relative_to(directory))
        counted_bytes = 0
        if not _exempt(directory, exempt):
            counted_bytes = sum(
                sizes.get(directory if directory.is_relative_to(root) else root, (0, 0))[0]
                for root in quota_roots if directory.is_relative_to(root) or root.is_relative_to(directory)
            ) - sum(sizes.get(root, (0, 0))[0] for root in exempt if root.is_relative_to(directory))
            if _workspace_quota_scope() == "projects":
                counted_bytes += sum(
                    entry["size"] for path, entry in deleted
                    if path.is_relative_to(directory) and any(path.is_relative_to(root) for root in quota_roots)
                    and not _exempt(path, exempt)
                )
        scopes[str(directory)] = {
            "used_bytes": active_bytes + deleted_bytes,
            "quota_used_bytes": counted_bytes,
            "active_bytes": active_bytes,
            "deleted_bytes": deleted_bytes,
            "object_count": count,
            "directories": {path.name: size for path, (size, _) in sizes.items() if path.parent == directory},
        }
    quota = _workspace_quota_bytes()
    return {
        "quota_bytes": quota, "quota_used_bytes": quota_used,
        "available_bytes": max(0, quota - quota_used), "scopes": scopes,
        "exempt_roots": [str(root) for root in exempt],
    }


@app.put("/workspace/quota-exempt")
async def workspace_quota_exempt(request: Request) -> dict[str, object]:
    """Replace the folders left out of the quota; their files are kept as they are."""
    _verify_terminal_key(request)
    body = await request.json()
    roots = body.get("roots") if isinstance(body, dict) else None
    if not isinstance(roots, list) or len(roots) > 20 or any(not isinstance(root, str) for root in roots):
        raise HTTPException(status_code=400, detail="Workspace roots are required")
    paths = [_workspace_entry(root)[0] for root in dict.fromkeys(roots)]
    target = _quota_exempt_file()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = target.with_suffix(".tmp")
    staged.write_text(json.dumps({"roots": [str(path) for path in paths]}))
    os.replace(staged, target)
    return {"roots": [str(path) for path in paths]}


@app.get("/workspace/storage")
async def workspace_storage(request: Request, root: str = Query(...), directory: str | None = None) -> dict[str, object]:
    _verify_terminal_key(request)
    scope, _ = _workspace_entry(root)
    listed = scope if directory in (None, root) else _workspace_entry(directory, root)[0]
    async with _workspace_trash_lock:
        sizes, trash = await asyncio.gather(
            asyncio.to_thread(_directory_sizes, [scope]),
            asyncio.to_thread(_workspace_trash, str(scope)),
        )
    active_bytes, file_count = sizes.get(scope, (0, 0))
    deleted_bytes = sum(entry["size"] for entry in trash)
    metered = any(scope.is_relative_to(root) for root in _quota_accounting_roots())
    quota_used = await asyncio.to_thread(_quota_used_bytes) if metered else 0
    return {
        "used_bytes": active_bytes + deleted_bytes,
        "active_bytes": active_bytes,
        "deleted_bytes": deleted_bytes,
        "object_count": file_count,
        "trash": trash,
        "directories": {path.name: size for path, (size, _) in sizes.items() if path.parent == listed},
        "hard_limit": metered and _workspace_has_hard_quota(),
        "quota_scope": _workspace_quota_scope() if metered else "general",
        "quota_used_bytes": quota_used,
        "quota_bytes": _workspace_quota_bytes() if metered else 0,
        "disk_available_bytes": (_workspace_pool(scope) or {}).get("available_bytes", 0),
    }


def _workspace_pool(root: Path) -> dict[str, int] | None:
    try:
        stats = os.statvfs(root)
    except OSError:
        return None
    block_size = stats.f_frsize or stats.f_bsize
    total_bytes = stats.f_blocks * block_size
    available_bytes = stats.f_bavail * block_size
    return {
        "total_bytes": total_bytes,
        "used_bytes": max(0, total_bytes - available_bytes),
        "available_bytes": max(0, available_bytes),
    }


def _workspace_quota_bytes() -> int:
    try:
        return max(0, int(os.environ.get("AGENT_WORKSPACE_QUOTA_BYTES", "0")))
    except (TypeError, ValueError):
        return 0


def _workspace_quota_scope() -> str:
    scope = os.environ.get("AGENT_WORKSPACE_QUOTA_SCOPE", "workspace").strip().lower()
    if scope not in {"projects", "user-persistent", "workspace"}:
        raise RuntimeError("Invalid workspace quota scope")
    return scope


def _quota_accounting_roots() -> tuple[Path, ...]:
    if _workspace_quota_scope() == "projects":
        return (_workspace_root() / ".projects", _workspace_root() / ".folders")
    if _workspace_quota_scope() != "user-persistent":
        return (_workspace_root(),)
    return (Path(
        os.environ.get("AGENT_PERSISTENT_DATA_ROOT", "/home/user")
    ).resolve(),)


def _quota_exempt_file() -> Path:
    return _workspace_root() / ".wangh" / "quota-exempt.json"


def _quota_exempt_roots() -> tuple[Path, ...]:
    """Folders the user hid (the Library folder): their files stay, but do not count toward the quota."""
    try:
        values = json.loads(_quota_exempt_file().read_text()).get("roots") or []
    except (FileNotFoundError, ValueError, AttributeError):
        return ()
    roots = []
    for value in values[:20]:
        try:
            roots.append(_workspace_entry(str(value))[0])
        except HTTPException:
            continue
    return tuple(roots)


def _exempt(path: Path, exempt: tuple[Path, ...]) -> bool:
    return any(path.is_relative_to(root) for root in exempt)


def _quota_used_bytes() -> int:
    roots = _quota_accounting_roots()
    exempt = tuple(root for root in _quota_exempt_roots() if any(root.is_relative_to(base) for base in roots))
    used = sum(_workspace_used_bytes(root) for root in roots) - sum(_workspace_used_bytes(root) for root in exempt)
    if _workspace_quota_scope() == "projects":
        used += sum(entry["size"] for root in roots for entry in _workspace_trash(str(root))
                    if not _exempt(_workspace_root() / str(entry["path"]), exempt))
    return max(0, used)


def _workspace_project_id() -> int | None:
    try:
        return int(os.environ.get("AGENT_WORKSPACE_PROJECT_ID", ""))
    except ValueError:
        return None


def _workspace_has_hard_quota() -> bool:
    return (
        os.environ.get("AGENT_WORKSPACE_HARD_QUOTA") == "1"
        and _workspace_project_id() is not None
    )


@app.get("/workspace/status")
async def workspace_status(request: Request) -> dict[str, object]:
    _verify_terminal_key(request)
    root = _workspace_root()
    if _quota_accounting_roots() == (root,):
        used_bytes = await asyncio.to_thread(_workspace_used_bytes, root)
        workspace_used_bytes = used_bytes
    else:
        used_bytes, workspace_used_bytes = await asyncio.gather(
            asyncio.to_thread(_quota_used_bytes),
            asyncio.to_thread(_workspace_used_bytes, root),
        )
    quota_bytes = _workspace_quota_bytes()
    project_id = _workspace_project_id()
    hard_quota = _workspace_has_hard_quota()
    available_bytes = max(0, quota_bytes - used_bytes)
    quota_scope = _workspace_quota_scope()
    result: dict[str, object] = {
        "project_id": project_id,
        "used_bytes": used_bytes,
        "quota_bytes": quota_bytes,
        "available_bytes": available_bytes,
        "hard_quota": hard_quota,
        "upload_quota": quota_bytes > 0,
        "quota_scope": quota_scope,
        "scope_used_bytes": used_bytes,
        "scope_available_bytes": available_bytes,
        "workspace_used_bytes": workspace_used_bytes,
        "quota_reason": (
            (
                "XFS project quota (user persistent data)"
                if quota_scope == "user-persistent"
                else "XFS project quota"
            )
            if hard_quota
            else (
                "User persistent-data quota is tracked but not enforced"
                if quota_scope == "user-persistent"
                else "Workspace quota is tracked but not enforced"
            )
        ),
    }
    pool = await asyncio.to_thread(_workspace_pool, root)
    if pool is not None:
        result["pool"] = pool
    return result


def _verify_terminal_headers(headers) -> None:
    expected = os.environ.get("OPEN_TERMINAL_API_KEY", "")
    if not expected:
        return
    scheme, _, supplied = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


def _verify_harness_headers(headers) -> None:
    expected = os.environ.get("AGENT_HARNESS_DSH_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Shared DSH authentication is not configured",
        )
    scheme, _, supplied = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


def _verify_terminal_key(request: Request) -> None:
    if not HAS_TERMINAL:
        raise HTTPException(status_code=404, detail="Terminal is not hosted here")
    _verify_terminal_headers(request.headers)


def _decode_base64url(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(f"{value}{padding}")
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid executor capability",
        ) from exc


def _executor_claims(headers) -> dict[str, object]:
    if not HAS_TERMINAL:
        raise HTTPException(status_code=404, detail="Executor is not hosted here")
    route_key = os.environ.get("OPEN_TERMINAL_API_KEY", "")
    scheme, _, token = headers.get("authorization", "").partition(" ")
    if not route_key or scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing executor capability",
        )
    encoded, separator, supplied_signature = token.partition(".")
    if not separator or not encoded or not supplied_signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid executor capability",
        )
    expected = hmac.new(
        route_key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    supplied = _decode_base64url(supplied_signature)
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid executor capability",
        )
    try:
        claims = json.loads(_decode_base64url(encoded))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid executor capability",
        ) from exc
    now = int(time.time())
    if (
        not isinstance(claims, dict)
        or claims.get("v") != 1
        or not isinstance(claims.get("run"), str)
        or not isinstance(claims.get("session"), str)
        or not isinstance(claims.get("cwd"), str)
        or not isinstance(claims.get("exp"), int)
        or not isinstance(claims.get("persistent_terminal", False), bool)
        or not isinstance(claims.get("sandbox_mode", "workspace-write"), str)
        or claims.get("sandbox_mode", "workspace-write") not in {
            "read-only", "workspace-write", "danger-full-access"
        }
        or claims["exp"] < now
        or claims["exp"] > now + 300
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expired or invalid executor capability",
        )
    root = _workspace_root()
    cwd = Path(claims["cwd"]).resolve(strict=False)
    try:
        cwd.relative_to(root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Executor workspace escapes its private root",
        ) from exc
    cwd.mkdir(mode=0o700, parents=True, exist_ok=True)
    claims["cwd"] = str(cwd)
    claims["persistent_terminal"] = claims.get("persistent_terminal", False)
    claims["sandbox_mode"] = claims.get("sandbox_mode", "workspace-write")
    return claims


def _executor_fs_error(code: str, message: str, status_code: int = 400) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
    )


def _executor_path(
    claims: dict[str, object],
    value: object,
    *,
    cwd: object | None = None,
    follow_final: bool = True,
    read_bundled_skills: bool = False,
    read_history: bool = False,
) -> Path:
    root = Path(str(claims["cwd"])).resolve(strict=True)
    allowed_roots = [root]
    if claims.get("sandbox_mode") == "danger-full-access":
        allowed_roots = [_workspace_root().parent, Path("/tmp")]
    base = root
    if cwd is not None and cwd != "":
        if not isinstance(cwd, (str, os.PathLike)):
            _executor_fs_error("FS_SANDBOX_DENIED", "cwd must be a path", 400)
        requested_cwd = Path(str(cwd))
        base = _resolve_imported_workspace_path(root, (
            requested_cwd
            if requested_cwd.is_absolute()
            else root / requested_cwd
        )).resolve(strict=False)
        if not any(base.is_relative_to(allowed) for allowed in allowed_roots) and not (
            read_bundled_skills and base.is_relative_to(BUNDLED_SKILLS_ROOT)
        ):
            _executor_fs_error("FS_SANDBOX_DENIED", "cwd escapes the executor workspace", 403)
    if not isinstance(value, (str, os.PathLike)):
        _executor_fs_error("FS_NOT_FOUND", "file path must be text")
    path = Path(str(value or ""))
    if not str(path) or "\x00" in str(path):
        _executor_fs_error("FS_NOT_FOUND", "file path must be non-empty")
    original = path if path.is_absolute() else base / path
    candidate = _resolve_imported_workspace_path(root, original)
    if read_history and candidate == original:
        aliases = claims.get("file_aliases")
        alias = aliases.get(str(original)) if isinstance(aliases, dict) else None
        if isinstance(alias, str):
            historical = Path(alias)
            if (historical.is_relative_to(_workspace_root()) and historical.resolve() == historical
                    and historical.is_file()):
                return historical
    if follow_final:
        resolved = candidate.resolve(strict=False)
    else:
        resolved = candidate.parent.resolve(strict=False) / candidate.name
    if not any(resolved.is_relative_to(allowed) for allowed in allowed_roots) and not (
        read_bundled_skills and resolved.is_relative_to(BUNDLED_SKILLS_ROOT)
    ):
        _executor_fs_error("FS_SANDBOX_DENIED", "path escapes the executor workspace", 403)
    return resolved


def _executor_version(info: os.stat_result) -> str:
    identity = ":".join(
        str(value)
        for value in (
            info.st_dev,
            info.st_ino,
            info.st_mode,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    )
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


@lru_cache(maxsize=512)
def _executor_attachment_digest(path: str, version: str) -> str | None:
    """Hash an unchanged retained upload without retaining its content in memory."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if (not stat_module.S_ISREG(info.st_mode) or info.st_size > MAX_UPLOAD_BYTES
                    or _executor_version(info) != version):
                return None
            digest = hashlib.sha256()
            size = 0
            while chunk := source.read(UPLOAD_CHUNK_BYTES):
                size += len(chunk)
                if size > info.st_size:
                    return None
                digest.update(chunk)
            if size != info.st_size or _executor_version(os.fstat(source.fileno())) != version:
                return None
            return "sha256:" + digest.hexdigest()
    except OSError:
        return None


def _executor_verified_attachments(claims: dict[str, object], values: object) -> list[dict]:
    """Publish only committed bytes matching the immutable native file reference."""
    if not isinstance(values, list) or len(values) > 64:
        _executor_fs_error("FS_IO_ERROR", "Invalid attachment batch")
    verified = []
    for value in values:
        if not isinstance(value, dict):
            _executor_fs_error("FS_IO_ERROR", "Invalid attachment reference")
        attachment_id, name, size = (value.get(key) for key in ("attachmentId", "name", "bytes"))
        if (not isinstance(attachment_id, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", attachment_id) is None
                or not isinstance(name, str) or not name or len(name) > 255
                or any(character in name for character in ("/", "\\", "\x00"))
                or isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_UPLOAD_BYTES):
            _executor_fs_error("FS_IO_ERROR", "Invalid attachment reference")
        path = _executor_path(claims, value.get("path"), read_history=True)
        try:
            info = path.stat()
            version = _executor_version(info)
            # Rapid equal-size writes can share an inode timestamp on coarse clocks.
            # Cache only revisions older than that clock's conservative uncertainty window.
            digest_for_revision = (
                _executor_attachment_digest
                if max(info.st_mtime_ns, info.st_ctime_ns) < time.time_ns() - 2_000_000_000
                else _executor_attachment_digest.__wrapped__
            )
            if (not stat_module.S_ISREG(info.st_mode) or info.st_size != size
                    or digest_for_revision(str(path), version) != attachment_id
                    or _executor_version(path.stat()) != version):
                continue
        except OSError:
            continue
        root = Path(str(claims["cwd"])).resolve(strict=True)
        verified.append({"attachmentId": attachment_id, "name": name, "bytes": size,
                         "path": str(path), "root": str(root if path.is_relative_to(root) else path.parent)})
    return verified


def _executor_file_type(mode: int, *, include_symlink: bool = False) -> str:
    if include_symlink and stat_module.S_ISLNK(mode):
        return "symlink"
    if stat_module.S_ISREG(mode):
        return "file"
    if stat_module.S_ISDIR(mode):
        return "directory"
    return "other"


def _executor_info(path: Path, *, follow: bool = True) -> dict[str, object] | None:
    try:
        info = path.stat() if follow else path.lstat()
    except FileNotFoundError:
        return None
    except PermissionError as exc:
        _executor_fs_error("FS_PERMISSION_DENIED", str(exc), 403)
    return {
        "version": _executor_version(info),
        "type": _executor_file_type(info.st_mode, include_symlink=not follow),
        **({"size": info.st_size} if stat_module.S_ISREG(info.st_mode) else {}),
    }


def _not_text_message(path: Path) -> str:
    """Tell the model the file is binary and how to read it instead."""
    return (
        f'file is not UTF-8 text: "{path}". For PDF, Office or image files, use the '
        "matching document skill or a terminal command instead of read"
    )


def _executor_read_text(path: Path) -> str:
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        _executor_fs_error("FS_NOT_FOUND", f'file not found: "{path}"', 404)
    except PermissionError as exc:
        _executor_fs_error("FS_PERMISSION_DENIED", str(exc), 403)
    if b"\x00" in content:
        _executor_fs_error("FS_NOT_TEXT", _not_text_message(path), 415)
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        _executor_fs_error("FS_NOT_TEXT", _not_text_message(path), 415)


def _executor_open_text_stream(claims: dict[str, object], target: object) -> tuple[BinaryIO, os.stat_result]:
    """Open an authorized regular inode without following replacement symlinks."""
    path = _executor_path(claims, target, read_bundled_skills=True, read_history=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open("/", flags)
    try:
        parts = path.parts[1:]
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(parts[-1] if parts else ".",
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
        try:
            info = os.fstat(descriptor)
            if not stat_module.S_ISREG(info.st_mode):
                _executor_fs_error("FS_NOT_REGULAR_FILE", "Text stream requires a regular file")
            return os.fdopen(descriptor, "rb"), info
        except BaseException:
            os.close(descriptor)
            raise
    except FileNotFoundError:
        _executor_fs_error("FS_NOT_FOUND", "File not found", 404)
    except PermissionError:
        _executor_fs_error("FS_PERMISSION_DENIED", "File could not be read", 403)
    except OSError:
        _executor_fs_error("FS_IO_ERROR", "File changed while opening the text stream")
    finally:
        os.close(directory)


class _ExecutorTextStreamResponse(FileResponse):
    """Keep the authorized descriptor until the response ends or disconnects."""
    def __init__(self, stream: BinaryIO, info: os.stat_result):
        self.stream = stream
        super().__init__(f"/proc/self/fd/{stream.fileno()}", stat_result=info,
            media_type="application/octet-stream", headers={"Cache-Control": "private, no-store"})

    async def __call__(self, scope, receive, send):
        scope = {**scope, "extensions": {key: value for key, value in scope.get("extensions", {}).items()
            if key != "http.response.pathsend"}}
        try:
            if tuple(map(int, scope.get("asgi", {}).get("spec_version", "2.0").split("."))) >= (2, 4):
                await super().__call__(scope, receive, send)
            else:
                response = asyncio.create_task(super().__call__(scope, receive, send))
                disconnected = asyncio.create_task(StreamingResponse.listen_for_disconnect(self, receive))
                tasks = {response, disconnected}
                try:
                    completed, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in completed:
                        await task
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.stream.close()


def _executor_atomic_write(path: Path, content: str, *, create_only: bool) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.parent / f".{path.name}.{uuid.uuid4().hex}.wangh"
    try:
        with temporary.open("x", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if create_only:
            try:
                os.link(temporary, path)
            except FileExistsError:
                _executor_fs_error(
                    "FS_NOT_OBSERVED",
                    f'cannot overwrite existing "{path}" without reading it first',
                    409,
                )
        else:
            os.replace(temporary, path)
    except OSError as exc:
        if exc.errno in {errno.EDQUOT, errno.ENOSPC}:
            _executor_fs_error("FS_IO_ERROR", "Executor workspace quota exceeded", 413)
        raise
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _executor_file_mutation_lock(path: Path) -> Iterator[None]:
    # All worker threads share the canonical target's check/read/write section.
    with _executor_file_lock_guard:
        lock, users = _executor_file_locks.get(path, (threading.Lock(), 0))
        _executor_file_locks[path] = (lock, users + 1)
    try:
        with lock:
            yield
    finally:
        with _executor_file_lock_guard:
            remaining = _executor_file_locks[path][1] - 1
            if remaining:
                _executor_file_locks[path] = (lock, remaining)
            else:
                del _executor_file_locks[path]


def _executor_fs_operation(
    claims: dict[str, object], body: dict[str, object]
) -> dict[str, object]:
    action = body.get("action")
    if action == "verifyAttachments":
        return {"attachment_paths": _executor_verified_attachments(claims, body.get("files"))}
    if action == "spillText":
        content = body.get("content")
        owner = body.get("ownerSessionId")
        suggested = body.get("suggestedName")
        if not isinstance(content, str) or not isinstance(owner, str) or not owner:
            _executor_fs_error("FS_IO_ERROR", "Invalid spill content or session")
        name = Path(str(suggested or "output.txt")).name
        if not name or name in {".", ".."} or "\x00" in name:
            _executor_fs_error("FS_IO_ERROR", "Invalid spill filename")
        # Session IDs are opaque strings, including named child sessions.
        directory = f"session-{quote(owner, safe='')}"
        path = _executor_path(claims, f".wangh-runtime/spill/{directory}/{uuid.uuid4().hex}-{name}")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as output:
            output.write(content)
        return {"path": str(path), "bytes": len(content.encode("utf-8"))}
    if action == "resolve":
        path = _executor_path(claims, body.get("path"), cwd=body.get("cwd"), read_bundled_skills=True, read_history=True)
        aliases = claims.get("file_aliases")
        if isinstance(aliases, dict) and not path.is_relative_to(Path(str(claims["cwd"]))):
            original = next((source for source, destination in aliases.items() if destination == str(path)), None)
            if original is not None:
                # Keep the signed alias when the destination remains outside
                # the main root, so follow-up reads can request the same grant.
                return {"targetKey": original, "displayPath": original}
        return {"targetKey": str(path), "displayPath": str(path)}
    if action == "lstat":
        path = _executor_path(
            claims, body.get("path"), cwd=body.get("cwd"), follow_final=False, read_bundled_skills=True, read_history=True,
        )
        return {"info": _executor_info(path, follow=False)}

    file_read = action in {"stat", "readText", "readBytes", "readByteRange"}
    path = _executor_path(
        claims, body.get("target"), read_bundled_skills=file_read or action == "listDir", read_history=file_read,
    )
    if action == "stat":
        return {"info": _executor_info(path)}
    if action == "readText":
        return {"content": _executor_read_text(path)}
    if action == "readByteRange":
        window = body.get("range")
        if not isinstance(window, dict):
            _executor_fs_error("FS_IO_ERROR", "Byte range is required")
        offset, length = window.get("offset"), window.get("length")
        if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
                or isinstance(length, bool) or not isinstance(length, int) or not 1 <= length <= 8 * 1024 * 1024):
            _executor_fs_error("FS_IO_ERROR", "Invalid byte range")
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            if not stat_module.S_ISREG(os.fstat(descriptor).st_mode):
                os.close(descriptor)
                _executor_fs_error("FS_IO_ERROR", "Byte range requires a regular file")
            with os.fdopen(descriptor, "rb") as source:
                source.seek(offset)
                content = source.read(length)
        except FileNotFoundError:
            _executor_fs_error("FS_NOT_FOUND", f'file not found: "{path}"', 404)
        return {"content": base64.b64encode(content).decode("ascii")}
    if action == "readBytes":
        try:
            maximum = int(body.get("maxBytes") or 0)
        except (TypeError, ValueError):
            maximum = 0
        if maximum <= 0:
            _executor_fs_error("FS_IO_ERROR", "maxBytes must be positive")
        try:
            info = path.stat()
            if info.st_size > maximum:
                _executor_fs_error("FS_TOO_LARGE", f'file exceeds {maximum} bytes', 413)
            content = path.read_bytes()
        except FileNotFoundError:
            _executor_fs_error("FS_NOT_FOUND", f'file not found: "{path}"', 404)
        if len(content) > maximum:
            _executor_fs_error("FS_TOO_LARGE", f'file exceeds {maximum} bytes', 413)
        return {"content": base64.b64encode(content).decode("ascii")}
    if action == "listDir":
        if not path.is_dir():
            _executor_fs_error("FS_NOT_DIRECTORY", f'not a directory: "{path}"', 404)
        entries: list[dict[str, object]] = []
        for child in sorted(path.iterdir(), key=lambda item: item.name):
            try:
                resolved = _executor_path(claims, child, read_bundled_skills=True)
            except HTTPException:
                continue
            info = _executor_info(resolved)
            if info is None:
                continue
            entries.append(
                {
                    "name": child.name,
                    "type": info["type"],
                    "target": {
                        "targetKey": str(resolved),
                        "displayPath": str(resolved),
                    },
                    "version": info["version"],
                    **({"size": info["size"]} if "size" in info else {}),
                }
            )
        return {"entries": entries}
    if action in ("writeText", "editText"):
        if claims.get("sandbox_mode") == "read-only":
            _executor_fs_error(
                "FS_SANDBOX_DENIED", "file access denied under read-only mode", 403
            )
        if path.is_relative_to(BUNDLED_SKILLS_ROOT):
            _executor_fs_error(
                "FS_SANDBOX_DENIED", "bundled skill resources are read-only", 403
            )
        with _executor_file_mutation_lock(path):
            return _executor_text_mutation(path, body)
    _executor_fs_error("FS_IO_ERROR", "Unknown executor filesystem action")


def _executor_text_mutation(path: Path, body: dict[str, object]) -> dict[str, object]:
    action = body.get("action")
    if action == "writeText":
        content = body.get("content")
        if not isinstance(content, str):
            _executor_fs_error("FS_IO_ERROR", "write content must be text")
        before_info = _executor_info(path)
        if before_info is not None and before_info["type"] != "file":
            _executor_fs_error("FS_NOT_REGULAR_FILE", f'not a regular file: "{path}"')
        expected = body.get("expected")
        create_only = isinstance(expected, dict) and expected.get("kind") == "createIfAbsent"
        if create_only and before_info is not None:
            _executor_fs_error(
                "FS_NOT_OBSERVED",
                f'cannot overwrite existing "{path}" without reading it first',
                409,
            )
        if isinstance(expected, dict) and expected.get("kind") == "replaceIfVersion":
            if before_info is None or before_info["version"] != expected.get("version"):
                _executor_fs_error("FS_STALE_VERSION", f'file changed: "{path}"', 409)
        before = None
        if before_info is not None and int(before_info.get("size") or 0) < 10 * 1024 * 1024:
            try:
                before = _executor_read_text(path).replace("\r\n", "\n").replace("\r", "\n")
            except HTTPException:
                before = None
        _executor_atomic_write(path, content, create_only=create_only)
        after_info = _executor_info(path)
        return {
            "operation": "update" if before_info is not None else "create",
            "version": after_info["version"] if after_info else "missing-after-write",
            "before": before,
            "after": content.replace("\r\n", "\n").replace("\r", "\n"),
        }
    if action == "editText":
        before_info = _executor_info(path)
        if before_info is None:
            _executor_fs_error("FS_STALE_VERSION", f'file changed: "{path}"', 409)
        if before_info["type"] != "file":
            _executor_fs_error("FS_NOT_REGULAR_FILE", f'not a regular file: "{path}"')
        expected = body.get("expected")
        if isinstance(expected, dict) and before_info["version"] != expected.get("version"):
            _executor_fs_error("FS_STALE_VERSION", f'file changed: "{path}"', 409)
        edit = body.get("edit")
        if not isinstance(edit, dict) or not isinstance(edit.get("oldString"), str):
            _executor_fs_error("FS_IO_ERROR", "invalid literal edit")
        old = edit["oldString"]
        new = edit.get("newString")
        if not old or not isinstance(new, str):
            _executor_fs_error("FS_IO_ERROR", "invalid literal edit")
        original_storage = _executor_read_text(path)
        line_ending = "\r\n" if "\r\n" in original_storage else "\n"
        original = original_storage.replace("\r\n", "\n").replace("\r", "\n")
        normalized_old = old.replace("\r\n", "\n").replace("\r", "\n")
        normalized_new = new.replace("\r\n", "\n").replace("\r", "\n")
        matches = original.count(normalized_old)
        if matches == 0:
            _executor_fs_error("FS_EDIT_NOT_FOUND", f'literal text not found in "{path}"', 409)
        if matches > 1 and edit.get("replaceAll") is not True:
            _executor_fs_error("FS_AMBIGUOUS_EDIT", f'literal text is not unique in "{path}"', 409)
        after = (
            original.replace(normalized_old, normalized_new)
            if edit.get("replaceAll") is True
            else original.replace(normalized_old, normalized_new, 1)
        )
        stored = after if line_ending == "\n" else after.replace("\n", "\r\n")
        _executor_atomic_write(path, stored, create_only=False)
        after_info = _executor_info(path)
        return {
            "version": after_info["version"] if after_info else "missing-after-write",
            "before": original,
            "after": after,
        }
    _executor_fs_error("FS_IO_ERROR", "Unknown executor filesystem action")


@app.post("/executor/v1/fs", response_model=None)
async def executor_filesystem(request: Request) -> dict[str, object] | Response:
    claims = _executor_claims(request.headers)
    try:
        body = await request.json()
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid executor request") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid executor request")
    if body.get("action") == "readText" and body.get("stream") is True:
        opening = asyncio.create_task(asyncio.to_thread(_executor_open_text_stream, claims, body.get("target")))
        try:
            stream, info = await asyncio.shield(opening)
        except asyncio.CancelledError:
            try:
                stream, _ = await opening
            except Exception as error:
                pass  # The cancelled caller no longer observes an open failure.
            else:
                stream.close()
            raise
        try:
            return _ExecutorTextStreamResponse(stream, info)
        except BaseException:
            stream.close()
            raise
    return await asyncio.to_thread(_executor_fs_operation, claims, body)


_SENSITIVE_ENV = re.compile(r"KEY|PASSWORD|SECRET|TOKEN", re.IGNORECASE)


class _ExecutorOutput:
    def __init__(self, max_bytes: int, spill_max_bytes: int | None, spill_path: Path):
        self.max_bytes = max(1, min(max_bytes, 16 * 1024 * 1024))
        self.spill_max_bytes = (
            max(1, min(spill_max_bytes, 256 * 1024 * 1024))
            if spill_max_bytes is not None
            else None
        )
        self.spill_path = spill_path
        self.data = bytearray()
        self.base_offset = 0
        self.total_bytes = 0
        self.spill_valid = self.spill_max_bytes is not None

    def append(self, chunk: bytes) -> None:
        if self.spill_valid:
            if self.total_bytes + len(chunk) <= int(self.spill_max_bytes or 0):
                self.spill_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with self.spill_path.open("ab") as handle:
                    handle.write(chunk)
            else:
                self.spill_valid = False
                self.spill_path.unlink(missing_ok=True)
        self.data.extend(chunk)
        self.total_bytes += len(chunk)
        overflow = len(self.data) - self.max_bytes
        if overflow > 0:
            del self.data[:overflow]
            self.base_offset += overflow

    def read_from(self, offset: int) -> dict[str, object]:
        lossy = offset < self.base_offset
        start = self.base_offset if lossy else min(offset, self.total_bytes)
        index = max(0, start - self.base_offset)
        return {
            "data": base64.b64encode(bytes(self.data[index:])).decode("ascii"),
            "start_offset": start,
            "next_offset": self.total_bytes,
            "lossy": lossy,
            **(
                {"spill_path": str(self.spill_path)}
                if self.spill_valid and self.spill_path.exists()
                else {}
            ),
        }


class _ExecutorProcess:
    def __init__(
        self,
        *,
        process_id: str,
        run_id: str,
        session_id: str,
        cwd: str,
        process: asyncio.subprocess.Process,
        stdout: _ExecutorOutput,
        stderr: _ExecutorOutput,
        grace_ms: int,
        control_reader: asyncio.StreamReader | None = None,
        control_writer: asyncio.StreamWriter | None = None,
        control_output: _ExecutorOutput | None = None,
    ):
        self.id = process_id
        self.run_id = run_id
        self.session_id = session_id
        self.cwd = cwd
        self.process = process
        self.stdout = stdout
        self.stderr = stderr
        self.grace_ms = grace_ms
        self.control_reader = control_reader
        self.control_writer = control_writer
        self.control_output = control_output
        self.control_offset = 0
        self.control_eof = False
        self.control_discard = False
        self.control_changed = asyncio.Event()
        self.control_lock = asyncio.Lock()
        self.finished_at: float | None = None
        self.termination_signal: str | None = None
        self.done = asyncio.create_task(self._wait())

    async def _pump(
        self, reader: asyncio.StreamReader | None, output: _ExecutorOutput
    ) -> None:
        if reader is None:
            return
        while chunk := await reader.read(64 * 1024):
            output.append(chunk)

    async def _wait(self) -> None:
        pumps = [
            asyncio.create_task(self._pump(self.process.stdout, self.stdout)),
            asyncio.create_task(self._pump(self.process.stderr, self.stderr)),
        ]
        control_pump = asyncio.create_task(self._pump_control()) if self.control_reader is not None else None
        # asyncio's wait() also waits for inherited pipe descriptors to close.
        # A background child can keep those descriptors open after the command
        # exits, so observe the root return code before reaping its session.
        while self.process.returncode is None:
            await asyncio.sleep(0.01)
        members = _session_members(self.process.pid)
        members.pop(self.process.pid, None)
        _signal_process_members(members, signal.SIGTERM)
        survivors = await _wait_process_members(
            members, max(0.001, self.grace_ms / 1000)
        )
        _signal_process_members(survivors, signal.SIGKILL)
        await _wait_process_members(survivors, max(0.001, self.grace_ms / 1000))
        try:
            await asyncio.wait_for(
                asyncio.gather(*pumps),
                timeout=max(0.001, self.grace_ms / 1000),
            )
        except asyncio.TimeoutError:
            for task in pumps:
                task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
        if control_pump is not None:
            await control_pump
        if self.control_writer is not None:
            self.control_writer.close()
            with suppress(ConnectionResetError):
                await self.control_writer.wait_closed()
        self.finished_at = time.monotonic()
        if self.process.returncode is not None and self.process.returncode < 0:
            try:
                self.termination_signal = signal.Signals(-self.process.returncode).name
            except ValueError:
                self.termination_signal = "SIGKILL"

    async def _pump_control(self) -> None:
        assert self.control_reader is not None and self.control_output is not None
        try:
            while chunk := await self.control_reader.read(64 * 1024):
                while self.control_output.total_bytes - self.control_offset + len(chunk) > self.control_output.max_bytes:
                    if self.control_discard:
                        self.control_eof = True
                        return
                    self.control_changed.clear()
                    await self.control_changed.wait()
                self.control_output.append(chunk)
        except ConnectionResetError:
            # A peer closing with unread input resets a Unix socket instead of
            # returning an empty read. Both mean the control endpoint ended.
            pass
        self.control_eof = True

    def read_control(self, offset: int) -> dict[str, object]:
        assert self.control_output is not None
        self.control_offset = max(self.control_offset, min(offset, self.control_output.total_bytes))
        self.control_changed.set()
        return {**self.control_output.read_from(offset), "eof": self.control_eof}

    async def write_control(self, data: bytes, close: bool) -> None:
        async with self.control_lock:
            if self.control_writer is None or self.control_writer.is_closing() or self.process.returncode is not None:
                raise HTTPException(status_code=409, detail="Executor process control pipe is closed")
            try:
                if close:
                    if not self.control_writer.can_write_eof():
                        raise HTTPException(status_code=409, detail="Executor process control pipe cannot close input")
                    self.control_writer.write_eof()
                else:
                    self.control_writer.write(data)
                await self.control_writer.drain()
            except (BrokenPipeError, ConnectionResetError) as error:
                raise HTTPException(status_code=409, detail="Executor process control pipe is closed") from error

    async def terminate(self) -> None:
        self.control_discard = True
        self.control_changed.set()
        if self.done.done():
            await self.done
            return
        if self.process.returncode is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(
                asyncio.shield(self.done), timeout=max(0.001, self.grace_ms / 1000)
            )
            return
        except asyncio.TimeoutError:
            pass
        if self.process.returncode is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await self.done

    def outcome(self) -> dict[str, object] | None:
        if not self.done.done() or self.process.returncode is None:
            return None
        return {
            "exit_code": self.process.returncode if self.process.returncode >= 0 else None,
            "signal": self.termination_signal,
        }


_executor_processes: dict[str, _ExecutorProcess] = {}
_EXECUTOR_PROCESS_RETENTION_SECONDS = 300


def _prune_executor_processes() -> None:
    now = time.monotonic()
    for process_id, managed in list(_executor_processes.items()):
        if managed.finished_at is not None and now - managed.finished_at > _EXECUTOR_PROCESS_RETENTION_SECONDS:
            _executor_processes.pop(process_id, None)


async def _shutdown_executor_processes() -> None:
    active = list(_executor_processes.values())
    _executor_processes.clear()
    if active:
        await asyncio.gather(
            *(managed.terminate() for managed in active), return_exceptions=True
        )


def _executor_process_for(claims: dict[str, object], process_id: str) -> _ExecutorProcess:
    _prune_executor_processes()
    managed = _executor_processes.get(process_id)
    if (
        managed is None
        or managed.run_id != claims["run"]
        or managed.session_id != claims["session"]
        or managed.cwd != claims["cwd"]
    ):
        raise HTTPException(status_code=404, detail="Executor process not found")
    return managed


def _executor_child_environment(explicit: object) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not _SENSITIVE_ENV.search(key) and not key.upper().startswith("DSH_")
    }
    if explicit is None:
        return environment
    if not isinstance(explicit, dict):
        raise HTTPException(status_code=400, detail="Executor environment is invalid")
    for key, value in explicit.items():
        if not isinstance(key, str) or not key or "\x00" in key or "=" in key:
            raise HTTPException(status_code=400, detail="Executor environment is invalid")
        if value is None:
            environment.pop(key, None)
        elif isinstance(value, str) and "\x00" not in value:
            environment[key] = value
        else:
            raise HTTPException(status_code=400, detail="Executor environment is invalid")
    return environment


def _executor_sandbox_argv(argv: list[str], claims: dict[str, object]) -> list[str]:
    if os.environ.get("OPEN_TERMINAL_WORKSPACE_TERMINAL", "false").lower() not in {"true", "1", "yes"}:
        return argv
    from open_terminal.utils.runner import workspace_terminal_command

    mode = str(claims.get("sandbox_mode", "workspace-write"))
    native_profile = [
        "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid",
        "--proc", "/proc", "--die-with-parent",
    ]
    restrictions = []
    if argv[0] in {"/usr/bin/bwrap", "bwrap"} and argv[1:10] == native_profile and "--" in argv:
        separator = argv.index("--")
        options = iter(argv[10:separator])
        writable = False
        for option in options:
            if option == "--bind":
                if next(options, None) is None or next(options, None) is None:
                    raise HTTPException(status_code=400, detail="Invalid executor sandbox bind")
                writable = True
            elif option == "--tmpfs" and next(options, None) == "/tmp":
                writable = True
            elif option in {"--unshare-net", "--unshare-ipc", "--unshare-uts", "--disable-userns"}:
                restrictions.append(option)
            else:
                raise HTTPException(status_code=400, detail="Unsupported executor sandbox option")
        # A legacy caller or an operation with a stricter native profile may
        # still request read-only through argv. Mount grants come from the token.
        if not writable:
            mode = "read-only"
        elif mode == "danger-full-access":
            mode = "workspace-write"
        argv = argv[separator + 1:]
        if not argv:
            raise HTTPException(status_code=400, detail="Executor sandbox command is missing")
    try:
        return workspace_terminal_command(
            argv, str(claims["cwd"]), str(_workspace_root()), mode,
            additional_restrictions=restrictions,
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error


def _executor_output_config(value: object, spill_path: Path) -> _ExecutorOutput:
    if isinstance(value, str) and value in {"pipe", "inherit"}:
        return _ExecutorOutput(1024 * 1024, None, spill_path)
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Executor stdio mode is invalid")
    try:
        maximum = int(value.get("maxBytes") or 0)
        spill = value.get("spill")
        spill_maximum = (
            int(spill.get("maxBytes") or 0) if isinstance(spill, dict) else None
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Executor stdio limit is invalid") from exc
    if maximum <= 0 or (spill_maximum is not None and spill_maximum <= 0):
        raise HTTPException(status_code=400, detail="Executor stdio limit is invalid")
    return _ExecutorOutput(maximum, spill_maximum, spill_path)


@app.post("/executor/v1/executable")
async def executor_resolve_executable(request: Request) -> dict[str, str]:
    claims = _executor_claims(request.headers)
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("command"), str):
        raise HTTPException(status_code=400, detail="Executable name is required")
    command = body["command"]
    if not command or "\x00" in command:
        raise HTTPException(status_code=400, detail="Executable name is invalid")
    environment = _executor_child_environment(body.get("env"))
    if "/" in command:
        candidate = _executor_path(claims, command)
        resolved = str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None
    else:
        resolved = shutil.which(command, path=environment.get("PATH"))
    if not resolved:
        raise HTTPException(status_code=404, detail=f"Executable not found: {command}")
    return {"path": resolved}


@app.post("/executor/v1/terminal-environment")
async def executor_terminal_environment(request: Request) -> dict[str, str]:
    _executor_claims(request.headers)
    shell = os.environ.get("SHELL") or shutil.which("bash") or "/bin/sh"
    return {"platform": "posix", "defaultShell": shell}


@app.post("/executor/v1/processes")
async def executor_spawn_process(request: Request) -> dict[str, object]:
    claims = _executor_claims(request.headers)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid executor process request")
    argv = body.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or len(argv) > 1024
        or any(not isinstance(value, str) or not value or "\x00" in value for value in argv)
    ):
        raise HTTPException(status_code=400, detail="Executor argv is invalid")
    try:
        grace_ms = int(body.get("graceMs") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Executor grace period is invalid") from exc
    if grace_ms <= 0 or grace_ms > 2_147_483_647:
        raise HTTPException(status_code=400, detail="Executor grace period is invalid")
    _prune_executor_processes()
    try:
        limit = max(1, int(os.environ.get("AGENT_EXECUTOR_MAX_PROCESSES", "8")))
    except ValueError:
        limit = 8
    active = sum(
        1 for managed in _executor_processes.values() if managed.process.returncode is None
    )
    if active >= limit:
        raise HTTPException(status_code=429, detail="Executor process limit reached")
    cwd = _executor_path(claims, body.get("cwd") or claims["cwd"])
    if not cwd.is_dir():
        raise HTTPException(status_code=404, detail="Executor cwd was not found")
    argv = _executor_sandbox_argv(argv, claims)
    environment = _executor_child_environment(body.get("env"))
    stdio = body.get("stdio")
    if not isinstance(stdio, dict):
        raise HTTPException(status_code=400, detail="Executor stdio is invalid")
    stdin_mode = stdio.get("stdin")
    if not (isinstance(stdin_mode, str) and stdin_mode in {"ignore", "pipe"}) and not (
        isinstance(stdin_mode, dict) and isinstance(stdin_mode.get("data"), str)
    ):
        raise HTTPException(status_code=400, detail="Executor stdin mode is invalid")
    process_id = uuid.uuid4().hex
    spill_root = Path(str(claims["cwd"])) / ".wangh-runtime" / "processes" / process_id
    stdout = _executor_output_config(stdio.get("stdout"), spill_root / "stdout.log")
    stderr = _executor_output_config(stdio.get("stderr"), spill_root / "stderr.log")
    control_mode = stdio.get("control")
    if control_mode is not None and control_mode != "pipe":
        raise HTTPException(status_code=400, detail="Executor control mode is invalid")
    if any(key.upper() == "DSH_SUBPROCESS_CONTROL" for key in environment):
        raise HTTPException(status_code=400, detail="DSH_SUBPROCESS_CONTROL is reserved for subprocess control-channel setup")
    control_parent = control_child = None
    spawn_control = {}
    if control_mode == "pipe":
        control_parent, control_child = socket.socketpair()
        environment["DSH_SUBPROCESS_CONTROL"] = "pipe"

        def setup_control() -> None:
            assert control_child is not None
            os.dup2(control_child.fileno(), 7)
            os.set_inheritable(7, True)
            if control_child.fileno() != 7:
                os.close(control_child.fileno())

        spawn_control = {"preexec_fn": setup_control, "pass_fds": tuple(sorted({control_child.fileno(), 7}))}
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=environment,
            stdin=(asyncio.subprocess.DEVNULL if stdin_mode == "ignore" else asyncio.subprocess.PIPE),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            **spawn_control,
        )
    except (FileNotFoundError, PermissionError, OSError, subprocess.SubprocessError) as exc:
        if control_parent is not None:
            control_parent.close()
        raise HTTPException(status_code=400, detail=f"Executor spawn failed: {exc}") from exc
    finally:
        if control_child is not None:
            control_child.close()
    control_reader = control_writer = None
    if control_parent is not None:
        control_parent.setblocking(False)
        control_reader, control_writer = await asyncio.open_connection(sock=control_parent)
    managed = _ExecutorProcess(
        process_id=process_id,
        run_id=str(claims["run"]),
        session_id=str(claims["session"]),
        cwd=str(claims["cwd"]),
        process=process,
        stdout=stdout,
        stderr=stderr,
        grace_ms=grace_ms,
        control_reader=control_reader,
        control_writer=control_writer,
        control_output=_ExecutorOutput(16 * 1024 * 1024, None, spill_root / "control.log") if control_reader is not None else None,
    )
    _executor_processes[process_id] = managed
    if isinstance(stdin_mode, dict):
        assert process.stdin is not None
        process.stdin.write(stdin_mode["data"].encode("utf-8"))
        await process.stdin.drain()
        process.stdin.close()
    return {"id": process_id, "pid": process.pid}


@app.post("/executor/v1/processes/{process_id}/poll")
async def executor_poll_process(
    request: Request, process_id: str
) -> dict[str, object]:
    claims = _executor_claims(request.headers)
    managed = _executor_process_for(claims, process_id)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid process poll")
    try:
        stdout_offset = max(0, int(body.get("stdoutOffset") or 0))
        stderr_offset = max(0, int(body.get("stderrOffset") or 0))
        control_offset = max(0, int(body.get("controlOffset") or 0))
        wait_ms = min(1000, max(0, int(body.get("waitMs") or 0)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid process output offset") from exc
    if wait_ms and managed.outcome() is None:
        try:
            await asyncio.wait_for(
                asyncio.shield(managed.done), timeout=wait_ms / 1000
            )
        except asyncio.TimeoutError:
            pass
    return {
        "stdout": managed.stdout.read_from(stdout_offset),
        "stderr": managed.stderr.read_from(stderr_offset),
        "outcome": managed.outcome(),
        **({"control": managed.read_control(control_offset)} if managed.control_output is not None else {}),
    }


@app.post("/executor/v1/processes/{process_id}/input")
async def executor_process_input(
    request: Request, process_id: str
) -> dict[str, bool]:
    claims = _executor_claims(request.headers)
    managed = _executor_process_for(claims, process_id)
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("data"), str):
        raise HTTPException(status_code=400, detail="Invalid process input")
    if body.get("channel") == "control":
        try:
            data = base64.b64decode(body["data"], validate=True)
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Invalid process control input") from error
        await managed.write_control(data, body.get("close") is True)
        return {"status": True}
    if body.get("channel") not in {None, "stdin"}:
        raise HTTPException(status_code=400, detail="Invalid process input channel")
    if managed.process.stdin is None or managed.process.returncode is not None:
        raise HTTPException(status_code=409, detail="Executor process stdin is closed")
    if body.get("close") is True:
        managed.process.stdin.close()
    else:
        managed.process.stdin.write(body["data"].encode("utf-8"))
        await managed.process.stdin.drain()
    return {"status": True}


@app.delete("/executor/v1/processes/{process_id}")
async def executor_terminate_process(
    request: Request, process_id: str
) -> dict[str, bool]:
    claims = _executor_claims(request.headers)
    managed = _executor_process_for(claims, process_id)
    await managed.terminate()
    return {"status": True}


def _proc_stat(process_id: int) -> tuple[int, int, str, str] | None:
    """Return process group, session, state, and start identity on Linux."""

    try:
        value = Path(f"/proc/{process_id}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError):
        return None
    close = value.rfind(")")
    if close < 0:
        return None
    fields = value[close + 2 :].split()
    if len(fields) < 20:
        return None
    try:
        return int(fields[2]), int(fields[3]), fields[0], fields[19]
    except (TypeError, ValueError):
        return None


def _process_identity_alive(process_id: int, started: str) -> bool:
    info = _proc_stat(process_id)
    return info is not None and info[3] == started and info[2] not in {"Z", "X", "x"}


def _session_members(session_id: int) -> dict[int, str]:
    members: dict[int, str] = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return members
    for entry in entries:
        if not entry.isdigit():
            continue
        process_id = int(entry)
        info = _proc_stat(process_id)
        if info is None or info[1] != session_id or info[2] in {"Z", "X", "x"}:
            continue
        members[process_id] = info[3]
    return members


def _signal_process_members(
    members: dict[int, str], requested: signal.Signals
) -> None:
    for process_id, started in members.items():
        if not _process_identity_alive(process_id, started):
            continue
        with suppress(ProcessLookupError, PermissionError):
            os.kill(process_id, requested)


async def _wait_process_members(
    members: dict[int, str], timeout_seconds: float
) -> dict[int, str]:
    until = time.monotonic() + timeout_seconds
    survivors = members
    while survivors and time.monotonic() < until:
        await asyncio.sleep(min(0.025, max(0.001, until - time.monotonic())))
        survivors = {
            process_id: started
            for process_id, started in survivors.items()
            if _process_identity_alive(process_id, started)
        }
    return survivors


def _process_group_waits_on_stdin(process_group_id: int) -> bool:
    """Conservatively detect a Linux foreground group blocked in read(0)."""

    read_syscall = 63 if os.uname().machine in {"aarch64", "arm64"} else 0
    try:
        entries = os.listdir("/proc")
    except OSError:
        return False
    for entry in entries:
        if not entry.isdigit():
            continue
        process_id = int(entry)
        info = _proc_stat(process_id)
        if info is None or info[0] != process_group_id:
            continue
        try:
            tasks = os.listdir(f"/proc/{process_id}/task")
        except OSError:
            continue
        for task_id in tasks:
            try:
                fields = Path(
                    f"/proc/{process_id}/task/{task_id}/syscall"
                ).read_text(encoding="ascii").split()
                if len(fields) >= 2 and int(fields[0]) == read_syscall and int(
                    fields[1], 0
                ) == 0:
                    return True
            except (FileNotFoundError, PermissionError, OSError, ValueError):
                continue
    return False


class _ExecutorTerminal:
    def __init__(
        self,
        *,
        terminal_id: str,
        run_id: str,
        session_id: str,
        cwd: str,
        persistent_terminal: bool,
        process: asyncio.subprocess.Process,
        master_fd: int,
        output: _ExecutorOutput,
        grace_ms: int,
    ):
        self.id = terminal_id
        self.run_id = run_id
        self.session_id = session_id
        self.cwd = cwd
        self.persistent_terminal = persistent_terminal
        self.process = process
        self.master_fd = master_fd
        self.output = output
        self.grace_ms = grace_ms
        self.finished_at: float | None = None
        self.termination_signal: str | None = None
        self.output_ended = False
        self.closing = False
        self.changed = asyncio.Event()
        self.operation_lock = asyncio.Lock()
        self.cleanup: asyncio.Task[None] | None = None
        self.root_started = (_proc_stat(process.pid) or (0, 0, "", ""))[3]
        self.activity_revision = 0
        self.activity_input_revision = 0
        self.activity_key = None
        os.set_blocking(master_fd, False)
        asyncio.get_running_loop().add_reader(master_fd, self._read_ready)
        self.done = asyncio.create_task(self._wait())

    def _finish_output(self) -> None:
        if self.output_ended:
            return
        self.output_ended = True
        with suppress(Exception):
            asyncio.get_running_loop().remove_reader(self.master_fd)
        with suppress(OSError):
            os.close(self.master_fd)
        self.changed.set()

    def _read_ready(self) -> None:
        if self.output_ended:
            return
        while True:
            try:
                chunk = os.read(self.master_fd, 64 * 1024)
            except BlockingIOError:
                break
            except OSError as error:
                if error.errno == errno.EIO:
                    self._finish_output()
                    return
                self._finish_output()
                return
            if not chunk:
                self._finish_output()
                return
            self.output.append(chunk)
            self.changed.set()

    async def _wait(self) -> None:
        await self.process.wait()
        self._read_ready()
        if not self.output_ended:
            await asyncio.sleep(0)
            self._read_ready()
        self._finish_output()
        self.finished_at = time.monotonic()
        if self.process.returncode is not None and self.process.returncode < 0:
            try:
                self.termination_signal = signal.Signals(-self.process.returncode).name
            except ValueError:
                self.termination_signal = "SIGKILL"
        self.changed.set()

    def outcome(self) -> dict[str, object] | None:
        if not self.done.done() or self.process.returncode is None:
            return None
        return {
            "exit_code": self.process.returncode if self.process.returncode >= 0 else None,
            "signal": self.termination_signal,
        }

    async def wait_for_change(self, offset: int, wait_ms: int) -> None:
        if self.output.total_bytes > offset or self.outcome() is not None or not wait_ms:
            return
        self.changed.clear()
        if self.output.total_bytes > offset or self.outcome() is not None:
            return
        try:
            await asyncio.wait_for(self.changed.wait(), timeout=wait_ms / 1000)
        except asyncio.TimeoutError:
            pass

    async def write(self, data: str) -> None:
        encoded = data.encode("utf-8")
        async with self.operation_lock:
            if self.closing or self.process.returncode is not None or self.output_ended:
                raise HTTPException(status_code=409, detail="Executor terminal is closed")
            self.activity_input_revision += 1
            view = memoryview(encoded)
            while view:
                try:
                    written = os.write(self.master_fd, view)
                    view = view[written:]
                except BlockingIOError:
                    ready = asyncio.get_running_loop().create_future()
                    asyncio.get_running_loop().add_writer(
                        self.master_fd,
                        lambda: ready.done() or ready.set_result(None),
                    )
                    try:
                        await ready
                    finally:
                        asyncio.get_running_loop().remove_writer(self.master_fd)
                except OSError as error:
                    raise HTTPException(
                        status_code=409, detail="Executor terminal is closed"
                    ) from error

    async def resize(self, cols: int, rows: int) -> None:
        async with self.operation_lock:
            if self.closing or self.process.returncode is not None or self.output_ended:
                raise HTTPException(status_code=409, detail="Executor terminal is closed")
            fcntl.ioctl(
                self.master_fd, termios.TIOCSWINSZ,
                struct.pack("HHHH", rows, cols, 0, 0),
            )

    async def inspect_activity(self) -> dict[str, object]:
        async with self.operation_lock:
            members = await asyncio.to_thread(_session_members, self.process.pid)
            state = "busy" if any(pid != self.process.pid for pid in members) else "unknown"
            if self.cleanup is not None and self.cleanup.done() and not self.cleanup.cancelled() and self.cleanup.exception() is None:
                state = "idle"
            elif self.process.pid in members and not self.output_ended:
                try:
                    foreground = os.tcgetpgrp(self.master_fd)
                    if foreground > 0 and foreground != self.process.pid:
                        state = "busy"
                except OSError:
                    pass
            # Like subprocess-local, output silence never proves that a live
            # shell is idle. This remote provider has no shell prompt hook.
            key = (state, self.activity_input_revision, tuple(sorted(members.items())))
            if key != self.activity_key:
                self.activity_key = key
                self.activity_revision += 1
            return {"state": state, "revision": self.activity_revision}

    async def inspect_foreground(self) -> dict[str, object] | None:
        async with self.operation_lock:
            if self.closing or self.process.returncode is not None or self.output_ended:
                return None
            try:
                process_group_id = os.tcgetpgrp(self.master_fd)
            except OSError:
                return None
            if process_group_id <= 0:
                return None
            return {
                "process_group_id": process_group_id,
                "input_waiting": await asyncio.to_thread(
                    _process_group_waits_on_stdin, process_group_id
                ),
            }

    async def signal_foreground(self, signal_name: str) -> int:
        signals = {
            "SIGINT": signal.SIGINT,
            "SIGTERM": signal.SIGTERM,
            "SIGKILL": signal.SIGKILL,
            "SIGTSTP": signal.SIGTSTP,
            "SIGHUP": signal.SIGHUP,
        }
        requested = signals.get(signal_name)
        if requested is None:
            raise HTTPException(status_code=400, detail="Executor terminal signal is invalid")
        async with self.operation_lock:
            if self.closing or self.process.returncode is not None or self.output_ended:
                raise HTTPException(status_code=409, detail="Executor terminal is closed")
            try:
                process_group_id = os.tcgetpgrp(self.master_fd)
            except OSError as error:
                raise HTTPException(
                    status_code=409,
                    detail="Executor terminal foreground process is unavailable",
                ) from error
            if signal_name == "SIGKILL" and process_group_id == self.process.pid:
                raise HTTPException(
                    status_code=409,
                    detail="Refusing to SIGKILL the terminal shell",
                )
            self.activity_input_revision += 1
            try:
                os.killpg(process_group_id, requested)
            except ProcessLookupError as error:
                raise HTTPException(
                    status_code=409,
                    detail="Executor terminal foreground process is unavailable",
                ) from error
            return process_group_id

    async def _wait_members(
        self, members: dict[int, str], timeout_seconds: float
    ) -> dict[int, str]:
        until = time.monotonic() + timeout_seconds
        survivors = members
        while survivors and time.monotonic() < until:
            await asyncio.sleep(min(0.025, max(0.001, until - time.monotonic())))
            survivors = {
                process_id: started
                for process_id, started in survivors.items()
                if _process_identity_alive(process_id, started)
            }
        return survivors

    @staticmethod
    def _signal_members(members: dict[int, str], requested: signal.Signals) -> None:
        for process_id, started in members.items():
            if not _process_identity_alive(process_id, started):
                continue
            with suppress(ProcessLookupError, PermissionError):
                os.kill(process_id, requested)

    async def _terminate(self) -> None:
        self.closing = True
        async with self.operation_lock:
            members = _session_members(self.process.pid)
            if self.root_started and _process_identity_alive(
                self.process.pid, self.root_started
            ):
                members[self.process.pid] = self.root_started
            self._signal_members(members, signal.SIGTERM)
        survivors = await self._wait_members(members, self.grace_ms / 1000)
        self._signal_members(survivors, signal.SIGKILL)
        survivors = await self._wait_members(survivors, self.grace_ms / 1000)
        if survivors:
            raise RuntimeError(
                "Executor terminal cleanup failed; surviving pids: "
                + ", ".join(str(value) for value in sorted(survivors))
            )
        await self.done

    async def terminate(self) -> None:
        if self.cleanup is None:
            self.cleanup = asyncio.create_task(self._terminate())
        await self.cleanup


_executor_terminals: dict[str, _ExecutorTerminal] = {}
_EXECUTOR_TERMINAL_RETENTION_SECONDS = 300


def _prune_executor_terminals() -> None:
    now = time.monotonic()
    for terminal_id, managed in list(_executor_terminals.items()):
        if managed.finished_at is not None and now - managed.finished_at > _EXECUTOR_TERMINAL_RETENTION_SECONDS:
            _executor_terminals.pop(terminal_id, None)


async def _shutdown_executor_terminals() -> None:
    active = list(_executor_terminals.values())
    _executor_terminals.clear()
    if active:
        await asyncio.gather(
            *(managed.terminate() for managed in active), return_exceptions=True
        )


def _executor_terminal_for(
    claims: dict[str, object], terminal_id: str
) -> _ExecutorTerminal:
    _prune_executor_terminals()
    managed = _executor_terminals.get(terminal_id)
    if (
        managed is None
        or managed.session_id != claims["session"]
        or managed.cwd != claims["cwd"]
    ):
        raise HTTPException(status_code=404, detail="Executor terminal not found")
    same_run = managed.run_id == claims["run"]
    persistent_reuse = (
        managed.persistent_terminal is True
        and claims.get("persistent_terminal") is True
    )
    if not same_run and not persistent_reuse:
        raise HTTPException(status_code=404, detail="Executor terminal not found")
    return managed


def _terminal_child_setup(slave_fd: int):
    def setup() -> None:
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

    return setup


@app.post("/executor/v1/terminals")
async def executor_spawn_terminal(request: Request) -> dict[str, object]:
    claims = _executor_claims(request.headers)
    if os.name != "posix":
        raise HTTPException(status_code=501, detail="Executor PTY is unavailable")
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid executor terminal request")
    argv = body.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or len(argv) > 1024
        or any(not isinstance(value, str) or not value or "\x00" in value for value in argv)
    ):
        raise HTTPException(status_code=400, detail="Executor terminal argv is invalid")
    try:
        rows = int(body.get("rows") or 0)
        cols = int(body.get("cols") or 0)
        grace_ms = int(body.get("graceMs") or 0)
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Executor terminal options are invalid") from error
    if not 1 <= rows <= 1000 or not 1 <= cols <= 1000:
        raise HTTPException(status_code=400, detail="Executor terminal dimensions are invalid")
    if grace_ms <= 0 or grace_ms > 2_147_483_647:
        raise HTTPException(status_code=400, detail="Executor terminal grace period is invalid")
    _prune_executor_terminals()
    try:
        limit = max(1, int(os.environ.get("AGENT_EXECUTOR_MAX_TERMINALS", "4")))
    except ValueError:
        limit = 4
    active = sum(
        1 for managed in _executor_terminals.values() if managed.process.returncode is None
    )
    if active >= limit:
        raise HTTPException(status_code=429, detail="Executor terminal limit reached")
    cwd = _executor_path(claims, body.get("cwd") or claims["cwd"])
    if not cwd.is_dir():
        raise HTTPException(status_code=404, detail="Executor cwd was not found")
    argv = _executor_sandbox_argv(argv, claims)
    environment = _executor_child_environment(body.get("env"))
    terminal_type = body.get("terminalType")
    if terminal_type is not None:
        if not isinstance(terminal_type, str) or not terminal_type or "\x00" in terminal_type:
            raise HTTPException(status_code=400, detail="Executor terminal type is invalid")
        environment["TERM"] = terminal_type
    if "shellActivity" in body and not isinstance(body["shellActivity"], bool):
        raise HTTPException(status_code=400, detail="Executor shell activity option is invalid")
    terminal_id = uuid.uuid4().hex
    spill_root = Path(str(claims["cwd"])) / ".wangh-runtime" / "terminals" / terminal_id
    output = _ExecutorOutput(16 * 1024 * 1024, None, spill_root / "output.log")
    master_fd, slave_fd = pty.openpty()
    try:
        fcntl.ioctl(
            slave_fd,
            termios.TIOCSWINSZ,
            struct.pack("HHHH", rows, cols, 0, 0),
        )
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=environment,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            preexec_fn=_terminal_child_setup(slave_fd),
        )
    except (FileNotFoundError, PermissionError, OSError, subprocess.SubprocessError) as error:
        with suppress(OSError):
            os.close(master_fd)
        raise HTTPException(status_code=400, detail=f"Executor terminal spawn failed: {error}") from error
    finally:
        with suppress(OSError):
            os.close(slave_fd)
    managed = _ExecutorTerminal(
        terminal_id=terminal_id,
        run_id=str(claims["run"]),
        session_id=str(claims["session"]),
        cwd=str(claims["cwd"]),
        persistent_terminal=claims.get("persistent_terminal") is True,
        process=process,
        master_fd=master_fd,
        output=output,
        grace_ms=grace_ms,
    )
    _executor_terminals[terminal_id] = managed
    return {"id": terminal_id, "pid": process.pid}


@app.post("/executor/v1/terminals/{terminal_id}/poll")
async def executor_poll_terminal(
    request: Request, terminal_id: str
) -> dict[str, object]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid terminal poll")
    try:
        offset = max(0, int(body.get("offset") or 0))
        wait_ms = min(1000, max(0, int(body.get("waitMs") or 0)))
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Invalid terminal output offset") from error
    await managed.wait_for_change(offset, wait_ms)
    return {"output": managed.output.read_from(offset), "outcome": managed.outcome()}


@app.post("/executor/v1/terminals/{terminal_id}/input")
async def executor_terminal_input(
    request: Request, terminal_id: str
) -> dict[str, bool]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("data"), str):
        raise HTTPException(status_code=400, detail="Invalid terminal input")
    await managed.write(body["data"])
    return {"status": True}


@app.post("/executor/v1/terminals/{terminal_id}/resize")
async def executor_terminal_resize(request: Request, terminal_id: str) -> dict[str, bool]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    body = await request.json()
    if not isinstance(body, dict) or any(
        not isinstance(body.get(key), int) or isinstance(body[key], bool) or not 1 <= body[key] <= 1000
        for key in ("cols", "rows")
    ):
        raise HTTPException(status_code=400, detail="Executor terminal dimensions are invalid")
    await managed.resize(body["cols"], body["rows"])
    return {"status": True}


@app.post("/executor/v1/terminals/{terminal_id}/activity")
async def executor_terminal_activity(request: Request, terminal_id: str) -> dict[str, object]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    return await managed.inspect_activity()


@app.post("/executor/v1/terminals/{terminal_id}/foreground")
async def executor_terminal_foreground(
    request: Request, terminal_id: str
) -> dict[str, object]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    return {"foreground": await managed.inspect_foreground()}


@app.post("/executor/v1/terminals/{terminal_id}/signal")
async def executor_terminal_signal(
    request: Request, terminal_id: str
) -> dict[str, int]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("signal"), str):
        raise HTTPException(status_code=400, detail="Invalid terminal signal")
    return {"process_group_id": await managed.signal_foreground(body["signal"])}


@app.delete("/executor/v1/terminals/{terminal_id}")
async def executor_terminate_terminal(
    request: Request, terminal_id: str
) -> dict[str, bool]:
    claims = _executor_claims(request.headers)
    managed = _executor_terminal_for(claims, terminal_id)
    await managed.terminate()
    return {"status": True}


def _prompt_receipt_path() -> Path:
    root = Path(os.environ.get("DSH_HOME", "/home/user/.wangh"))
    return root / "openwebui-prompt-receipts.json"


def _read_prompt_receipts() -> dict[str, dict[str, object]]:
    try:
        value = json.loads(_prompt_receipt_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(value, dict):
        return {}
    receipts: dict[str, dict[str, object]] = {}
    for key, item in value.items():
        if not isinstance(item, dict) or not isinstance(
            item.get("request_hash"), str
        ):
            continue
        request_hash = item["request_hash"]
        state = item.get("state")
        method = item.get("method")
        if state == "pending" and method in _RECEIPT_METHODS:
            gateway_epoch = item.get("gateway_epoch")
            fork_children = item.get("fork_children")
            receipts[str(key)] = {
                "state": "pending",
                "method": method,
                "request_hash": request_hash,
                **(
                    {"gateway_epoch": gateway_epoch}
                    if isinstance(gateway_epoch, str)
                    else {}
                ),
                **(
                    {
                        "fork_children": [
                            child for child in fork_children if isinstance(child, str)
                        ]
                    }
                    if isinstance(fork_children, list)
                    else {}
                ),
            }
            continue
        status_code = item.get("status")
        body_b64 = item.get("body_b64")
        if (
            isinstance(status_code, int)
            and not isinstance(status_code, bool)
            and isinstance(body_b64, str)
        ):
            receipts[str(key)] = {
                "state": "completed",
                "request_hash": request_hash,
                "status": status_code,
                "body_b64": body_b64,
                **({"method": method} if method in _RECEIPT_METHODS else {}),
            }
    return receipts


def _write_prompt_receipts(receipts: dict[str, dict[str, object]]) -> None:
    path = _prompt_receipt_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(receipts, handle, ensure_ascii=True, separators=(",", ":"))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _trim_prompt_receipts(receipts: dict[str, dict[str, object]]) -> None:
    overflow = len(receipts) - PROMPT_RECEIPT_LIMIT
    if overflow <= 0:
        return
    for old_rpc_id, receipt in list(receipts.items()):
        if receipt.get("state") != "completed":
            continue
        receipts.pop(old_rpc_id, None)
        overflow -= 1
        if overflow <= 0:
            break


def _completed_receipt_response(receipt: dict[str, object], rpc_id: str | None = None) -> Response:
    try:
        content = base64.b64decode(str(receipt["body_b64"]))
        status_code = int(receipt["status"])
        if rpc_id is not None and status_code == 200:
            envelope = json.loads(content)
            envelope["rpcId"] = rpc_id
            content = json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode()
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Harness mutation receipt is invalid",
        ) from exc
    return Response(
        content=content,
        status_code=status_code,
        media_type="application/json",
    )


async def _persist_prompt_receipt(
    rpc_id: str, receipt: dict[str, object]
) -> None:
    global _prompt_receipts

    async with _prompt_receipt_lock:
        if _prompt_receipts is None:
            _prompt_receipts = await asyncio.to_thread(_read_prompt_receipts)
        _prompt_receipts.pop(rpc_id, None)
        _prompt_receipts[rpc_id] = receipt
        _trim_prompt_receipts(_prompt_receipts)
        await asyncio.to_thread(_write_prompt_receipts, _prompt_receipts)


async def _harness_history_page(
    request: Request,
    session_id: str,
    *,
    before_seq: int | None,
) -> dict:
    rpc_id = f"gateway-receipt-history:{uuid.uuid4()}"
    payload: dict[str, object] = {
        "address": {"kind": "session", "sessionId": session_id},
        "maxMessages": PROMPT_HISTORY_PAGE_SIZE,
    }
    if before_seq is not None:
        payload["beforeSeq"] = before_seq
    body = json.dumps(
        {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": "session/history",
            "payload": {"args": {"request": payload}},
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    headers = {
        key: value
        for key, value in _request_headers(request, True).items()
        if key.lower() not in {"content-length", "content-type"}
    }
    headers["content-type"] = "application/json"
    upstream_request = request.app.state.client.build_request(
        "POST",
        f"{HARNESS_ORIGIN}/api/session/history",
        headers=headers,
        content=body,
    )
    response = await request.app.state.client.send(upstream_request)
    response_body = await response.aread()
    if response.status_code != status.HTTP_200_OK:
        raise RuntimeError(
            f"session.history returned HTTP {response.status_code}"
        )
    decoded = json.loads(response_body)
    if not isinstance(decoded, dict) or decoded.get("rpcId") != rpc_id:
        raise RuntimeError("session.history returned a mismatched rpcId")
    result = decoded.get("result")
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("session.history failed while recovering a prompt")
    value = result.get("value")
    if not isinstance(value, dict):
        raise RuntimeError("session.history returned an invalid value")
    return value


async def _prompt_exists_in_history(
    request: Request, session_id: str, rpc_id: str
) -> bool:
    before_seq: int | None = None
    for _ in range(PROMPT_HISTORY_MAX_PAGES):
        page = await _harness_history_page(
            request,
            session_id,
            before_seq=before_seq,
        )
        entries = page.get("events")
        if not isinstance(entries, list):
            raise RuntimeError("session.history returned invalid events")
        page_seqs: list[int] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            event = entry.get("event")
            if not isinstance(event, dict):
                continue
            seq = event.get("seq")
            if isinstance(seq, int) and not isinstance(seq, bool):
                page_seqs.append(seq)
            data = event.get("data")
            if isinstance(data, dict):
                if event.get("type") == "user/message":
                    source = data.get("source")
                    if isinstance(source, dict) and source.get("rpcId") == rpc_id:
                        return True
                elif event.get("type") == "agent/inbox/spliced":
                    inserted = data.get("inserted")
                    if isinstance(inserted, list):
                        for message in inserted:
                            source = (
                                message.get("source")
                                if isinstance(message, dict)
                                else None
                            )
                            if (
                                isinstance(source, dict)
                                and source.get("rpcId") == rpc_id
                            ):
                                return True
        if page.get("hasMore") is not True:
            return False
        if not page_seqs:
            raise RuntimeError("session.history continuation did not advance")
        next_before_seq = min(page_seqs)
        if before_seq is not None and next_before_seq >= before_seq:
            raise RuntimeError("session.history continuation did not advance")
        before_seq = next_before_seq
    raise RuntimeError("session.history recovery exceeded its page limit")


def _accepted_prompt_response(rpc_id: str) -> bytes:
    return json.dumps(
        {
            "type": "server-response",
            "rpcId": rpc_id,
            "result": {"ok": True, "value": {"accepted": True}},
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _accepted_fork_response(rpc_id: str, session_id: str) -> bytes:
    return json.dumps(
        {
            "type": "server-response",
            "rpcId": rpc_id,
            "result": {"ok": True, "value": {"sessionId": session_id}},
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")


async def _complete_recovered_mutation(
    rpc_id: str,
    method: str,
    request_hash: str,
    body: bytes,
) -> Response:
    await _persist_prompt_receipt(
        rpc_id,
        {
            "state": "completed",
            "method": method,
            "request_hash": request_hash,
            "status": status.HTTP_200_OK,
            "body_b64": base64.b64encode(body).decode("ascii"),
        },
    )
    return Response(
        content=body,
        status_code=status.HTTP_200_OK,
        media_type="application/json",
    )


async def _harness_child_sessions(request: Request, parent_session_id: str) -> set[str]:
    rpc_id = f"gateway-receipt-list:{uuid.uuid4()}"
    body = json.dumps(
        {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": "session/list",
            "payload": {"args": {"request": {}}},
        },
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    headers = {
        key: value
        for key, value in _request_headers(request, True).items()
        if key.lower() not in {"content-length", "content-type"}
    }
    headers["content-type"] = "application/json"
    upstream_request = request.app.state.client.build_request(
        "POST",
        f"{HARNESS_ORIGIN}/api/session/list",
        headers=headers,
        content=body,
    )
    response = await request.app.state.client.send(upstream_request)
    response_body = await response.aread()
    if response.status_code != status.HTTP_200_OK:
        raise RuntimeError(f"session.list returned HTTP {response.status_code}")
    decoded = json.loads(response_body)
    if not isinstance(decoded, dict) or decoded.get("rpcId") != rpc_id:
        raise RuntimeError("session.list returned a mismatched rpcId")
    result = decoded.get("result")
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("session.list failed while recovering a fork")
    value = result.get("value")
    items = value.get("items") if isinstance(value, dict) else None
    if not isinstance(items, list):
        raise RuntimeError("session.list returned invalid items")
    return {
        item["sessionId"]
        for item in items
        if isinstance(item, dict)
        and item.get("parentSessionId") == parent_session_id
        and isinstance(item.get("sessionId"), str)
    }


async def _wait_for_prompt_receipt(
    request: Request, session_id: str, rpc_id: str
) -> bool:
    deadline = asyncio.get_running_loop().time() + MUTATION_RECOVERY_GRACE_SECONDS
    while True:
        if await _prompt_exists_in_history(request, session_id, rpc_id):
            return True
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(MUTATION_RECOVERY_POLL_SECONDS)


async def _wait_for_fork_child(
    request: Request,
    parent_session_id: str,
    baseline: set[str],
) -> set[str]:
    deadline = asyncio.get_running_loop().time() + MUTATION_RECOVERY_GRACE_SECONDS
    while True:
        candidates = (
            await _harness_child_sessions(request, parent_session_id)
        ) - baseline
        if candidates or asyncio.get_running_loop().time() >= deadline:
            return candidates
        await asyncio.sleep(MUTATION_RECOVERY_POLL_SECONDS)


def _indeterminate_mutation(method: str, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Harness {method} outcome is indeterminate. {detail}",
    )


async def _proxy_harness_mutation(request: Request, method: str) -> Response:
    global _prompt_receipts

    body = await request.body()
    try:
        envelope = json.loads(body)
        rpc_id = envelope["rpcId"]
        envelope_method = envelope["method"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid Harness mutation envelope",
        ) from exc
    if envelope_method != method or method not in _RECEIPT_METHODS:
        raise HTTPException(
            status_code=400,
            detail="Harness mutation method mismatch",
        )
    if not isinstance(rpc_id, str) or not rpc_id:
        raise HTTPException(
            status_code=400,
            detail="Harness mutation rpcId is required",
        )

    receipt_id = rpc_id
    request_id = rpc_id
    hash_body = body
    if method == "session/prompt":
        payload = envelope.get("payload", {}).get("args", {}).get("request")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Harness prompt request is required")
        request_id = payload.get("requestId")
        session_id = payload.get("sessionId")
        if (not isinstance(request_id, str) or not request_id or len(request_id) > 256
            or not isinstance(session_id, str) or not session_id):
            raise HTTPException(status_code=400, detail="Harness prompt requestId and sessionId are required")
        receipt_id = "prompt:" + hashlib.sha256(f"{session_id}\x00{request_id}".encode()).hexdigest()
        hash_body = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    request_hash = hashlib.sha256(hash_body).hexdigest()
    method_lock = _fork_receipt_lock if method == "session/fork" else asyncio.Lock()
    async with method_lock, _prompt_receipt_rpc_lock(receipt_id):
        async with _prompt_receipt_lock:
            if _prompt_receipts is None:
                _prompt_receipts = await asyncio.to_thread(_read_prompt_receipts)
            cached = _prompt_receipts.get(receipt_id)

        if cached is not None:
            if cached.get("request_hash") != request_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Harness mutation rpcId was reused with a different request",
                )
            if cached.get("state") == "completed":
                return _completed_receipt_response(cached, rpc_id)
            if method == "session/prompt":
                payload = envelope.get("payload", {}).get("args", {}).get("request")
                session_id = (
                    payload.get("sessionId") if isinstance(payload, dict) else None
                )
                if not isinstance(session_id, str) or not session_id:
                    _indeterminate_mutation(
                        method,
                        "The original prompt session is unavailable, so it was not resubmitted.",
                    )
                try:
                    if cached.get("gateway_epoch") == HARNESS_EPOCH:
                        accepted = await _wait_for_prompt_receipt(
                            request, session_id, request_id
                        )
                    else:
                        accepted = await _prompt_exists_in_history(
                            request, session_id, request_id
                        )
                except (
                    httpx.HTTPError,
                    RuntimeError,
                    ValueError,
                    json.JSONDecodeError,
                ):
                    _indeterminate_mutation(
                        method,
                        "Its durable history could not be checked, so it was not resubmitted.",
                    )
                if accepted:
                    return await _complete_recovered_mutation(
                        receipt_id,
                        method,
                        request_hash,
                        _accepted_prompt_response(rpc_id),
                    )
            else:
                payload = envelope.get("payload", {}).get("args", {}).get("request")
                parent_session_id = (
                    payload.get("sessionId") if isinstance(payload, dict) else None
                )
                baseline_value = cached.get("fork_children")
                if (
                    not isinstance(parent_session_id, str)
                    or not parent_session_id
                    or not isinstance(baseline_value, list)
                ):
                    _indeterminate_mutation(
                        method,
                        "The original fork baseline is unavailable, so it was not resubmitted.",
                    )
                baseline = {
                    child for child in baseline_value if isinstance(child, str)
                }
                try:
                    if cached.get("gateway_epoch") == HARNESS_EPOCH:
                        candidates = await _wait_for_fork_child(
                            request, parent_session_id, baseline
                        )
                    else:
                        candidates = (
                            await _harness_child_sessions(request, parent_session_id)
                        ) - baseline
                except (httpx.HTTPError, RuntimeError, ValueError, json.JSONDecodeError):
                    _indeterminate_mutation(
                        method,
                        "The child-session catalog could not be checked, so it was not resubmitted.",
                    )
                if len(candidates) == 1:
                    child_session_id = next(iter(candidates))
                    return await _complete_recovered_mutation(
                        rpc_id,
                        method,
                        request_hash,
                        _accepted_fork_response(rpc_id, child_session_id),
                    )
                if len(candidates) > 1:
                    _indeterminate_mutation(
                        method,
                        "More than one new child session exists, so the original fork cannot be identified.",
                    )

        pending_receipt: dict[str, object] = {
            "state": "pending",
            "method": method,
            "request_hash": request_hash,
            "gateway_epoch": HARNESS_EPOCH,
        }
        if method == "session/fork":
            if cached is not None and isinstance(cached.get("fork_children"), list):
                pending_receipt["fork_children"] = cached["fork_children"]
            else:
                payload = envelope.get("payload", {}).get("args", {}).get("request")
                parent_session_id = (
                    payload.get("sessionId") if isinstance(payload, dict) else None
                )
                if not isinstance(parent_session_id, str) or not parent_session_id:
                    raise HTTPException(
                        status_code=400,
                        detail="Harness fork sessionId is required",
                    )
                try:
                    baseline = await _harness_child_sessions(request, parent_session_id)
                except (httpx.HTTPError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Harness fork baseline is unavailable",
                    ) from exc
                pending_receipt["fork_children"] = sorted(baseline)
        await _persist_prompt_receipt(receipt_id, pending_receipt)
        upstream_request = request.app.state.client.build_request(
            "POST",
            f"{HARNESS_ORIGIN}/api/{method}",
            headers=_request_headers(request, True),
            content=body,
        )
        try:
            response = await request.app.state.client.send(upstream_request)
            response_body = await response.aread()
        except httpx.HTTPError:
            _indeterminate_mutation(
                method,
                "The upstream transport result is unknown, so the mutation was not resubmitted.",
            )

        if response.status_code == status.HTTP_200_OK:
            try:
                decoded = json.loads(response_body)
            except (TypeError, ValueError, json.JSONDecodeError):
                _indeterminate_mutation(
                    method,
                    "The upstream response was invalid, so the mutation was not resubmitted.",
                )
            if (
                not isinstance(decoded, dict)
                or decoded.get("rpcId") != rpc_id
                or not isinstance(decoded.get("result"), dict)
            ):
                _indeterminate_mutation(
                    method,
                    "The upstream response did not confirm this rpcId, so the mutation was not resubmitted.",
                )

        await _persist_prompt_receipt(
            receipt_id,
            {
                "state": "completed",
                "method": method,
                "request_hash": request_hash,
                "status": response.status_code,
                "body_b64": base64.b64encode(response_body).decode("ascii"),
            },
        )
        return Response(
            content=response_body,
            status_code=response.status_code,
            headers=_response_headers(response, body_rewritten=True),
        )


def _upload_destination(directory: str, filename: str) -> tuple[Path, Path]:
    workspace = Path(
        os.environ.get("AGENT_WORKSPACE", "/home/user/workspace")
    ).resolve()
    requested_directory = Path(directory)
    destination_directory = (
        requested_directory
        if requested_directory.is_absolute()
        else workspace / requested_directory
    ).resolve()
    try:
        relative_directory = destination_directory.relative_to(workspace)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload directory must be inside the Harness workspace",
        ) from exc

    normalized_filename = os.path.basename(filename.replace("\\", "/"))
    if normalized_filename in {"", ".", ".."} or "\x00" in normalized_filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename",
        )
    destination_relative = relative_directory / normalized_filename
    if (
        destination_relative.parts
        and destination_relative.parts[0] == TRASH_DIRECTORY_NAME
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reserved WangH workspace path",
        )
    return destination_directory, destination_directory / normalized_filename


def _commit_upload(temporary: Path, destination: Path) -> Path:
    stem = destination.stem
    suffix = destination.suffix
    for index in range(10_000):
        candidate = (
            destination
            if index == 0
            else destination.with_name(f"{stem} ({index}){suffix}")
        )
        try:
            os.link(temporary, candidate)
            return candidate
        except FileExistsError:
            continue
    raise OSError(errno.EEXIST, "Too many files with the same name", str(destination))


def _write_import_receipt(path: Path, value: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def _read_import_receipt(path: Path) -> dict | None:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, encoding="utf-8") as handle:
            if not stat_module.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise HTTPException(409, "Workspace import receipt is invalid")
            value = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise HTTPException(409, "Workspace import receipt is invalid") from error
    if not isinstance(value, dict):
        raise HTTPException(409, "Workspace import receipt is invalid")
    return value


def _import_receipt_directory(root: Path, source: Path) -> Path:
    return root / ".wangh" / SHARED_IMPORT_RECEIPT_NAME / hashlib.sha256(str(source).encode()).hexdigest()


def _import_entry_receipt(directory: Path, relative: str) -> Path:
    return directory / f"{hashlib.sha256(relative.encode()).hexdigest()}.json"


def _import_receipt_target(root: Path, value: object) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise HTTPException(409, "Workspace import receipt destination is invalid")
    relative = Path(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise HTTPException(409, "Workspace import receipt escapes its destination")
    if any(part in SHARED_IMPORT_EXCLUDED_DIRECTORIES for part in relative.parts):
        raise HTTPException(409, "Workspace import receipt points into private metadata")
    return root / relative


def _validate_import_source_receipt(value: dict, source: Path) -> None:
    if value.get("source") != str(source) or not isinstance(value.get("completed"), bool):
        raise HTTPException(409, "Workspace import source receipt is invalid")
    if value["completed"] and (type(value.get("files")) is not int or value["files"] < 0):
        raise HTTPException(409, "Workspace import source receipt is invalid")


def _resolve_imported_workspace_path(root: Path, candidate: Path) -> Path:
    """Resolve an old file address through this destination's import receipts."""
    if candidate.is_relative_to(root):
        return candidate
    directory = root / ".wangh" / SHARED_IMPORT_RECEIPT_NAME
    if (root / ".wangh").is_symlink() or directory.is_symlink():
        raise HTTPException(409, "Workspace import metadata must not be a symlink")
    if not directory.is_dir():
        return candidate
    for source_receipt in directory.glob("*/source.json"):
        if source_receipt.parent.is_symlink():
            raise HTTPException(409, "Workspace import metadata must not be a symlink")
        source = _read_import_receipt(source_receipt)
        if source is None or not isinstance(source.get("source"), str):
            continue
        previous = Path(source["source"])
        if not previous.is_absolute() or ".." in previous.parts or _import_receipt_directory(root, previous) != source_receipt.parent:
            raise HTTPException(409, "Workspace import source receipt is invalid")
        _validate_import_source_receipt(source, previous)
        if not candidate.is_relative_to(previous):
            continue
        relative = candidate.relative_to(previous)
        if any(part in SHARED_IMPORT_EXCLUDED_DIRECTORIES for part in relative.parts):
            return candidate
        parts = [relative, *relative.parents]
        for part in parts:
            receipt = _read_import_receipt(_import_entry_receipt(source_receipt.parent, part.as_posix()))
            if receipt is None or receipt.get("state") != "completed":
                continue
            if part != relative and receipt.get("type") != "directory":
                continue
            destination = _import_receipt_target(root, receipt.get("destination"))
            return destination / relative.relative_to(part)
        if source.get("completed") is True:
            return root / relative
    return candidate


def _shared_import_directory(value: str) -> Path:
    root, _ = _workspace_entry(value)
    raw = Path(value)
    candidate = raw if raw.is_absolute() else _workspace_root() / raw
    if candidate.absolute() != root or root.resolve(strict=False) != root:
        raise HTTPException(403, "Workspace import root must not be a symlink")
    return root


def _import_workspace_files(source_value: str, destination_value: str) -> dict:
    """Copy normal files once; retain original bytes and each chosen address."""
    source = _shared_import_directory(source_value)
    destination = _shared_import_directory(destination_value)
    result = {"source": str(source), "destination": str(destination), "copied": 0, "reused": 0, "skipped": 0}
    if source == destination:
        return result
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise HTTPException(400, "Workspace import roots must not overlap")
    if source.exists() and not source.is_dir():
        raise HTTPException(400, "Workspace import source must be a directory")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    private = destination / ".wangh"
    if private.is_symlink():
        raise HTTPException(403, "Workspace import metadata must not be a symlink")
    private.mkdir(mode=0o700, exist_ok=True)
    receipts = _import_receipt_directory(destination, source)
    if receipts.parent.is_symlink() or receipts.is_symlink():
        raise HTTPException(403, "Workspace import metadata must not be a symlink")
    lock_fd = os.open(private / ".shared-import.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        source_record = receipts / "source.json"
        completed = _read_import_receipt(source_record)
        if completed is not None:
            _validate_import_source_receipt(completed, source)
        if completed is not None and completed.get("completed") is True:
            return {**result, "reused": completed["files"]}
        _write_import_receipt(source_record, {"source": str(source), "completed": False})
        quota = _workspace_quota_bytes()
        metered = any(destination.is_relative_to(root) for root in _quota_accounting_roots())
        used = _quota_used_bytes() if quota > 0 and metered else 0
        pending = [(source, destination)] if source.exists() else []
        while pending:
            origin, target = pending.pop()
            for child in sorted(origin.iterdir(), key=lambda path: path.name):
                relative = child.relative_to(source).as_posix()
                info = child.lstat()
                if child.name in SHARED_IMPORT_EXCLUDED_DIRECTORIES or stat_module.S_ISLNK(info.st_mode):
                    result["skipped"] += 1
                    continue
                receipt_path = _import_entry_receipt(receipts, relative)
                receipt = _read_import_receipt(receipt_path)
                if receipt is not None and (receipt.get("state") not in {"pending", "completed"}
                        or receipt.get("type") not in {"directory", "file"}):
                    raise HTTPException(409, "Workspace import receipt is invalid")
                if target.resolve(strict=False) != target:
                    raise HTTPException(403, "Workspace import destination changed")
                if receipt is not None and receipt.get("state") == "completed":
                    imported = _import_receipt_target(destination, receipt.get("destination"))
                    if imported.resolve(strict=False) != imported:
                        raise HTTPException(403, "Workspace import destination changed")
                    result["reused"] += 1
                    if receipt.get("type") == "directory":
                        if imported.is_dir() and not imported.is_symlink():
                            pending.append((child, imported))
                    continue
                candidate = target / child.name
                if stat_module.S_ISDIR(info.st_mode):
                    if receipt is not None:
                        if receipt.get("type") != "directory":
                            raise HTTPException(409, "Workspace import source changed")
                        candidate = _import_receipt_target(destination, receipt.get("destination"))
                        if candidate.parent != target:
                            raise HTTPException(409, "Workspace import directory receipt is invalid")
                    index = 0
                    while candidate.is_symlink() or candidate.exists() and not candidate.is_dir():
                        index += 1
                        candidate = target / f"{child.name} ({index})"
                    data = {"state": "pending", "type": "directory", "destination": candidate.relative_to(destination).as_posix()}
                    _write_import_receipt(receipt_path, data)
                    candidate.mkdir(mode=stat_module.S_IMODE(info.st_mode) | 0o700, exist_ok=True)
                    _write_import_receipt(receipt_path, {**data, "state": "completed"})
                    pending.append((child, candidate))
                    continue
                if not stat_module.S_ISREG(info.st_mode):
                    result["skipped"] += 1
                    continue
                if target.resolve() != target:
                    raise HTTPException(403, "Workspace import destination changed")
                temporary = target / f".{child.name}.{uuid.uuid4().hex}.import"
                if receipt is not None:
                    if receipt.get("type") != "file":
                        raise HTTPException(409, "Workspace import source changed")
                    temporary = _import_receipt_target(destination, receipt.get("temporary"))
                    temporary_id = temporary.name.removeprefix(f".{child.name}.").removesuffix(".import")
                    if (temporary.parent != target or len(temporary_id) != 32
                            or any(character not in "0123456789abcdef" for character in temporary_id)
                            or temporary.name != f".{child.name}.{temporary_id}.import"):
                        raise HTTPException(409, "Workspace import temporary receipt is invalid")
                    # A process may stop after linking the file but before its
                    # completed receipt. The retained inode identifies that link.
                    if temporary.is_file() and not temporary.is_symlink():
                        published = next((item for item in target.iterdir()
                            if item != temporary and not item.is_symlink() and item.is_file()
                            and os.path.samefile(item, temporary)), None)
                        if published is not None:
                            _write_import_receipt(receipt_path, {"state": "completed", "type": "file",
                                "destination": published.relative_to(destination).as_posix(), "size": published.stat().st_size})
                            temporary.unlink()
                            result["reused"] += 1
                            continue
                    temporary.unlink(missing_ok=True)
                if quota > 0 and metered and used + info.st_size > quota:
                    raise HTTPException(413, "Harness workspace quota exceeded")
                if info.st_size > (_workspace_pool(destination) or {}).get("available_bytes", 0):
                    raise HTTPException(507, "Insufficient storage space")
                try:
                    source_fd = os.open(child, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(source_fd, "rb") as original, temporary.open("xb") as copied:
                        if not stat_module.S_ISREG(os.fstat(original.fileno()).st_mode):
                            raise HTTPException(409, "Workspace import source changed")
                        shutil.copyfileobj(original, copied, length=UPLOAD_CHUNK_BYTES)
                        copied.flush()
                        os.fsync(copied.fileno())
                    size = temporary.stat().st_size
                    if quota > 0 and metered and used + size > quota:
                        raise HTTPException(413, "Harness workspace quota exceeded")
                    _write_import_receipt(receipt_path, {"state": "pending", "type": "file",
                        "temporary": temporary.relative_to(destination).as_posix()})
                    published = _commit_upload(temporary, candidate)
                    target_fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(target_fd)
                    finally:
                        os.close(target_fd)
                    _write_import_receipt(receipt_path, {"state": "completed", "type": "file",
                        "destination": published.relative_to(destination).as_posix(), "size": size})
                    temporary.unlink()
                    used += size
                    result["copied"] += 1
                except BaseException:
                    # A pending receipt owns its temporary inode until retry;
                    # without one there is no published file to recover.
                    if _read_import_receipt(receipt_path) is None:
                        temporary.unlink(missing_ok=True)
                    raise
        _write_import_receipt(source_record, {"source": str(source), "completed": True,
            "files": result["copied"] + result["reused"]})
    return result


@app.post("/files/import")
async def import_workspace_files(request: Request) -> dict:
    _verify_terminal_key(request)
    body = await request.json()
    if not isinstance(body, dict) or not all(isinstance(body.get(key), str) for key in ("source", "destination")):
        raise HTTPException(400, "Workspace import source and destination are required")
    async with _workspace_upload_lock, _workspace_trash_lock:
        try:
            return await asyncio.to_thread(_import_workspace_files, body["source"], body["destination"])
        except OSError as error:
            if error.errno in {errno.ENOSPC, errno.EDQUOT}:
                raise HTTPException(507 if error.errno == errno.ENOSPC else 413, "Insufficient workspace storage") from error
            raise HTTPException(409, "Workspace files could not be imported") from error


@app.get("/files/import/resolve")
async def resolve_imported_workspace_file(request: Request, root: str, path: str) -> dict:
    _verify_terminal_key(request)
    destination = _shared_import_directory(root)
    candidate, _ = _workspace_entry(path)
    resolved = await asyncio.to_thread(_resolve_imported_workspace_path, destination, candidate)
    return {"path": str(resolved), "imported": resolved != candidate}


async def _store_upload(
    directory: str,
    file: UploadFile,
    writing_bytes: int = 0,
    *, if_match: str | None = None, root: str | None = None,
) -> dict[str, str | int]:
    destination_directory, destination = _upload_destination(
        directory,
        file.filename or "upload",
    )
    temporary = destination_directory / f".{destination.name}.{uuid.uuid4().hex}.upload"
    handle = None
    written = 0
    quota_bytes = _workspace_quota_bytes()
    soft_quota = (
        quota_bytes > 0
        and (writing_bytes > 0 or not _workspace_has_hard_quota())
        and any(destination_directory.resolve().is_relative_to(root) for root in _quota_accounting_roots())
        and not _exempt(destination_directory.resolve(), _quota_exempt_roots())
    )
    used_bytes = (
        await asyncio.to_thread(_quota_used_bytes) + writing_bytes
        if soft_quota
        else 0
    )

    if if_match is not None:
        # Reuse OpenTerminal's descriptor-confined conditional replacement.
        # Ordinary upload below deliberately keeps its existing unique names.
        from open_terminal.utils.fs import UserFS, FilePreconditionFailed

        try:
            selected = Path(root) if root else None
            if (selected is None or not selected.is_absolute()
                    or not selected.is_relative_to(_workspace_root())
                    or not destination_directory.is_relative_to(selected)):
                raise HTTPException(403, "Upload directory is outside the selected workspace")
            try:
                metadata = destination.stat(follow_symlinks=False)
            except FileNotFoundError as error:
                raise FilePreconditionFailed() from error
            if not stat_module.S_ISREG(metadata.st_mode):
                raise HTTPException(403, "Conditional upload target must be a regular file")
            used_without_original = max(0, used_bytes - metadata.st_size)
            disk_available = (await asyncio.to_thread(_workspace_pool, destination_directory) or {}).get("available_bytes", 0)

            async def chunks():
                nonlocal written
                while chunk := await file.read(UPLOAD_CHUNK_BYTES):
                    written += len(chunk)
                    if written > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, UPLOAD_TOO_LARGE)
                    if written > disk_available:
                        raise HTTPException(507, "Insufficient storage space")
                    if soft_quota and used_without_original + written > quota_bytes:
                        raise HTTPException(413, "Harness workspace quota exceeded")
                    yield chunk

            size, version = await UserFS(home=str(_workspace_root())).replace_workspace_chunks(
                str(destination), chunks(), root=str(selected), if_match=if_match)
            return {"path": str(destination), "size": size, "etag": version}
        except FilePreconditionFailed as error:
            raise HTTPException(412, "The file changed after it was opened. Reload it before saving.") from error
        except PermissionError as error:
            raise HTTPException(403, "The file is not writable in the selected workspace") from error
        except (ValueError, OSError) as error:
            raise HTTPException(400, "The file could not be saved") from error
        finally:
            await file.close()

    try:
        if file.size is not None and file.size > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
        await asyncio.to_thread(
            destination_directory.mkdir,
            mode=0o700,
            parents=True,
            exist_ok=True,
        )
        disk_available = (await asyncio.to_thread(_workspace_pool, destination_directory) or {}).get("available_bytes", 0)
        if file.size is not None and file.size > disk_available:
            raise HTTPException(status_code=507, detail="Insufficient storage space")
        if soft_quota and file.size is not None and used_bytes + file.size > quota_bytes:
            raise OSError(errno.EDQUOT, "Harness workspace quota exceeded")
        handle = await asyncio.to_thread(open, temporary, "xb")
        while chunk := await file.read(UPLOAD_CHUNK_BYTES):
            if written + len(chunk) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
            if written + len(chunk) > disk_available:
                raise HTTPException(status_code=507, detail="Insufficient storage space")
            if soft_quota and used_bytes + written + len(chunk) > quota_bytes:
                raise OSError(errno.EDQUOT, "Harness workspace quota exceeded")
            await asyncio.to_thread(handle.write, chunk)
            written += len(chunk)
        await asyncio.to_thread(handle.flush)
        await asyncio.to_thread(os.fsync, handle.fileno())
        await asyncio.to_thread(handle.close)
        handle = None
        destination = await asyncio.to_thread(
            _commit_upload,
            temporary,
            destination,
        )
        await asyncio.to_thread(temporary.unlink)

        directory_fd = await asyncio.to_thread(
            os.open,
            destination_directory,
            os.O_RDONLY | os.O_DIRECTORY,
        )
        try:
            await asyncio.to_thread(os.fsync, directory_fd)
        finally:
            await asyncio.to_thread(os.close, directory_fd)
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise HTTPException(status_code=507, detail="Insufficient storage space") from exc
        if exc.errno == errno.EDQUOT:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Harness workspace quota exceeded",
            ) from exc
        # The OS message names container paths; keep it in the server log.
        logger.warning("Workspace upload failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file could not be saved",
        ) from exc
    finally:
        if handle is not None:
            await asyncio.to_thread(handle.close)
        await file.close()
        try:
            await asyncio.to_thread(temporary.unlink, missing_ok=True)
        except OSError:
            pass

    return {"path": str(destination), "size": written}


async def _bounded_workspace_upload(request: Request):
    _verify_terminal_key(request)
    declared_size = None
    for header, maximum in (("x-file-size", MAX_UPLOAD_BYTES), ("content-length", MAX_MULTIPART_BYTES)):
        raw = request.headers.get(header)
        if raw is not None:
            try:
                declared = int(raw)
            except ValueError as error:
                raise HTTPException(status_code=400, detail="Invalid upload size") from error
            if declared < 0:
                raise HTTPException(status_code=400, detail="Invalid upload size")
            if declared > maximum:
                raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE)
            if header == "x-file-size":
                declared_size = declared
    if declared_size is not None:
        available = await asyncio.to_thread(
            lambda: min(shutil.disk_usage(_workspace_root()).free, shutil.disk_usage(tempfile.gettempdir()).free)
        )
        if declared_size > available:
            raise HTTPException(status_code=507, detail="Insufficient storage space")
    received = 0

    async def receive():
        nonlocal received
        message = await request.receive()
        if message["type"] == "http.disconnect":
            raise MultiPartException("Upload cancelled")
        received += len(message.get("body", b""))
        if received > MAX_MULTIPART_BYTES:
            raise MultiPartException(UPLOAD_TOO_LARGE)
        return message

    try:
        async with Request(request.scope, receive).form(max_files=1, max_fields=0) as form:
            file = form.get("file")
            if not isinstance(file, StarletteUploadFile):
                raise HTTPException(status_code=400, detail="A file is required")
            yield file
    except (MultiPartException, StarletteHTTPException) as error:
        if getattr(error, "detail", None) == UPLOAD_TOO_LARGE or getattr(error, "message", None) == UPLOAD_TOO_LARGE:
            raise HTTPException(status_code=413, detail=UPLOAD_TOO_LARGE) from error
        raise
    except OSError as error:
        if error.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise HTTPException(status_code=507, detail="Insufficient storage space") from error
        raise


@app.post("/files/upload")
async def upload_file(
    request: Request,
    directory: str = Query(...),
    file: UploadFile = Depends(_bounded_workspace_upload),
    root: str | None = None,
) -> dict[str, str | int]:
    _verify_terminal_key(request)
    # Serialize gateway uploads so two concurrent streams cannot both pass the
    # same logical quota snapshot on hosts where XFS project quota is absent.
    async with _workspace_upload_lock:
        result = await _store_upload(directory, file, _writing_storage_bytes(request),
            if_match=request.headers.get("if-match"), root=root)
        if result.get("etag"):
            return JSONResponse(result, headers={"ETag": result["etag"]})
        return result


def _writing_storage_bytes(request: Request) -> int:
    try:
        return max(0, int(request.headers.get("x-writing-storage-bytes", "0")))
    except ValueError as error:
        raise HTTPException(400, "Invalid writing storage usage") from error


@app.post("/files/trash")
async def trash_workspace_entry(request: Request) -> dict[str, object]:
    _verify_terminal_key(request)
    try:
        body = await request.json()
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid trash request") from exc
    if not isinstance(body, dict) or not isinstance(body.get("path"), str):
        raise HTTPException(status_code=400, detail="Workspace trash path is required")
    trash_id = body.get("trash_id")
    if trash_id is None:
        trash_id = uuid.uuid4().hex
    if not isinstance(trash_id, str):
        raise HTTPException(status_code=400, detail="Invalid WangH trash id")
    async with _workspace_trash_lock:
        return await asyncio.to_thread(_trash_workspace_entry, body["path"], trash_id, body.get("workspace_root"))


def _move_workspace_path(source: Path, destination: Path) -> None:
    """Publish a complete cross-device copy before removing its source."""
    try:
        source.rename(destination)
        return
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
    with tempfile.TemporaryDirectory(prefix=".wangh-move-", dir=destination.parent) as staging:
        copied = Path(staging) / "entry"
        directory = source.is_dir() and not source.is_symlink()
        if directory:
            shutil.copytree(source, copied, symlinks=True)
        else:
            shutil.copy2(source, copied, follow_symlinks=False)
        copied.rename(destination)
        if directory:
            shutil.rmtree(source)
        else:
            source.unlink()


@app.post("/files/move")
async def move_workspace_entry(request: Request) -> dict[str, str]:
    """Move an entry with the same conflict semantics as OpenTerminal."""
    _verify_terminal_key(request)
    body = await request.json()
    if not isinstance(body, dict) or not all(isinstance(body.get(key), str) for key in ("source", "destination")):
        raise HTTPException(status_code=400, detail="Source and destination are required")
    writing_bytes = _writing_storage_bytes(request)

    def move() -> dict[str, str]:
        source, _ = _workspace_entry(body["source"], body.get("workspace_root"))
        destination, _ = _workspace_entry(body["destination"], body.get("workspace_root"))
        if not source.exists() and not source.is_symlink():
            raise HTTPException(status_code=404, detail="Source path not found")
        if destination.exists() or destination.is_symlink():
            raise HTTPException(status_code=409, detail="Destination already exists")
        if not destination.parent.is_dir():
            raise HTTPException(status_code=400, detail="Destination parent directory not found")
        roots = _quota_accounting_roots()
        exempt = _quota_exempt_roots()
        source_metered = any(source.resolve().is_relative_to(root) for root in roots) and not _exempt(source.resolve(), exempt)
        destination_metered = any(destination.parent.resolve().is_relative_to(root) for root in roots) and not _exempt(destination.resolve(), exempt)
        quota = _workspace_quota_bytes()
        if quota > 0 and destination_metered and not source_metered:
            size = _directory_sizes([source])[source][0] if source.is_dir() else source.stat().st_size
            if _quota_used_bytes() + writing_bytes + size > quota:
                raise HTTPException(status_code=413, detail="Harness workspace quota exceeded")
        _move_workspace_path(source, destination)
        return {"source": str(source), "destination": str(destination)}

    async with _workspace_upload_lock, _workspace_trash_lock:
        return await asyncio.to_thread(move)


@app.post("/files/trash/restore")
async def restore_workspace_entry(request: Request) -> dict[str, object]:
    _verify_terminal_key(request)
    body = await request.json()
    trash_id = body.get("trash_id") if isinstance(body, dict) else None
    if not isinstance(trash_id, str):
        raise HTTPException(status_code=400, detail="WangH trash id is required")
    async with _workspace_trash_lock:
        return await asyncio.to_thread(_restore_workspace_entry, trash_id, body.get("workspace_root"))


@app.api_route("/files/trash/download", methods=["GET", "HEAD"])
async def download_trash_entry(request: Request, trash_id: str, workspace_root: str):
    _verify_terminal_key(request)
    bucket = _trash_bucket(trash_id)
    try:
        metadata = json.loads((bucket / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Trash entry not found") from exc
    if not isinstance(metadata, dict) or metadata.get("purged_at"):
        raise HTTPException(status_code=404, detail="Trash entry not found")
    original = metadata.get("original_path")
    if not isinstance(original, str):
        raise HTTPException(status_code=404, detail="Trash entry not found")
    source, _ = _workspace_entry(original, workspace_root)
    payload = bucket / "payload"
    if bucket.is_symlink() or payload.is_symlink() or not payload.is_file():
        raise HTTPException(status_code=404, detail="Trash file not found")
    return FileResponse(payload, filename=source.name)


@app.post("/files/trash/purge")
async def purge_workspace_trash(request: Request) -> dict[str, int]:
    _verify_terminal_key(request)
    body = await request.json()
    trash_ids = body.get("trash_ids") if isinstance(body, dict) else None
    if trash_ids is not None and (
        not isinstance(trash_ids, list)
        or any(not isinstance(trash_id, str) for trash_id in trash_ids)
    ):
        raise HTTPException(status_code=400, detail="Invalid WangH trash ids")
    async with _workspace_trash_lock:
        return await asyncio.to_thread(_purge_trash_entries, trash_ids, body.get("workspace_root"))


@app.post("/files/compare")
async def compare_workspace_files(request: Request) -> StreamingResponse:
    """Carry cancellation through the executor proxy while comparison awaits headers."""
    _verify_terminal_key(request)
    body = await request.body()
    if len(body) > 32 * 1024:
        raise HTTPException(status_code=413, detail="Comparison request is too large")
    upstream_request = request.app.state.client.build_request(
        "POST", f"{TERMINAL_ORIGIN}/files/compare",
        headers=_request_headers(request, False), content=body,
    )
    send = asyncio.create_task(request.app.state.client.send(upstream_request, stream=True))

    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    disconnected = asyncio.create_task(wait_for_disconnect())
    forwarded = False
    try:
        done, _ = await asyncio.wait({send, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            raise HTTPException(status_code=499, detail="Comparison cancelled")
        response = await send
        forwarded = True
        return StreamingResponse(
            response.aiter_raw(), status_code=response.status_code,
            headers=_response_headers(response), background=BackgroundTask(response.aclose),
        )
    finally:
        disconnected.cancel()
        send.cancel()
        await asyncio.gather(send, disconnected, return_exceptions=True)
        if not forwarded and not send.cancelled() and send.exception() is None:
            await send.result().aclose()


@app.api_route(
    "/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def proxy_http(request: Request, path: str) -> StreamingResponse:
    normalized_path = path.strip("/")
    origin, relative, harness = _upstream(path)
    if harness:
        _verify_harness_headers(request.headers)
    else:
        _verify_terminal_headers(request.headers)
    if request.method == "POST" and normalized_path.startswith("agent/api/"):
        method = normalized_path.removeprefix("agent/api/")
        if method in _RECEIPT_METHODS:
            return await _proxy_harness_mutation(request, method)
    url = httpx.URL(f"{origin}/{relative}").copy_with(
        query=request.url.query.encode("utf-8")
    )
    stream_body = "transfer-encoding" in request.headers or request.headers.get("content-length", "0") != "0"
    upstream_request = request.app.state.client.build_request(
        request.method,
        url,
        headers=_request_headers(request, harness),
        content=request.stream() if stream_body else None,
    )
    try:
        response = await request.app.state.client.send(upstream_request, stream=True)
    except (httpx.ReadError, httpx.RemoteProtocolError) as error:
        if request.method not in {"GET", "HEAD"} or stream_body:
            raise HTTPException(status_code=502, detail="Execution service connection interrupted") from error
        # OpenTerminal can close an idle pooled connection before response headers.
        retry = request.app.state.client.build_request(request.method, url, headers=_request_headers(request, harness))
        try:
            response = await request.app.state.client.send(retry, stream=True)
        except httpx.TransportError as retry_error:
            raise HTTPException(status_code=502, detail="Execution service connection interrupted") from retry_error
    return StreamingResponse(
        response.aiter_raw(),
        status_code=response.status_code,
        headers=_response_headers(response),
        background=BackgroundTask(response.aclose),
    )


def _websocket_headers(websocket: WebSocket, harness: bool) -> dict[str, str]:
    omitted = HOP_HEADERS | {
        "host",
        "origin",
        "sec-websocket-extensions",
        "sec-websocket-key",
        "sec-websocket-protocol",
        "sec-websocket-version",
    }
    headers = {
        key.decode("latin-1"): value.decode("latin-1")
        for key, value in websocket.scope.get("headers", [])
        if key.decode("latin-1").lower() not in omitted
    }
    if harness:
        headers.pop("authorization", None)
        headers.update({key: value for key, value in _harness_auth_headers().items() if key not in {"host", "origin"}})
    else:
        origin = websocket.headers.get("origin")
        if origin:
            headers["origin"] = origin
    return headers


async def _client_to_upstream(websocket: WebSocket, upstream) -> None:
    while True:
        message = await websocket.receive()
        message_type = message.get("type")
        if message_type == "websocket.disconnect":
            return
        if message.get("text") is not None:
            await upstream.send(message["text"])
        elif message.get("bytes") is not None:
            await upstream.send(message["bytes"])


async def _upstream_to_client(websocket: WebSocket, upstream) -> None:
    async for message in upstream:
        try:
            if isinstance(message, str):
                await websocket.send_text(message)
            else:
                await websocket.send_bytes(message)
        except RuntimeError as error:
            # The transport may close before Starlette observes the disconnect.
            if str(error) not in (
                'Cannot call "send" once a close message has been sent.',
                "Unexpected ASGI message 'websocket.send', after sending 'websocket.close' "
                "or response already completed.",
            ):
                raise
            return


@app.websocket("/{path:path}")
async def proxy_websocket(websocket: WebSocket, path: str) -> None:
    try:
        origin, relative, harness = _upstream(path)
    except HTTPException:
        await websocket.close(code=4404, reason="Route is not hosted here")
        return
    if harness:
        try:
            _verify_harness_headers(websocket.headers)
        except HTTPException:
            await websocket.close(code=4401, reason="Invalid or missing API key")
            return
    scheme = "ws" if origin.startswith("http://") else "wss"
    authority = origin.split("://", 1)[1]
    query = websocket.url.query
    url = f"{scheme}://{authority}/{relative}"
    if query:
        url = f"{url}?{query}"

    offered = websocket.headers.get("sec-websocket-protocol", "")
    subprotocols = [item.strip() for item in offered.split(",") if item.strip()]
    upstream_connected = False
    try:
        async with websocket_connect(
            url,
            origin=HARNESS_ORIGIN if harness else None,
            additional_headers=_websocket_headers(websocket, harness),
            subprotocols=subprotocols or None,
            compression=None,
            max_size=None if harness else WEBSOCKET_MAX_MESSAGE_BYTES,
            open_timeout=10,
        ) as upstream:
            upstream_connected = True
            await websocket.accept(subprotocol=upstream.subprotocol)
            tasks = {
                asyncio.create_task(_client_to_upstream(websocket, upstream)),
                asyncio.create_task(_upstream_to_client(websocket, upstream)),
            }
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                # Drain every result before propagating a transport failure;
                # both directions can fail during the same disconnect.
                results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                    raise result
    except (InvalidHandshake, ConnectionClosed, OSError, WebSocketDisconnect) as error:
        if harness and upstream_connected and isinstance(error, ConnectionClosed):
            sent_code = error.sent.code if error.sent else None
            received_code = error.rcvd.code if error.rcvd else None
            if sent_code not in {None, 1000, 1001} or received_code not in {None, 1000, 1001}:
                logger.warning(
                    "DSH WebSocket stream closed phase=gateway-to-dsh-stream "
                    "upstream_port=%s sent_code=%s received_code=%s",
                    urlsplit(origin).port, sent_code, received_code,
                )
        if harness and not upstream_connected and isinstance(error, (InvalidHandshake, OSError)):
            logger.warning(
                "DSH WebSocket upstream unavailable phase=gateway-to-dsh-handshake "
                "upstream_port=%s errno=%s error_type=%s status=%s",
                urlsplit(origin).port,
                error.errno if isinstance(error, OSError) else None,
                type(error).__name__,
                error.response.status_code if isinstance(error, InvalidStatus) else None,
            )
        with suppress(RuntimeError):
            if isinstance(error, InvalidHandshake):
                await websocket.close(code=1013, reason="Conversation runtime is starting")
            else:
                await websocket.close()
