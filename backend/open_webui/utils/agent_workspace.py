import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from open_webui.env import (
    AGENT_MAX_CONCURRENT_JOBS_PER_USER,
    AGENT_SHARED_CPU_CORES,
    AGENT_SHARED_MEMORY_BYTES,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_WORKSPACE_QUOTA_BYTES,
    AGENT_WORKSPACE_QUOTA_MODE,
    AGENT_WORKSPACE_ROOT,
    AGENT_WORKSPACE_USAGE_CACHE_TTL_SECONDS,
    AGENT_WORKSPACE_XFS_MOUNT,
)

WORKSPACE_METADATA_VERSION = 1
_workspace_usage_cache: dict[str, tuple[float, int]] = {}
_workspace_usage_cache_lock = threading.Lock()


class WorkspaceQuotaExceeded(RuntimeError):
    pass


def workspace_key(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()


def workspace_project_id(user_id: str) -> int:
    return 100_000 + (int(workspace_key(user_id)[:8], 16) % 2_000_000_000)


def workspace_path(user_id: str) -> Path:
    return AGENT_WORKSPACE_ROOT / workspace_key(user_id)


def agent_terminal_base_url(connection: dict) -> str:
    base_url = str(connection.get("url") or "").rstrip("/")
    config = connection.get("config") or {}
    if not isinstance(config, dict):
        return base_url
    configured_policy = str(config.get("agent_policy_id") or "").strip()
    if not config.get("agent_policy_enabled"):
        return base_url
    policy_id = configured_policy or AGENT_TERMINAL_POLICY_ID
    return f"{base_url}/p/{quote(policy_id, safe='')}"


def _read_metadata(path: Path) -> dict:
    try:
        value = json.loads(
            (path / ".wanglab-workspace.json").read_text(encoding="utf-8")
        )
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _write_metadata(
    path: Path,
    user_id: str,
    *,
    quota_enforced: bool,
    quota_reason: str,
) -> None:
    metadata_path = path / ".wanglab-workspace.json"
    current = _read_metadata(path)
    data = {
        "version": WORKSPACE_METADATA_VERSION,
        "workspace_id": workspace_key(user_id),
        "project_id": workspace_project_id(user_id),
        "quota_bytes": AGENT_WORKSPACE_QUOTA_BYTES,
        "quota_enforced": quota_enforced,
        "quota_reason": quota_reason,
        "created_at": current.get("created_at", int(time.time())),
    }
    if current == data:
        return

    temporary = metadata_path.with_suffix(f".tmp-{os.getpid()}-{uuid.uuid4().hex}")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=True, separators=(",", ":"))
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, metadata_path)
    directory_fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _mount_info(path: Path) -> tuple[str, set[str]]:
    resolved = path.resolve()
    best_mount = Path("/")
    best_type = ""
    best_options: set[str] = set()
    try:
        for line in (
            Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
        ):
            left, right = line.split(" - ", 1)
            left_parts = left.split()
            right_parts = right.split()
            mount = Path(left_parts[4].replace("\\040", " "))
            try:
                resolved.relative_to(mount)
            except ValueError:
                continue
            if len(str(mount)) >= len(str(best_mount)):
                best_mount = mount
                best_type = right_parts[0]
                best_options = set(left_parts[5].split(",")) | set(
                    right_parts[2].split(",")
                )
    except (OSError, ValueError, IndexError):
        return "", set()
    return best_type, best_options


