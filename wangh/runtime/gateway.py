import asyncio
import base64
import errno
import hashlib
import hmac
import json
import os
import shutil
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator, NoReturn

import httpx
from fastapi import (
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from websockets.asyncio.client import connect as websocket_connect
from websockets.exceptions import ConnectionClosed


TERMINAL_ORIGIN = "http://127.0.0.1:8001"
HARNESS_ORIGIN = "http://127.0.0.1:8765"
HARNESS_EPOCH = str(uuid.uuid4())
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
        limits=httpx.Limits(max_connections=128, max_keepalive_connections=32),
    )
    try:
        yield
    finally:
        await app.state.client.aclose()


app = FastAPI(lifespan=lifespan)

UPLOAD_CHUNK_BYTES = 1024 * 1024
PROMPT_RECEIPT_LIMIT = 4096
PROMPT_HISTORY_PAGE_SIZE = 200
PROMPT_HISTORY_MAX_PAGES = 50
MUTATION_RECOVERY_GRACE_SECONDS = 2.0
MUTATION_RECOVERY_POLL_SECONDS = 0.2
_prompt_receipt_lock = asyncio.Lock()
_prompt_receipt_rpc_lock_guard = asyncio.Lock()
_prompt_receipt_rpc_locks: dict[str, tuple[asyncio.Lock, int]] = {}
_fork_receipt_lock = asyncio.Lock()
_workspace_upload_lock = asyncio.Lock()
_workspace_trash_lock = asyncio.Lock()
_prompt_receipts: dict[str, dict[str, object]] | None = None
_RECEIPT_METHODS = {"session.prompt", "session.fork"}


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
        relative = path[5:].lstrip("/")
        return HARNESS_ORIGIN, relative, True
    return TERMINAL_ORIGIN, path, False


def _request_headers(request: Request, harness: bool) -> dict[str, str]:
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in HOP_HEADERS and key.lower() != "host"
    }
    if harness:
        headers["host"] = "127.0.0.1:8765"
        if "origin" in headers:
            headers["origin"] = HARNESS_ORIGIN
    else:
        headers["host"] = "127.0.0.1:8001"
    return headers


def _response_headers(response: httpx.Response) -> dict[str, str]:
    return {
        key: value
        for key, value in response.headers.items()
        if key.lower() not in HOP_HEADERS
    }


async def _harness_ready(client: httpx.AsyncClient) -> bool:
    try:
        response = await client.post(
            f"{HARNESS_ORIGIN}/api/session.list",
            headers={
                "host": "127.0.0.1:8765",
                "origin": HARNESS_ORIGIN,
            },
            json={
                "type": "client-request",
                "rpcId": "wangh-health",
                "method": "session.list",
                "payload": {},
            },
            timeout=2,
        )
        return response.status_code == 200
    except httpx.HTTPError:
        return False