def _apply_xfs_project_quota(path: Path, user_id: str) -> tuple[bool, str]:
    mount = (
        Path(AGENT_WORKSPACE_XFS_MOUNT).resolve()
        if AGENT_WORKSPACE_XFS_MOUNT
        else AGENT_WORKSPACE_ROOT.resolve()
    )
    fs_type, options = _mount_info(path)
    if fs_type != "xfs" or not ({"pquota", "prjquota"} & options):
        return False, "workspace filesystem is not XFS with project quotas"
    xfs_io = shutil.which("xfs_io")
    xfs_quota = shutil.which("xfs_quota")
    if not xfs_io or not xfs_quota:
        return False, "xfsprogs is not installed"

    project_id = workspace_project_id(user_id)
    quota = AGENT_WORKSPACE_QUOTA_BYTES
    try:
        subprocess.run(
            [xfs_io, "-x", "-c", f"chproj -R {project_id}", str(path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        subprocess.run(
            [
                xfs_quota,
                "-x",
                "-c",
                f"limit -p bsoft={quota} bhard={quota} {project_id}",
                str(mount),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    return True, "xfs project quota"


def _metadata_quota_is_current(path: Path, user_id: str) -> bool:
    metadata = _read_metadata(path)
    if not metadata.get("quota_enforced"):
        return False
    if metadata.get("project_id") != workspace_project_id(user_id):
        return False
    if metadata.get("quota_bytes") != AGENT_WORKSPACE_QUOTA_BYTES:
        return False
    fs_type, options = _mount_info(path)
    return fs_type == "xfs" and bool({"pquota", "prjquota"} & options)


def _quota_number(value: str) -> float:
    value = value.strip().lower()
    multipliers = {"k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}
    try:
        if value and value[-1] in multipliers:
            return float(value[:-1]) * multipliers[value[-1]]
        return float(value)
    except ValueError:
        return 0


def _project_quota_status(path: Path, user_id: str) -> tuple[bool, str]:
    mount = (
        Path(AGENT_WORKSPACE_XFS_MOUNT).resolve()
        if AGENT_WORKSPACE_XFS_MOUNT
        else AGENT_WORKSPACE_ROOT.resolve()
    )
    fs_type, options = _mount_info(path)
    if fs_type != "xfs" or not ({"pquota", "prjquota"} & options):
        return False, "workspace filesystem is not XFS with project quotas"
    xfs_quota = shutil.which("xfs_quota")
    if not xfs_quota:
        return False, "xfsprogs is not installed"
    try:
        report = subprocess.run(
            [xfs_quota, "-x", "-c", "report -p -n -b", str(mount)],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)

    project_id = str(workspace_project_id(user_id))
    for line in report.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[0].lstrip("#") != project_id:
            continue
        if _quota_number(fields[3]) > 0:
            return True, "xfs project quota"
        return False, "project exists without a hard block limit"
    return False, "project quota entry was not found"


def ensure_workspace(user_id: str) -> Path:
    AGENT_WORKSPACE_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = workspace_path(user_id)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    enforced = _metadata_quota_is_current(path, user_id)
    reason = "xfs project quota" if enforced else "quota has not been applied"
    if AGENT_WORKSPACE_QUOTA_MODE in {"auto", "xfs"}:
        if not enforced:
            enforced, reason = _apply_xfs_project_quota(path, user_id)
        if AGENT_WORKSPACE_QUOTA_MODE == "xfs" and not enforced:
            raise RuntimeError(f"Unable to enforce workspace quota: {reason}")
    elif AGENT_WORKSPACE_QUOTA_MODE == "off":
        reason = "workspace quota is disabled"
    _write_metadata(
        path,
        user_id,
        quota_enforced=enforced,
        quota_reason=reason,
    )
    return path


def workspace_usage_bytes(user_id: str, *, cached: bool = False) -> int:
    path = ensure_workspace(user_id)
    cache_key = str(path)
    now = time.monotonic()
    if cached and AGENT_WORKSPACE_USAGE_CACHE_TTL_SECONDS > 0:
        with _workspace_usage_cache_lock:
            cached_value = _workspace_usage_cache.get(cache_key)
        if (
            cached_value
            and now - cached_value[0] < AGENT_WORKSPACE_USAGE_CACHE_TTL_SECONDS
        ):
            return cached_value[1]

    total = 0
    pending = [path]
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                except FileNotFoundError:
                    continue
    if cached and AGENT_WORKSPACE_USAGE_CACHE_TTL_SECONDS > 0:
        with _workspace_usage_cache_lock:
            _workspace_usage_cache[cache_key] = (time.monotonic(), total)
    return total


def assert_workspace_capacity(user_id: str, incoming_bytes: int = 0) -> int:
    used = workspace_usage_bytes(user_id)
    if used + max(0, incoming_bytes) > AGENT_WORKSPACE_QUOTA_BYTES:
        raise WorkspaceQuotaExceeded(
            f"Workspace quota exceeded ({used + max(0, incoming_bytes)} > {AGENT_WORKSPACE_QUOTA_BYTES})"
        )
    return used


def workspace_limits() -> dict:
    return {
        "workspace_quota_bytes": AGENT_WORKSPACE_QUOTA_BYTES,
        "cpu_cores": AGENT_USER_CPU_CORES,
        "memory_bytes": AGENT_USER_MEMORY_BYTES,
        "max_concurrent_jobs": AGENT_MAX_CONCURRENT_JOBS_PER_USER,
        "shared_cpu_cores": AGENT_SHARED_CPU_CORES,
        "shared_memory_bytes": AGENT_SHARED_MEMORY_BYTES,
    }


def workspace_headers(
    user_id: str,
    *,
    identity_user_id: Optional[str] = None,
    run_id: Optional[str] = None,
    job_id: Optional[str] = None,
    session_id: Optional[str] = None,
    context_id: Optional[str] = None,
) -> dict[str, str]:
    ensure_workspace(user_id)
    headers = {
        "X-User-Id": identity_user_id or workspace_key(user_id),
        "X-Workspace-Id": workspace_key(user_id),
        "X-Workspace-Quota-Bytes": str(AGENT_WORKSPACE_QUOTA_BYTES),
        "X-Agent-CPU-Cores": str(AGENT_USER_CPU_CORES),
        "X-Agent-Memory-Bytes": str(AGENT_USER_MEMORY_BYTES),
        "X-Agent-Max-Concurrent-Jobs": str(AGENT_MAX_CONCURRENT_JOBS_PER_USER),
        "X-Terminal-Context-Id": context_id or "default",
    }
    if run_id:
        headers["X-Agent-Run-Id"] = run_id
    if job_id:
        headers["X-Agent-Job-Id"] = job_id
    if session_id:
        headers["X-Session-Id"] = session_id
    return headers


def workspace_status(user_id: str) -> dict:
    path = ensure_workspace(user_id)
    used_bytes = workspace_usage_bytes(user_id, cached=True)
    hard_quota, quota_reason = _project_quota_status(path, user_id)
    if hard_quota and not _metadata_quota_is_current(path, user_id):
        _write_metadata(
            path,
            user_id,
            quota_enforced=True,
            quota_reason=quota_reason,
        )
    pool = shutil.disk_usage(AGENT_WORKSPACE_ROOT)
    return {
        "id": workspace_key(user_id),
        "project_id": workspace_project_id(user_id),
        "used_bytes": used_bytes,
        "quota_bytes": AGENT_WORKSPACE_QUOTA_BYTES,
        "available_bytes": max(0, AGENT_WORKSPACE_QUOTA_BYTES - used_bytes),
        "hard_quota": hard_quota,
        "quota_reason": quota_reason,
        "pool": {
            "total_bytes": pool.total,
            "used_bytes": pool.used,
            "available_bytes": pool.free,
        },
        "limits": workspace_limits(),
    }