@app.get("/health")
async def health(request: Request) -> JSONResponse:
    terminal = False
    try:
        response = await request.app.state.client.get(
            f"{TERMINAL_ORIGIN}/health", timeout=2
        )
        terminal = response.status_code == 200
    except httpx.HTTPError:
        pass
    harness = await _harness_ready(request.app.state.client)
    ready = terminal and harness
    return JSONResponse(
        {
            "status": ready,
            "terminal": terminal,
            "harness": harness,
            "harness_epoch": HARNESS_EPOCH,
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


def _workspace_entry(value: str) -> tuple[Path, str]:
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
    return resolved, relative.as_posix()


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


def _trash_workspace_entry(path: str, trash_id: str) -> dict[str, object]:
    source, relative = _workspace_entry(path)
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


def _restore_workspace_entry(trash_id: str) -> dict[str, object]:
    bucket = _trash_bucket(trash_id)
    try:
        metadata = json.loads((bucket / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WangH trash entry not found",
        ) from exc
    original = metadata.get("original_path") if isinstance(metadata, dict) else None
    if not isinstance(original, str):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WangH trash metadata is invalid",
        )
    destination, relative = _workspace_entry(original)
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


def _purge_trash_entries(trash_ids: list[str] | None) -> dict[str, int]:
    root = _trash_root()
    if trash_ids is None:
        candidates = list(root.iterdir()) if root.exists() else []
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


def _workspace_used_bytes(root: Path) -> int:
    total = 0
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
                    except (FileNotFoundError, PermissionError):
                        continue
        except (FileNotFoundError, PermissionError):
            continue
    return total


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
    return "user-persistent" if scope == "user-persistent" else "workspace"


def _quota_accounting_root() -> Path:
    if _workspace_quota_scope() != "user-persistent":
        return _workspace_root()
    return Path(
        os.environ.get("AGENT_PERSISTENT_DATA_ROOT", "/home/user")
    ).resolve()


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
    accounting_root = _quota_accounting_root()
    if accounting_root == root:
        used_bytes = await asyncio.to_thread(_workspace_used_bytes, root)
        workspace_used_bytes = used_bytes
    else:
        used_bytes, workspace_used_bytes = await asyncio.gather(
            asyncio.to_thread(_workspace_used_bytes, accounting_root),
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


def _verify_terminal_key(request: Request) -> None:
    _verify_terminal_headers(request.headers)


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


def _completed_receipt_response(receipt: dict[str, object]) -> Response:
    try:
        content = base64.b64decode(str(receipt["body_b64"]))
        status_code = int(receipt["status"])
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
        "sessionId": session_id,
        "maxMessages": PROMPT_HISTORY_PAGE_SIZE,
    }
    if before_seq is not None:
        payload["beforeSeq"] = before_seq
    body = json.dumps(
        {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": "session.history",
            "payload": payload,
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
        f"{HARNESS_ORIGIN}/api/session.history",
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
            "method": "session.list",
            "payload": {},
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
        f"{HARNESS_ORIGIN}/api/session.list",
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

    request_hash = hashlib.sha256(body).hexdigest()
    method_lock = _fork_receipt_lock if method == "session.fork" else asyncio.Lock()
    async with method_lock, _prompt_receipt_rpc_lock(rpc_id):
        async with _prompt_receipt_lock:
            if _prompt_receipts is None:
                _prompt_receipts = await asyncio.to_thread(_read_prompt_receipts)
            cached = _prompt_receipts.get(rpc_id)

        if cached is not None:
            if cached.get("request_hash") != request_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Harness mutation rpcId was reused with a different request",
                )
            if cached.get("state") == "completed":
                return _completed_receipt_response(cached)
            if method == "session.prompt":
                payload = envelope.get("payload")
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
                            request, session_id, rpc_id
                        )
                    else:
                        accepted = await _prompt_exists_in_history(
                            request, session_id, rpc_id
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
                        rpc_id,
                        method,
                        request_hash,
                        _accepted_prompt_response(rpc_id),
                    )
            else:
                payload = envelope.get("payload")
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
        if method == "session.fork":
            if cached is not None and isinstance(cached.get("fork_children"), list):
                pending_receipt["fork_children"] = cached["fork_children"]
            else:
                payload = envelope.get("payload")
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
        await _persist_prompt_receipt(rpc_id, pending_receipt)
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
            rpc_id,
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
            headers=_response_headers(response),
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


async def _store_upload(
    directory: str,
    file: UploadFile,
) -> dict[str, str | int]:
    destination_directory, destination = _upload_destination(
        directory,
        file.filename or "upload",
    )
    temporary = destination_directory / f".{destination.name}.{uuid.uuid4().hex}.upload"
    handle = None
    written = 0
    quota_bytes = _workspace_quota_bytes()
    soft_quota = quota_bytes > 0 and not _workspace_has_hard_quota()
    used_bytes = (
        await asyncio.to_thread(_workspace_used_bytes, _quota_accounting_root())
        if soft_quota
        else 0
    )

    try:
        await asyncio.to_thread(
            destination_directory.mkdir,
            mode=0o700,
            parents=True,
            exist_ok=True,
        )
        handle = await asyncio.to_thread(open, temporary, "xb")
        while chunk := await file.read(UPLOAD_CHUNK_BYTES):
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
        if exc.errno in {errno.EDQUOT, errno.ENOSPC}:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Harness workspace quota exceeded",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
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


@app.post("/files/upload")
async def upload_file(
    request: Request,
    directory: str = Query(...),
    file: UploadFile = File(...),
) -> dict[str, str | int]:
    _verify_terminal_key(request)
    # Serialize gateway uploads so two concurrent streams cannot both pass the
    # same logical quota snapshot on hosts where XFS project quota is absent.
    async with _workspace_upload_lock:
        return await _store_upload(directory, file)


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
        return await asyncio.to_thread(_trash_workspace_entry, body["path"], trash_id)


@app.post("/files/trash/restore")
async def restore_workspace_entry(request: Request) -> dict[str, object]:
    _verify_terminal_key(request)
    body = await request.json()
    trash_id = body.get("trash_id") if isinstance(body, dict) else None
    if not isinstance(trash_id, str):
        raise HTTPException(status_code=400, detail="WangH trash id is required")
    async with _workspace_trash_lock:
        return await asyncio.to_thread(_restore_workspace_entry, trash_id)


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
        return await asyncio.to_thread(_purge_trash_entries, trash_ids)


@app.api_route(
    "/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def proxy_http(request: Request, path: str) -> StreamingResponse:
    _verify_terminal_key(request)
    normalized_path = path.strip("/")
    if request.method == "POST" and normalized_path.startswith("agent/api/"):
        method = normalized_path.removeprefix("agent/api/")
        if method in _RECEIPT_METHODS:
            return await _proxy_harness_mutation(request, method)
    origin, relative, harness = _upstream(path)
    url = httpx.URL(f"{origin}/{relative}").copy_with(
        query=request.url.query.encode("utf-8")
    )
    upstream_request = request.app.state.client.build_request(
        request.method,
        url,
        headers=_request_headers(request, harness),
        content=request.stream(),
    )
    response = await request.app.state.client.send(upstream_request, stream=True)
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
    if not harness:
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
        if isinstance(message, str):
            await websocket.send_text(message)
        else:
            await websocket.send_bytes(message)


@app.websocket("/{path:path}")
async def proxy_websocket(websocket: WebSocket, path: str) -> None:
    origin, relative, harness = _upstream(path)
    if harness:
        try:
            _verify_terminal_headers(websocket.headers)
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
    try:
        async with websocket_connect(
            url,
            origin=HARNESS_ORIGIN if harness else None,
            additional_headers=_websocket_headers(websocket, harness),
            subprotocols=subprotocols or None,
            compression=None,
            open_timeout=10,
        ) as upstream:
            await websocket.accept(subprotocol=upstream.subprotocol)
            tasks = {
                asyncio.create_task(_client_to_upstream(websocket, upstream)),
                asyncio.create_task(_upstream_to_client(websocket, upstream)),
            }
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            for task in pending:
                with suppress(asyncio.CancelledError):
                    await task
            for task in done:
                task.result()
    except (ConnectionClosed, OSError, TimeoutError, WebSocketDisconnect):
        with suppress(RuntimeError):
            await websocket.close()
