"""Docker backend — provisions Open Terminal inside containers via aiodocker."""

import asyncio
import fcntl
import hashlib
import heapq
import json
import logging
import math
import os
import posixpath
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import time
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import aiodocker
import httpx

from terminals.backends.base import Backend, ProvisioningError
from terminals.config import settings
from terminals.utils.context import (
    CONTEXT_HASH_LABEL,
    CONTEXT_ID_ANNOTATION,
    CONTEXT_TYPE_LABEL,
    DEFAULT_CONTEXT_ID,
    context_hash,
    normalize_context_id,
)
from terminals.utils.env import build_terminal_env
from terminals.utils.image_pull import ensure_docker_image
from terminals.utils.docker_mounts import parse_docker_mounts
from terminals.utils.network_profiles import resolve_network_profile
from terminals.utils.parsing import parse_cpu_nanos, parse_memory, parse_size

log = logging.getLogger(__name__)

_DEFAULT_INSTANCE_NAMESPACE = "terminals"
_INSTANCE_NAMESPACE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
_MANAGED_BY_LABEL = "app.kubernetes.io/managed-by"
_DNS_SAFE = re.compile(r"[^a-z0-9-]")
_QUIET_LOG_LEVELS = {"WARNING", "ERROR", "CRITICAL"}
_AGENT_STORAGE_MODE = "workspace"
GPU_TERMINAL_POLICY = "@gpu"
_GPU_DEVICE_LABEL = "openwebui.com/terminal-gpu"
_GPU_SOURCE_POLICY_LABEL = "openwebui.com/terminal-gpu-policy"
_NVIDIA_GPU_UUID = re.compile(r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_GPU_LEASE_LIMIT = 3
_GPU_MEMORY_LIMIT = "8g"
_AGENT_QUOTA_SCOPE_WORKSPACE = "workspace"
_AGENT_QUOTA_SCOPE_PERSISTENT = "user-persistent"
_AGENT_QUOTA_SCOPE_PROJECTS = "projects"
_AGENT_QUOTA_SCOPES = {
    _AGENT_QUOTA_SCOPE_WORKSPACE,
    _AGENT_QUOTA_SCOPE_PERSISTENT,
    _AGENT_QUOTA_SCOPE_PROJECTS,
}
_DEFAULT_AGENT_CGROUP_PARENT = "/wanglabai-harness"
_CAP_SYS_ADMIN = 21
_PROJECT_ID_MIN = 100_000
_PROJECT_ID_MAX = 2_000_099_999
_QUOTA_MODES = {"required", "auto", "off"}
_XFS_TOOL_PATHS = {
    "xfs_quota": ("/usr/sbin/xfs_quota", "/sbin/xfs_quota", "/usr/bin/xfs_quota"),
    "xfs_io": ("/usr/sbin/xfs_io", "/sbin/xfs_io", "/usr/bin/xfs_io"),
}


@dataclass(frozen=True)
class _WorkspaceQuotaState:
    project_id: int | None
    quota_bytes: int
    hard_quota: bool
    # Propagated to the Agent gateway so status/upload accounting matches the
    # kernel quota boundary.
    scope: str = _AGENT_QUOTA_SCOPE_WORKSPACE


def _instance_namespace() -> str:
    namespace = os.environ.get(
        "TERMINALS_INSTANCE_NAMESPACE", _DEFAULT_INSTANCE_NAMESPACE
    ).strip().lower()
    if not _INSTANCE_NAMESPACE_PATTERN.fullmatch(namespace):
        raise RuntimeError(
            "TERMINALS_INSTANCE_NAMESPACE must be 1-32 lowercase letters, "
            "numbers, dots, dashes, or underscores"
        )
    return namespace


def _agent_user_key(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()


def _agent_data_root() -> Path:
    return Path(
        os.environ.get(
            "TERMINALS_AGENT_DATA_DIR",
            str(Path(settings.docker_data_dir) / "agent-data"),
        )
    ).resolve()


def _agent_project_id(user_id: str) -> int:
    """Allocate one stable, collision-free XFS project ID per workspace."""
    user_key = _agent_user_key(user_id)
    span = _PROJECT_ID_MAX - _PROJECT_ID_MIN + 1
    candidate = _PROJECT_ID_MIN + (int(user_key[:8], 16) % span)
    data_root = _agent_data_root()
    data_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    registry_path = data_root / "project-ids.json"
    lock_path = data_root / ".project-ids.lock"

    with lock_path.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            if registry_path.exists():
                value = json.loads(registry_path.read_text(encoding="utf-8"))
                if not isinstance(value, dict):
                    raise RuntimeError("Agent project ID registry is invalid")
                assignments = {
                    str(key): int(project_id) for key, project_id in value.items()
                }
            else:
                assignments = {}
            if len(set(assignments.values())) != len(assignments):
                raise RuntimeError("Agent project ID registry contains a collision")
            if any(
                not _PROJECT_ID_MIN <= project_id <= _PROJECT_ID_MAX
                for project_id in assignments.values()
            ):
                raise RuntimeError("Agent project ID registry contains an invalid ID")
            existing = assignments.get(user_key)
            if existing is not None:
                return existing

            occupied = set(assignments.values())
            start = candidate
            while candidate in occupied:
                candidate = _PROJECT_ID_MIN + ((candidate - _PROJECT_ID_MIN + 1) % span)
                if candidate == start:
                    raise RuntimeError("Agent project ID space is exhausted")
            assignments[user_key] = candidate
            temporary = registry_path.with_name(
                f".{registry_path.name}.{os.getpid()}.tmp"
            )
            temporary.write_text(
                json.dumps(assignments, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            temporary.chmod(0o600)
            os.replace(temporary, registry_path)
            return candidate
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Unable to allocate Agent project ID: {exc}") from exc
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _agent_workspace_path(user_id: str) -> Path:
    data_root = _agent_data_root()
    workspace_root = Path(
        os.environ.get(
            "TERMINALS_AGENT_WORKSPACE_DIR",
            str(data_root / "workspaces"),
        )
    )
    return (workspace_root / _agent_user_key(user_id)).resolve()


_TRASH_RETENTION_MS = 30 * 24 * 60 * 60 * 1000
_TRASH_BATCH_SIZE = 32


@contextmanager
def _locked_agent_trash(root: Path):
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        descriptor = os.open(".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(descriptor, "a+") as lock:
            owner = os.fstat(directory)
            if os.fstat(lock.fileno()).st_uid != owner.st_uid:
                os.fchown(lock.fileno(), owner.st_uid, owner.st_gid)
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            yield directory
    finally:
        os.close(directory)


def _read_trash_metadata(directory: int) -> dict:
    descriptor = os.open("metadata.json", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(descriptor, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Invalid trash metadata file")
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError("Trash metadata is too large")
    metadata = json.loads(raw)
    if not isinstance(metadata, dict):
        raise ValueError("Invalid trash metadata")
    original = metadata.get("original_path")
    if not isinstance(original, str) or not original or original.startswith("/") or any(
        part in {"", ".", ".."} for part in original.split("/")
    ) or original.split("/")[0] == ".wangh-trash" or "\x00" in original:
        raise ValueError("Invalid original trash path")
    if type(metadata.get("deleted_at")) is not int or metadata["deleted_at"] <= 0:
        raise ValueError("Invalid trash deletion time")
    return metadata


def _write_purge_receipt(directory: int, metadata: dict) -> None:
    descriptor = os.open(".retention.json.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    with os.fdopen(descriptor, "w", encoding="utf-8") as target:
        owner = os.fstat(directory)
        if os.fstat(target.fileno()).st_uid != owner.st_uid:
            os.fchown(target.fileno(), owner.st_uid, owner.st_gid)
        json.dump(metadata, target, ensure_ascii=True, separators=(",", ":"))
        target.flush()
        os.fsync(target.fileno())
    os.replace(".retention.json.tmp", "metadata.json", src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


_ORPHAN_PARENTS = (".folders", ".wangh/chats")
_ORPHAN_LIST_LIMIT = 4000
_ORPHAN_PATH = re.compile(r"(?:\.folders|\.wangh/chats)/[^/\x00]+")


def _maintain_agent_orphans(user_id: str, operation: str, *, paths: list[str] | None = None) -> dict:
    """List or recycle top-level folder/conversation directories without the executor.

    The backend decides which directories no live chat, folder or file still
    uses. Recycling moves each directory into the owner's recycle bin with the
    executor's metadata format, so restore and the 30-day purge apply as usual.
    """
    workspace = _agent_workspace_path(user_id)
    if operation == "list":
        found = []
        for parent in _ORPHAN_PARENTS:
            try:
                with os.scandir(workspace / parent) as children:
                    for entry in children:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        found.append({"path": f"{parent}/{entry.name}",
                                      "modified": int(entry.stat(follow_symlinks=False).st_mtime * 1000)})
                        if len(found) >= _ORPHAN_LIST_LIMIT:
                            return {"entries": found, "truncated": True}
            except FileNotFoundError:
                continue
        return {"entries": found, "truncated": False}
    if operation != "recycle" or not isinstance(paths, list) or len(paths) > _TRASH_BATCH_SIZE:
        raise ValueError("Invalid orphan maintenance operation")
    trash = workspace / ".wangh-trash"
    owner = os.stat(workspace)
    trash.mkdir(mode=0o700, exist_ok=True)
    os.chown(trash, owner.st_uid, owner.st_gid)
    recycled = []
    with _locked_agent_trash(trash):
        for path in paths:
            if not isinstance(path, str) or not _ORPHAN_PATH.fullmatch(path) or path.rsplit("/", 1)[1] in {".", ".."}:
                raise ValueError("Invalid orphan directory")
            source = workspace / path
            if source.is_symlink() or not source.is_dir() or source.parent.resolve() != (workspace / path.rsplit("/", 1)[0]).resolve() \
                    or not source.parent.resolve().is_relative_to(workspace):
                continue
            trash_id = secrets.token_hex(16)
            bucket = trash / trash_id
            bucket.mkdir(mode=0o700)
            try:
                metadata = {"version": 1, "trash_id": trash_id, "original_path": path,
                            "type": "directory", "deleted_at": int(time.time() * 1000)}
                (bucket / "metadata.json").write_text(
                    json.dumps(metadata, ensure_ascii=True, sort_keys=True, separators=(",", ":")), encoding="utf-8")
                os.replace(source, bucket / "payload")
            except BaseException:
                shutil.rmtree(bucket, ignore_errors=True)
                raise
            for item in (bucket, bucket / "metadata.json"):
                os.chown(item, owner.st_uid, owner.st_gid)
            recycled.append({"path": path, "trash_id": trash_id})
    return {"recycled": recycled}


def _maintain_agent_trash(user_id: str, operation: str, *, after: str = "", entries: list[dict] | None = None) -> dict:
    """Maintain recycled bytes without starting the owner's executor."""
    root = _agent_workspace_path(user_id) / ".wangh-trash"
    cutoff = int(time.time() * 1000) - _TRASH_RETENTION_MS
    if operation == "list":
        try:
            with _locked_agent_trash(root) as directory, os.scandir(directory) as children:
                names = heapq.nsmallest(_TRASH_BATCH_SIZE + 1, (
                    entry.name for entry in children
                    if re.fullmatch(r"[0-9a-f]{32}", entry.name) and entry.name > after
                    and entry.is_dir(follow_symlinks=False)
                ))
                found = []
                for name in names[:_TRASH_BATCH_SIZE]:
                    bucket = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    try:
                        try:
                            metadata = _read_trash_metadata(bucket)
                        except (OSError, ValueError):
                            log.warning("Skipping invalid trash metadata %s", name)
                            continue
                        if metadata["deleted_at"] <= cutoff:
                            found.append({"trash_id": name, **{key: metadata[key] for key in ("original_path", "deleted_at")},
                                          "purged": bool(metadata.get("purged_at"))})
                    finally:
                        os.close(bucket)
                return {"entries": found, "cursor": names[_TRASH_BATCH_SIZE - 1] if len(names) > _TRASH_BATCH_SIZE else None}
        except FileNotFoundError:
            return {"entries": [], "cursor": None}

    if operation not in {"purge", "ack"} or entries is None or len(entries) > _TRASH_BATCH_SIZE:
        raise ValueError("Invalid trash maintenance operation")
    completed = []
    for entry in entries:
        name = entry.get("trash_id")
        if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{32}", name):
            raise ValueError("Invalid trash id")
        # Lock one entry at a time so restore/upload UI operations can proceed
        # between background deletions. Directory descriptors prevent link escapes.
        try:
            with _locked_agent_trash(root) as directory:
                bucket = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                try:
                    metadata = _read_trash_metadata(bucket)
                    if operation == "ack":
                        if not metadata.get("purged_at"):
                            continue
                        try:
                            os.stat("payload", dir_fd=bucket, follow_symlinks=False)
                        except FileNotFoundError:
                            shutil.rmtree(name, dir_fd=directory)
                            completed.append(name)
                        continue
                    if metadata["deleted_at"] > cutoff or any(
                        entry.get(key) != metadata[key] for key in ("original_path", "deleted_at")
                    ):
                        continue
                    if not metadata.get("purged_at"):
                        _write_purge_receipt(bucket, {**metadata, "purged_at": int(time.time() * 1000)})
                    try:
                        mode = os.stat("payload", dir_fd=bucket, follow_symlinks=False).st_mode
                    except FileNotFoundError:
                        pass
                    else:
                        if stat.S_ISDIR(mode):
                            shutil.rmtree("payload", dir_fd=bucket)
                        else:
                            os.unlink("payload", dir_fd=bucket)
                    completed.append(name)
                finally:
                    os.close(bucket)
        except FileNotFoundError:
            # Restored entries are absent and must never release ledger quota.
            continue
    return {"completed": completed}


def _agent_home_path(user_id: str) -> Path:
    """Return the persistent per-user HOME directory on the candidate disk.

    OpenTerminal seeds ``~/.local``, shells create dotfiles, and language tools
    may use XDG caches. The workspace remains a separate bind mount for path
    isolation; in ``user-persistent`` scope HOME and the workspace share one
    XFS project id and one hard limit.
    """
    return (_agent_data_root() / "homes" / _agent_user_key(user_id)).resolve()


def _agent_quota_scope() -> str:
    """Named workspaces share a quota; default chats and HOME are unmetered."""
    value = os.environ.get(
        "TERMINALS_AGENT_QUOTA_SCOPE", _AGENT_QUOTA_SCOPE_PROJECTS
    ).strip().lower()
    if value not in _AGENT_QUOTA_SCOPES:
        raise RuntimeError(
            "TERMINALS_AGENT_QUOTA_SCOPE must be one of: projects, workspace, user-persistent"
        )
    return value


def _agent_quota_paths(user_id: str) -> tuple[Path, ...]:
    workspace_dir = _agent_workspace_path(user_id)
    if _agent_quota_scope() == _AGENT_QUOTA_SCOPE_PROJECTS:
        return (workspace_dir / ".projects", workspace_dir / ".folders")
    if _agent_quota_scope() == _AGENT_QUOTA_SCOPE_WORKSPACE:
        return (workspace_dir,)
    return (_agent_home_path(user_id), workspace_dir)


def _agent_container_owner() -> tuple[int, int]:
    try:
        uid = int(os.environ.get("TERMINALS_AGENT_CONTAINER_UID", "1000"))
        gid = int(os.environ.get("TERMINALS_AGENT_CONTAINER_GID", "1000"))
    except ValueError as exc:
        raise RuntimeError("Agent container UID and GID must be integers") from exc
    if uid < 0 or gid < 0:
        raise RuntimeError("Agent container UID and GID must be non-negative")
    return uid, gid


def _prepare_agent_directory(path: Path, uid: int, gid: int) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    current = path.stat()
    if current.st_uid != uid or current.st_gid != gid:
        os.chown(path, uid, gid)
    path.chmod(0o700)


def _repair_agent_trash_ownership(workspace: Path, uid: int, gid: int) -> None:
    """Restore executor access to trash left by old root-run import repairs."""
    root = workspace / ".wangh-trash"
    if not root.exists():
        return
    with _locked_agent_trash(root) as directory:
        def repair(fd: int, *, recursive: bool = False) -> None:
            if os.fstat(fd).st_uid == 0:
                os.fchown(fd, uid, gid)
            with os.scandir(fd) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if not recursive and info.st_uid != 0:
                            continue
                        child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                        try:
                            repair(child, recursive=True)
                        finally:
                            os.close(child)
                    elif info.st_uid == 0 and stat.S_ISREG(info.st_mode):
                        os.chown(entry.name, uid, gid, dir_fd=fd, follow_symlinks=False)
        repair(directory)


def _mount_info(path: Path) -> tuple[Path, str, set[str]]:
    resolved = path.resolve()
    best_mount = Path("/")
    best_type = ""
    best_options: set[str] = set()
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
        for line in lines:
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
        return Path("/"), "", set()
    return best_mount, best_type, best_options


def _has_effective_capability(capability: int) -> bool | None:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("CapEff:"):
                effective = int(line.split(":", 1)[1].strip(), 16)
                return bool(effective & (1 << capability))
    except (OSError, ValueError):
        return None
    return None


def _find_xfs_tool(name: str) -> str | None:
    """Resolve XFS tools even when the service PATH omits ``/usr/sbin``."""
    resolved = shutil.which(name)
    if resolved:
        return resolved
    for candidate in _XFS_TOOL_PATHS.get(name, ()):
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def _run_xfs_command(binary: str, command: str, mount: Path) -> str:
    """Run one xfsprogs command and reject its documented silent failures."""
    result = subprocess.run(
        [binary, "-x", "-c", command, str(mount)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    # ``project -s`` recursively walks the DSH profile tree.  Its node_modules
    # contains symlinks and xfs_quota reports each one as ``skipping special
    # file`` on stderr even though the operation succeeds (return code 0).
    # Keep rejecting every other diagnostic: xfs_quota also returns zero for
    # failures such as a missing device, so silently swallowing stderr would
    # turn a required hard quota into an unenforced one.
    meaningful_stderr = "\n".join(
        line
        for line in stderr.splitlines()
        if "xfs_quota: skipping special file " not in line
    ).strip()
    if result.returncode != 0 or meaningful_stderr:
        detail = (meaningful_stderr or stdout.strip() or "unknown xfsprogs error")
        raise RuntimeError(f"{binary} {command!r} failed: {detail}")
    return stdout


def _read_project_id(xfs_io: str, path: Path) -> int:
    result = subprocess.run(
        [xfs_io, "-c", "stat", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    if result.returncode != 0 or stderr.strip():
        detail = (stderr.strip() or stdout.strip() or "unknown xfs_io error")
        raise RuntimeError(f"Unable to inspect XFS project id: {detail}")
    match = re.search(r"fsxattr\.projid\s*=\s*(\d+)", stdout)
    if match is None:
        raise RuntimeError(f"Unable to read XFS project id for {path}")
    return int(match.group(1))


def _verify_project_id(xfs_io: str, path: Path, project_id: int) -> None:
    actual = _read_project_id(xfs_io, path)
    if actual != project_id:
        raise RuntimeError(
            f"XFS project id verification failed for {path}: "
            f"expected {project_id}, got {actual}"
        )


def _verify_project_limit(
    xfs_quota: str, mount: Path, project_id: int, quota_bytes: int
) -> None:
    output = _run_xfs_command(
        xfs_quota,
        f"quota -p -v -n {project_id}",
        mount,
    )
    # xfs_quota reports quota values in 1 KiB blocks.  Accept a rounded-up
    # value, but reject zero/unlimited values and any smaller hard limit.
    expected_blocks = math.ceil(quota_bytes / 1024)
    row = None
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4 or not fields[0].startswith("/"):
            continue
        try:
            used, soft, hard = (int(fields[1]), int(fields[2]), int(fields[3]))
        except ValueError:
            continue
        row = (used, soft, hard)
        break
    if row is None:
        raise RuntimeError(
            f"XFS quota report did not contain project {project_id}"
        )
    _used, soft, hard = row
    if soft < expected_blocks or hard < expected_blocks:
        raise RuntimeError(
            f"XFS project {project_id} limit is too small: "
            f"soft={soft}, hard={hard}, expected>={expected_blocks}"
        )


def _workspace_quota_mode() -> str:
    mode = os.environ.get("TERMINALS_AGENT_WORKSPACE_QUOTA_MODE", "required").strip().lower()
    if mode not in _QUOTA_MODES:
        raise RuntimeError(
            "TERMINALS_AGENT_WORKSPACE_QUOTA_MODE must be one of: "
            "required, auto, off"
        )
    return mode


def _apply_workspace_quota(
    path: Path | tuple[Path, ...], user_id: str, quota_bytes: int
) -> _WorkspaceQuotaState:
    paths = tuple(path) if isinstance(path, (tuple, list)) else (path,)
    paths = tuple(Path(item).resolve() for item in paths)
    if not paths:
        raise RuntimeError("Agent quota requires at least one persistent path")
    mount, fs_type, options = _mount_info(paths[0])
    if fs_type != "xfs" or not ({"pquota", "prjquota"} & options):
        raise RuntimeError(
            f"{paths[0]} is not on XFS mounted with project quotas"
        )
    for candidate in paths[1:]:
        candidate_mount, candidate_type, candidate_options = _mount_info(candidate)
        if (
            candidate_mount != mount
            or candidate_type != "xfs"
            or not ({"pquota", "prjquota"} & candidate_options)
        ):
            raise RuntimeError(
                f"{candidate} is not on the same XFS project-quota mount as {paths[0]}"
            )
    xfs_quota = _find_xfs_tool("xfs_quota")
    if not xfs_quota:
        raise RuntimeError("xfsprogs is required for Agent persistent-data quotas")
    xfs_io = _find_xfs_tool("xfs_io")
    if not xfs_io:
        raise RuntimeError(
            "xfsprogs xfs_io is required to verify Agent persistent-data quotas"
        )
    if _has_effective_capability(_CAP_SYS_ADMIN) is False:
        raise RuntimeError(
            "The Terminals service requires CAP_SYS_ADMIN to manage XFS project quotas"
        )

    project_id = _agent_project_id(user_id)
    if _agent_quota_scope() == _AGENT_QUOTA_SCOPE_PROJECTS:
        workspace = _agent_workspace_path(user_id)
        for unmetered in (_agent_home_path(user_id), workspace):
            previous = _read_project_id(xfs_io, unmetered)
            if previous == 0:
                continue
            if previous != project_id:
                raise RuntimeError(f"Unexpected quota owner for {unmetered}")
            _run_xfs_command(
                xfs_quota, f"project -C -p {shlex.quote(str(unmetered))} {project_id}", mount
            )
            _verify_project_id(xfs_io, unmetered, 0)
        # Recycled workspace files retain their quota after the parent mapping is cleared.
        trash = workspace / ".wangh-trash"
        if trash.is_dir() and not trash.is_symlink():
            for bucket in trash.iterdir():
                if not bucket.is_dir() or bucket.is_symlink():
                    continue
                metadata = json.loads((bucket / "metadata.json").read_text(encoding="utf-8"))
                original = (workspace / metadata["original_path"]).resolve()
                if any(original.is_relative_to(candidate) for candidate in paths):
                    _run_xfs_command(
                        xfs_quota, f"project -s -p {shlex.quote(str(bucket))} {project_id}", mount
                    )
    for candidate in paths:
        _run_xfs_command(
            xfs_quota,
            f"project -s -p {shlex.quote(str(candidate))} {project_id}",
            mount,
        )
        _verify_project_id(xfs_io, candidate, project_id)
    _run_xfs_command(
        xfs_quota,
        f"limit -p bsoft={quota_bytes} bhard={quota_bytes} {project_id}",
        mount,
    )
    _verify_project_limit(xfs_quota, mount, project_id, quota_bytes)
    return _WorkspaceQuotaState(
        project_id=project_id,
        quota_bytes=quota_bytes,
        hard_quota=True,
        scope=_agent_quota_scope(),
    )


def _apply_agent_quota(user_id: str, quota_bytes: int) -> _WorkspaceQuotaState:
    """Prepare and apply the configured per-user quota."""
    paths = _agent_quota_paths(user_id)
    uid, gid = _agent_container_owner()
    for path in paths:
        if path.is_symlink():
            raise RuntimeError(f"Quota directory must not be a symbolic link: {path}")
        _prepare_agent_directory(path, uid, gid)
    return _apply_workspace_quota(
        paths, user_id, quota_bytes
    )


def _agent_cgroup_parent() -> str:
    configured = os.environ.get("TERMINALS_AGENT_CGROUP_PARENT")
    if configured is None:
        configured = os.environ.get(
            "TERMINALS_DOCKER_CGROUP_PARENT",
            _DEFAULT_AGENT_CGROUP_PARENT,
        )
    configured = configured.strip()
    if not configured:
        return ""
    if configured.endswith(".slice") or ":" in configured:
        raise RuntimeError(
            "TERMINALS_AGENT_CGROUP_PARENT must use cgroupfs syntax on this deployment"
        )
    if any(part in {".", ".."} for part in configured.split("/")):
        raise RuntimeError("TERMINALS_AGENT_CGROUP_PARENT contains an invalid path segment")
    parent = posixpath.normpath(f"/{configured.lstrip('/')}")
    if parent == "/sys/fs/cgroup" or parent.startswith("/sys/fs/cgroup/"):
        raise RuntimeError(
            "TERMINALS_AGENT_CGROUP_PARENT must be a cgroup path, not a host filesystem path"
        )
    if parent == "/":
        raise RuntimeError("TERMINALS_AGENT_CGROUP_PARENT cannot be the cgroup root")
    return parent


_DEFAULT_AGENT_PIDS_LIMIT = 4096
# Where the per-user workspace is mounted inside an executor. OpenWebUI owns
# the workspace root (agent_workspace.AGENT_WORKSPACE_ROOT) and sends it as the
# policy's AGENT_WORKSPACE; this backend only checks that it names this mount.
_AGENT_WORKSPACE_MOUNT = "/home/user/workspace"


def _agent_workspace_mount(spec: dict) -> str:
    requested = str((spec.get("env") or {}).get("AGENT_WORKSPACE") or _AGENT_WORKSPACE_MOUNT)
    if posixpath.normpath(requested) != _AGENT_WORKSPACE_MOUNT:
        raise ProvisioningError(
            f"AGENT_WORKSPACE {requested!r} does not match the executor workspace mount "
            f"{_AGENT_WORKSPACE_MOUNT}"
        )
    return _AGENT_WORKSPACE_MOUNT


def _agent_shm_size() -> int:
    """Size each executor's private shared memory within its memory ceiling."""
    try:
        size = parse_size(os.environ.get("TERMINALS_AGENT_SHM_SIZE", "512Mi"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError("TERMINALS_AGENT_SHM_SIZE must be a positive byte size") from exc
    if size <= 0:
        raise RuntimeError("TERMINALS_AGENT_SHM_SIZE must be a positive byte size")
    return size


def _agent_pids_limit() -> int:
    """Bound each executor's tasks so one user's fork storm cannot exhaust host PIDs.

    Chromium, LibreOffice and language servers are thread-heavy, and cgroup
    v1 counts threads, so the default leaves room for a full browser session.
    ``0`` disables the per-container limit.
    """
    raw = os.environ.get("TERMINALS_AGENT_PIDS_LIMIT", str(_DEFAULT_AGENT_PIDS_LIMIT)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError("TERMINALS_AGENT_PIDS_LIMIT must be an integer") from exc
    if value < 0 or 0 < value < 64:
        raise RuntimeError("TERMINALS_AGENT_PIDS_LIMIT must be 0 or at least 64")
    return value


def _clear_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink(missing_ok=True)


def _remove_agent_directories(user_id: str) -> int:
    removed = 0
    for path in (_agent_home_path(user_id), _agent_workspace_path(user_id)):
        try:
            shutil.rmtree(path)
            removed += 1
        except FileNotFoundError:
            continue
    return removed


def _normalized_bind(value: str) -> tuple[str, str, tuple[str, ...]]:
    parts = str(value).split(":", 2)
    source = str(Path(parts[0]).resolve()) if parts else ""
    destination = parts[1] if len(parts) > 1 else ""
    modes = tuple(sorted(filter(None, (parts[2] if len(parts) > 2 else "rw").split(","))))
    return source, destination, modes


def _agent_config_fingerprint(config: dict) -> str:
    host_config = config.get("HostConfig") or {}
    labels = config.get("Labels") or {}
    payload = {
        "image": config.get("Image"),
        "env": sorted(
            value
            for value in config.get("Env") or []
            if not str(value).startswith("OPEN_TERMINAL_API_KEY=")
        ),
        "binds": sorted(
            _normalized_bind(value) for value in host_config.get("Binds") or []
        ),
        "memory": int(host_config.get("Memory") or 0),
        "memory_swap": int(host_config.get("MemorySwap") or 0),
        "nano_cpus": int(host_config.get("NanoCpus") or 0),
        "cpu_shares": int(host_config.get("CpuShares") or 0),
        # Optional keys are omitted when unset so Executors created before
        # they existed keep their original fingerprint.
        **(
            {"shm_size": int(host_config["ShmSize"])}
            if int(host_config.get("ShmSize") or 0) > 0
            else {}
        ),
        **(
            {"pids_limit": int(host_config["PidsLimit"])}
            if int(host_config.get("PidsLimit") or 0) > 0
            else {}
        ),
        "cgroup_parent": str(host_config.get("CgroupParent") or ""),
        "network_mode": str(host_config.get("NetworkMode") or "default"),
        "cap_add": sorted(host_config.get("CapAdd") or []),
        "cap_drop": sorted(host_config.get("CapDrop") or []),
        "security_opt": sorted(host_config.get("SecurityOpt") or []),
        **({"device_requests": host_config["DeviceRequests"]} if host_config.get("DeviceRequests") else {}),
        "masked_paths": sorted(host_config.get("MaskedPaths") or []),
        "readonly_paths": sorted(host_config.get("ReadonlyPaths") or []),
        "labels": {
            str(key): str(value)
            for key, value in labels.items()
            if key != "openwebui.com/agent-spec"
        },
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


# Capacity settings an operator may retune between releases. A running
# Executor whose only differences are in these fields is still the same user's
# isolated world, so it is adopted and replaced by the idle reaper instead of
# blocking the user until someone removes it by hand. Ownership, mounts,
# capabilities, seccomp/AppArmor, masked paths and the network stay strict.
_AGENT_RESOURCE_HOST_KEYS = (
    "Memory", "MemorySwap", "NanoCpus", "CpuShares", "ShmSize", "PidsLimit",
    "CgroupParent",
)
_AGENT_RESOURCE_ENV_KEYS = frozenset({
    "OPEN_TERMINAL_CPU_LIMIT",
    "OPEN_TERMINAL_CPU_COUNT",
    "OPEN_TERMINAL_MEMORY_LIMIT",
    "OPEN_TERMINAL_MEMORY_BYTES",
    "OPEN_TERMINAL_MAX_SESSIONS",
    "OPEN_TERMINAL_MAX_PROCESSES",
    "AGENT_MAX_CONCURRENT_JOBS_PER_USER",
    "AGENT_EXECUTOR_MAX_TERMINALS",
    "AGENT_EXECUTOR_MAX_PROCESSES",
    "AGENT_WORKSPACE_QUOTA_BYTES",
    "AGENT_WORKSPACE_HARD_QUOTA",
})


def _env_map(values) -> dict[str, str]:
    return {
        value.split("=", 1)[0]: value.split("=", 1)[1]
        for value in values or []
        if "=" in value
    }


def _with_actual_resources(expected: dict, info: dict, *, drop: tuple[str, ...] = ()) -> dict:
    """Return *expected* with the running container's capacity settings."""
    actual_config = info.get("Config") or {}
    actual_host = info.get("HostConfig") or {}
    host = dict(expected.get("HostConfig") or {})
    for key in _AGENT_RESOURCE_HOST_KEYS:
        value = actual_host.get(key)
        if key == "CgroupParent":
            present = bool(value)
        else:
            present = int(value or 0) > 0
        if present and key not in drop:
            host[key] = value
        else:
            host.pop(key, None)
    actual_env = _env_map(actual_config.get("Env"))
    env = []
    for value in expected.get("Env") or []:
        name = value.split("=", 1)[0]
        if name in _AGENT_RESOURCE_ENV_KEYS:
            continue
        env.append(value)
    for name in sorted(_AGENT_RESOURCE_ENV_KEYS):
        if name in actual_env:
            env.append(f"{name}={actual_env[name]}")
    return {**expected, "Env": env, "HostConfig": host}


def _agent_container_matches(
    info: dict,
    expected: dict,
    *,
    expected_image_id: str | None = None,
    allow_image_mismatch: bool = False,
    allow_resource_drift: bool = False,
) -> tuple[bool, str]:
    actual_config = info.get("Config") or {}
    actual_host = info.get("HostConfig") or {}
    expected_labels = dict(expected.get("Labels") or {})
    actual_labels = actual_config.get("Labels") or {}
    if allow_resource_drift:
        # Executors created before ShmSize/PidsLimit were part of the spec
        # carry fingerprints without them while Docker reports its defaults.
        candidates = [
            _with_actual_resources(expected, info),
            _with_actual_resources(expected, info, drop=("PidsLimit",)),
            _with_actual_resources(expected, info, drop=("ShmSize", "PidsLimit")),
        ]
    else:
        candidates = [expected]
    if allow_image_mismatch or allow_resource_drift:
        # Recompute the full expected spec with the existing image and/or
        # capacity so ownership, mounts and sandbox settings still have to
        # match before a running Executor can be adopted.
        image = actual_config.get("Image") if allow_image_mismatch else expected.get("Image")
        actual_fingerprint = actual_labels.get("openwebui.com/agent-spec")
        expected = next(
            (
                candidate for candidate in candidates
                if _agent_config_fingerprint({**candidate, "Image": image}) == actual_fingerprint
            ),
            candidates[0],
        )
        expected_labels["openwebui.com/agent-spec"] = _agent_config_fingerprint(
            {**expected, "Image": image}
        )
    expected_host = expected.get("HostConfig") or {}

    for key, value in expected_labels.items():
        if actual_labels.get(key) != value:
            return False, f"label {key} differs"
    if not allow_image_mismatch and actual_config.get("Image") != expected.get("Image"):
        return False, "image reference differs"
    if actual_config.get("User") != expected.get("User"):
        return False, "container user differs"
    if not allow_image_mismatch and expected_image_id and info.get("Image") != expected_image_id:
        return False, "image ID differs"

    expected_binds = sorted(
        _normalized_bind(value) for value in expected_host.get("Binds") or []
    )
    actual_binds = sorted(
        _normalized_bind(value) for value in actual_host.get("Binds") or []
    )
    if actual_binds != expected_binds:
        return False, "private mounts differ"
    if actual_host.get("Mounts"):
        return False, "unexpected global mounts are present"
    for key in ("DeviceRequests", "Devices", "DeviceCgroupRules"):
        if (actual_host.get(key) or []) != (expected_host.get(key) or []):
            return False, f"{key} differs"
    for key in ("CapAdd", "CapDrop", "SecurityOpt", "MaskedPaths", "ReadonlyPaths"):
        if sorted(actual_host.get(key) or []) != sorted(expected_host.get(key) or []):
            return False, f"{key} differs"

    if not allow_resource_drift:
        for key in ("Memory", "MemorySwap", "NanoCpus", "CpuShares", "ShmSize", "PidsLimit"):
            if max(int(actual_host.get(key) or 0), 0) != max(int(expected_host.get(key) or 0), 0):
                return False, f"{key} differs"
        if str(actual_host.get("CgroupParent") or "") != str(
            expected_host.get("CgroupParent") or ""
        ):
            return False, "shared cgroup differs"
    if str(actual_host.get("NetworkMode") or "default") != str(
        expected_host.get("NetworkMode") or "default"
    ):
        return False, "network differs"

    actual_env = _env_map(actual_config.get("Env"))
    expected_env = {
        value.split("=", 1)[0]: value.split("=", 1)[1]
        for value in expected.get("Env") or []
        if "=" in value and not value.startswith("OPEN_TERMINAL_API_KEY=")
    }
    for key, value in expected_env.items():
        if actual_env.get(key) != value:
            return False, f"environment {key} differs"
    if not actual_env.get("OPEN_TERMINAL_API_KEY"):
        return False, "container API key is missing"
    return True, ""


def _log_resource_drift(name: str, info: dict, expected: dict) -> None:
    actual_host = info.get("HostConfig") or {}
    expected_host = expected.get("HostConfig") or {}
    drift = [
        key
        for key in _AGENT_RESOURCE_HOST_KEYS
        if (actual_host.get(key) or 0) != (expected_host.get(key) or 0)
    ]
    if drift:
        log.warning(
            "Adopted Agent container %s with previous capacity (%s); "
            "it is replaced with the current limits after it goes idle",
            name,
            ", ".join(drift),
        )


def _network_name(
    policy_id: str, user_id: str, context_id: str, spec: dict | None = None
) -> str | None:
    profile = resolve_network_profile(spec, "docker")
    network = profile.get("docker_network", settings.docker_network)
    networks = [name.strip() for name in network.split(",") if name.strip()]
    if len(networks) == 1:
        return networks[0]
    if not networks:
        return None
    key = f"{policy_id}:{user_id}:{context_id}".encode()
    return networks[int(hashlib.sha256(key).hexdigest(), 16) % len(networks)]


def _agent_container_config(
    user_id: str,
    policy_id: str,
    context_id: str,
    spec: dict,
    api_key: str,
    workspace_quota: _WorkspaceQuotaState,
) -> dict:
    workspace_dir = _agent_workspace_path(user_id)
    home_dir = _agent_home_path(user_id)
    workspace_mount = _agent_workspace_mount(spec)
    uid, gid = _agent_container_owner()
    host_config: dict = {
        "Binds": [
            f"{home_dir}:/home/user",
            f"{workspace_dir}:{workspace_mount}",
        ],
        "CpuShares": 1024,
        "ShmSize": _agent_shm_size(),
        # Bubblewrap needs unprivileged user/mount namespaces. It confines each
        # command with read-only mounts without granting container capabilities.
        "CapDrop": ["ALL"],
        "SecurityOpt": [
            "seccomp=unconfined",
            "apparmor=unconfined",
            "no-new-privileges",
        ],
        # Proc submounts prevent an unprivileged child PID namespace from
        # mounting its own procfs. Keep sysfs masked/read-only; each bwrap
        # command retains its private PID/proc and read-only root mounts.
        "MaskedPaths": [
            "/sys/firmware", "/sys/devices/virtual/powercap",
            *sorted(str(path) for path in Path("/sys/devices/system/cpu").glob("cpu*/thermal_throttle")),
        ],
        "ReadonlyPaths": [],
    }
    network_name = _network_name(policy_id, user_id, context_id, spec)
    if network_name:
        host_config["NetworkMode"] = network_name
    else:
        host_config["PublishAllPorts"] = True
    if (settings.log_level or "").strip().upper() in _QUIET_LOG_LEVELS:
        host_config["LogConfig"] = {"Type": "none"}
    if spec.get("memory_limit"):
        memory_limit = parse_memory(spec["memory_limit"])
        host_config["Memory"] = memory_limit
        host_config["MemorySwap"] = memory_limit
    if spec.get("cpu_limit"):
        host_config["NanoCpus"] = parse_cpu_nanos(spec["cpu_limit"])
    pids_limit = _agent_pids_limit()
    if pids_limit:
        host_config["PidsLimit"] = pids_limit
    cgroup_parent = _agent_cgroup_parent()
    if cgroup_parent:
        host_config["CgroupParent"] = cgroup_parent

    terminal_env = build_terminal_env(
        spec.get("env", {}),
        cpu_limit=spec.get("cpu_limit"),
        memory_limit=spec.get("memory_limit"),
    )
    terminal_env.pop("OPEN_TERMINAL_SYSTEM_PROMPT", None)
    terminal_env.pop("OPEN_TERMINAL_ALLOWED_DOMAINS", None)
    terminal_env.update(
        {
            # The DSH agent loop runs in the shared hot worker pool. A
            # Terminal-created container owns only this user's execution world.
            "WANGLAB_ROLE": "executor",
            "HOME": "/home/user",
            "AGENT_WORKSPACE": workspace_mount,
            "OPEN_TERMINAL_FILE_BROWSER_ROOT": workspace_mount,
            "AGENT_WORKSPACE_QUOTA_BYTES": str(workspace_quota.quota_bytes),
            "AGENT_WORKSPACE_HARD_QUOTA": (
                "1" if workspace_quota.hard_quota else "0"
            ),
            "AGENT_WORKSPACE_QUOTA_SCOPE": workspace_quota.scope,
            "AGENT_PERSISTENT_DATA_ROOT": (
                "/home/user"
                if workspace_quota.scope == _AGENT_QUOTA_SCOPE_PERSISTENT
                else workspace_mount
            ),
        }
    )
    if workspace_quota.project_id is None:
        terminal_env.pop("AGENT_WORKSPACE_PROJECT_ID", None)
    else:
        terminal_env["AGENT_WORKSPACE_PROJECT_ID"] = str(
            workspace_quota.project_id
        )
    config = {
        "Image": spec.get("image", settings.image),
        "User": f"{uid}:{gid}",
        "Env": [f"OPEN_TERMINAL_API_KEY={api_key}"]
        + [f"{key}={value}" for key, value in terminal_env.items()],
        "HostConfig": host_config,
        "ExposedPorts": {"8000/tcp": {}},
        "Labels": {
            _MANAGED_BY_LABEL: _instance_namespace(),
            "openwebui.com/terminal-namespace": _instance_namespace(),
            "openwebui.com/user-id": user_id,
            "openwebui.com/policy": policy_id,
            CONTEXT_ID_ANNOTATION: context_id,
            CONTEXT_TYPE_LABEL: DEFAULT_CONTEXT_ID,
            CONTEXT_HASH_LABEL: context_hash(context_id),
            "openwebui.com/storage-mode": _AGENT_STORAGE_MODE,
            "openwebui.com/quota-scope": workspace_quota.scope,
        },
    }
    if policy_id == GPU_TERMINAL_POLICY:
        gpu_uuid = os.environ.get("TERMINALS_AGENT_GPU_UUID", "")
        if not _NVIDIA_GPU_UUID.fullmatch(gpu_uuid) or not network_name:
            raise ProvisioningError("GPU terminals are unavailable")
        host_config["DeviceRequests"] = [{
            "Driver": "nvidia",
            "Count": 0,
            "DeviceIDs": [gpu_uuid],
            "Capabilities": [["gpu"]],
            "Options": {},
        }]
        config["Env"].extend([
            "NVIDIA_DRIVER_CAPABILITIES=compute,utility",
            f"WANGLAB_TERMINAL_GPU_UUID={gpu_uuid}",
            "CUDA_VISIBLE_DEVICES=0",
            f"CUDA_DEVICE_MEMORY_LIMIT={_GPU_MEMORY_LIMIT}",
            "CUDA_DEVICE_SM_LIMIT=100",
            "CUDA_DEVICE_MEMORY_SHARED_CACHE=/tmp/wanglab-gpu/memory.cache",
        ])
        config["Labels"].update({
            _GPU_DEVICE_LABEL: gpu_uuid,
            _GPU_SOURCE_POLICY_LABEL: spec["gpu_source_policy"],
        })
    config["Labels"]["openwebui.com/agent-spec"] = _agent_config_fingerprint(config)
    return config


# Executor service processes started by executor-entrypoint.sh. User jobs keep
# the executor alive, but retained interactive prompts are not running work.
_EXECUTOR_ENTRYPOINT_COMMAND = re.compile(r"^(/usr/bin/env )?(\S*/)?bash /app/executor-entrypoint\.sh$")
_EXECUTOR_BASELINE_COMMANDS = (
    re.compile(r"^(/usr/bin/)?tini( |$)"),
    _EXECUTOR_ENTRYPOINT_COMMAND,
    re.compile(r"^(/usr/bin/env )?(\S*/)?(ba)?sh /app/open-terminal-entrypoint\.sh run "),
    re.compile(r"^(\S*/)?python3?(\.\d+)? /opt/wangh/browser_egress_proxy\.py$"),
    re.compile(r"^(\S*/)?python3?(\.\d+)? (\S*/)?open-terminal run --host 127\.0\.0\.1 --port 8001 "),
    re.compile(
        r"^(\S*/)?python3?(\.\d+)? (\S*/)?uvicorn gateway:app (?:--loop asyncio )?"
        r"--host 0\.0\.0\.0 --port 8000 --no-access-log --log-level \w+$"
    ),
)
_EXECUTOR_TOP_PS_ARGS = "-eo pid,ppid,stat,wchan:40,comm,args"
_EXECUTOR_PROMPT_WAIT_CHANNELS = {"do_select", "core_sys_select", "do_pselect", "n_tty_read"}
_EXECUTOR_WRAPPER_WAIT_CHANNELS = {"do_wait", "do_sys_poll"}


@dataclass(frozen=True)
class _ExecutorProcess:
    pid: str
    ppid: str
    state: str
    wchan: str
    comm: str
    command: str


def _executor_prompt_shell(process: _ExecutorProcess) -> bool:
    """Recognise shell startup forms without accepting scripts or -c commands."""
    try:
        argv = shlex.split(process.command)
    except ValueError:
        return False
    if not argv:
        return False
    shell = posixpath.basename(argv[0]).removeprefix("-")
    if shell not in {"bash", "sh", "dash", "ash", "zsh", "ksh"} or process.comm != shell:
        return False
    if argv[0] not in {shell, f"-{shell}", f"/bin/{shell}", f"/usr/bin/{shell}"}:
        return False
    if shell == "bash" and argv[1:] == [
        "--rcfile", "/usr/local/lib/python3.12/site-packages/open_terminal/workspace.bashrc", "-i",
    ]:
        return True
    interactive = False
    for option in argv[1:]:
        if shell == "bash" and option in {"--noprofile", "--norc", "--login"}:
            continue
        if not option.startswith("-") or len(option) < 2 or not set(option[1:]) <= {"i", "l"}:
            return False
        interactive = interactive or "i" in option[1:]
    return len(argv) == 1 or interactive


def _executor_bwrap(process: _ExecutorProcess) -> bool:
    try:
        argv = shlex.split(process.command)
    except ValueError:
        return False
    return bool(argv) and process.comm == "bwrap" and argv[0] in {
        "bwrap", "/bin/bwrap", "/usr/bin/bwrap",
    }


def _executor_user_processes(top: dict) -> list[str]:
    """Return command lines of user work from a ``docker top`` result."""
    if not isinstance(top, dict) or not isinstance(top.get("Titles"), (list, tuple)) or not isinstance(
        top.get("Processes"), (list, tuple)
    ):
        return ["<unrecognised docker top output>"]
    titles = [str(title).strip().upper() for title in top["Titles"]]
    command_columns = [i for i, title in enumerate(titles) if title in {"CMD", "COMMAND", "ARGS"}]
    if not command_columns:
        return ["<unrecognised docker top output>"]
    # ps labels both comm and args as COMMAND; args is the final column.
    column = command_columns[-1]
    columns = {title: i for i, title in enumerate(titles)}
    comm_column = columns.get("COMM")
    if comm_column is None and len(command_columns) > 1:
        comm_column = command_columns[-2]
    tree_columns = [columns.get(title) for title in ("PID", "PPID", "STAT", "WCHAN")]
    full_tree = comm_column is not None and all(index is not None for index in tree_columns)

    def value(row, index):
        return str(row[index]).strip() if index is not None else ""

    processes = []
    for row in top["Processes"]:
        if not isinstance(row, (list, tuple)) or len(row) <= max(
            index for index in [column, comm_column, *tree_columns] if index is not None
        ):
            return ["<unrecognised docker top output>"]
        command = " ".join(str(part) for part in row[column:]).strip()
        if not command:
            return ["<unrecognised docker top output>"]
        processes.append(_ExecutorProcess(
            *(value(row, index) for index in tree_columns),
            value(row, comm_column), command,
        ))
    by_pid = {process.pid: index for index, process in enumerate(processes)}
    valid_tree = len(by_pid) == len(processes) and all(
        process.pid.isdigit() and int(process.pid) > 0 and process.ppid.isdigit()
        for process in processes
    )
    full_tree = full_tree and valid_tree
    ignored = {
        index for index, process in enumerate(processes)
        if process.state.startswith("Z") or any(
            pattern.search(process.command) for pattern in _EXECUTOR_BASELINE_COMMANDS
        )
    }
    # The service retry loop also uses sleep 1. Protect user sleeps with the
    # same argv by requiring their parent to be the service entrypoint.
    for index, process in enumerate(processes):
        parent_index = by_pid.get(process.ppid)
        if (
            valid_tree and process.command == "sleep 1" and parent_index is not None
            and _EXECUTOR_ENTRYPOINT_COMMAND.search(processes[parent_index].command)
        ):
            ignored.add(index)
    if full_tree:
        children = {}
        for index, process in enumerate(processes):
            if not process.state.startswith("Z"):
                children.setdefault(process.ppid, []).append(index)
        idle_tree = {
            index for index, process in enumerate(processes)
            if process.state.startswith("S") and "+" in process.state
            and process.wchan in _EXECUTOR_PROMPT_WAIT_CHANNELS
            and not children.get(process.pid) and _executor_prompt_shell(process)
        }
        # bwrap can add multiple sleeping parent processes. Ignore a wrapper
        # only after every live child has been proven to be an idle prompt tree.
        while True:
            wrappers = {
                index for index, process in enumerate(processes)
                if index not in idle_tree and process.state.startswith("S")
                and process.wchan in _EXECUTOR_WRAPPER_WAIT_CHANNELS
                and children.get(process.pid)
                and all(child in idle_tree for child in children[process.pid])
                and _executor_bwrap(process)
            }
            if not wrappers:
                break
            idle_tree.update(wrappers)
        ignored.update(idle_tree)
    return [process.command for index, process in enumerate(processes) if index not in ignored]


def _agent_idle_grace_seconds() -> float:
    raw = os.environ.get("TERMINALS_AGENT_IDLE_GRACE_SECONDS", "60").strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError("TERMINALS_AGENT_IDLE_GRACE_SECONDS must be a number") from exc
    return max(0.0, value)


class DockerBackend(Backend):
    """Manage terminal instances as Docker containers."""

    gpu_terminal_policy = GPU_TERMINAL_POLICY

    def idle_grace_seconds(self) -> float:
        # OpenWebUI reports activity at most every 30 s and this reaper sweeps
        # every 60 s, while DSH retires idle Agents on its own 30 s scan of the
        # same events. The grace keeps the executor strictly behind its DSH
        # session for idle reasons.
        return _agent_idle_grace_seconds()

    async def has_running_work(self, key: tuple[str, str, str], info: dict) -> bool:
        spec = self._specs.get(key) or {}
        if spec.get("storage_mode") != _AGENT_STORAGE_MODE:
            return False
        try:
            docker = await self._get_docker()
            container = await docker.containers.get(info["instance_id"])
            top = await container.top(ps_args=_EXECUTOR_TOP_PS_ARGS)
        except aiodocker.exceptions.DockerError as exc:
            if exc.status in (404, 409):
                return False  # gone or not running: nothing left to protect
            log.warning("Cannot inspect processes of %s; keeping it: %s", info.get("instance_name"), exc)
            return True
        work = _executor_user_processes(top)
        if work:
            log.info(
                "Keeping busy Agent container %s past its idle time (%d user process(es))",
                info.get("instance_name", info.get("instance_id")),
                len(work),
            )
        return bool(work)

    def __init__(self) -> None:
        super().__init__()
        self._docker: Optional[aiodocker.Docker] = None
        self._mounts = parse_docker_mounts(settings.docker_mounts)

    async def _get_docker(self) -> aiodocker.Docker:
        if self._docker is None:
            self._docker = aiodocker.Docker()
        return self._docker

    @asynccontextmanager
    async def _gpu_pool_lease(self, docker, instance_name: str, config: dict):
        gpu_uuid = (config.get("Labels") or {}).get(_GPU_DEVICE_LABEL)
        if gpu_uuid is None:
            yield
            return
        # Docker is the source of truth for live leases. Serialize admission
        # across backend processes that share the workspace store.
        lock_path = _agent_data_root() / f".{gpu_uuid}.lock"
        with lock_path.open("a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.05)
            names = await docker.containers.list(filters={
                "label": [f"{_GPU_DEVICE_LABEL}={gpu_uuid}"],
                "status": ["running", "paused", "restarting"],
            })
            if len(names) >= _GPU_LEASE_LIMIT:
                try:
                    existing = await (await docker.containers.get(instance_name)).show()
                except aiodocker.exceptions.DockerError as exc:
                    if exc.status != 404:
                        raise
                    existing = {}
                if not existing.get("State", {}).get("Running"):
                    raise ProvisioningError("GPU terminal capacity is full")
            yield

    @staticmethod
    def _container_name(
        policy_id: str, user_id: str, context_id: str = DEFAULT_CONTEXT_ID
    ) -> str:
        """Build a deterministic, DNS-safe container name (≤63 chars)."""
        short = hashlib.sha256(user_id.encode()).hexdigest()[:12]
        context_id = normalize_context_id(context_id)
        prefix = f"{_instance_namespace()}-{short}"
        if policy_id == GPU_TERMINAL_POLICY:
            name = f"{prefix}-gpu-terminal"
        elif policy_id == "default":
            name = prefix
        else:
            policy_slug = _DNS_SAFE.sub("-", policy_id.lower()).strip("-")[:20]
            name = f"{prefix}-{policy_slug}"
        if context_id != DEFAULT_CONTEXT_ID:
            context_suffix = f"-{context_hash(context_id)}"
            name = f"{name[: 63 - len(context_suffix)]}{context_suffix}"
        return name[:63].rstrip("-")

    @staticmethod
    def _home_dir(user_id: str, context_id: str = DEFAULT_CONTEXT_ID) -> Path:
        context_id = normalize_context_id(context_id)
        if context_id == DEFAULT_CONTEXT_ID:
            return Path(settings.docker_data_dir) / user_id
        return Path(settings.docker_data_dir) / user_id / "contexts" / context_hash(context_id)

    # ------------------------------------------------------------------
    # Backend interface
    # ------------------------------------------------------------------

    async def provision(
        self,
        user_id: str,
        policy_id: str = "default",
        context_id: str = DEFAULT_CONTEXT_ID,
        spec: dict | None = None,
    ) -> dict:
        docker = await self._get_docker()
        api_key = secrets.token_urlsafe(24)
        s = spec or {}
        agent_workspace_mode = s.get("storage_mode") == _AGENT_STORAGE_MODE
        context_id = normalize_context_id(context_id)
        if agent_workspace_mode:
            context_id = DEFAULT_CONTEXT_ID
        instance_name = self._container_name(policy_id, user_id, context_id)
        host_data_dir = str(self._home_dir(user_id, context_id).resolve())

        image = s.get("image", settings.image)
        network_name = _network_name(policy_id, user_id, context_id, s)
        configured_scope = (
            _agent_quota_scope()
            if agent_workspace_mode
            else _AGENT_QUOTA_SCOPE_WORKSPACE
        )
        workspace_quota = _WorkspaceQuotaState(
            project_id=None,
            quota_bytes=parse_size(s["storage"]) if s.get("storage") else 0,
            hard_quota=False,
            scope=configured_scope,
        )

        if agent_workspace_mode:
            workspace_dir = _agent_workspace_path(user_id)
            home_dir = _agent_home_path(user_id)
            container_uid, container_gid = _agent_container_owner()
            _prepare_agent_directory(home_dir, container_uid, container_gid)
            _prepare_agent_directory(workspace_dir, container_uid, container_gid)
            await asyncio.to_thread(_repair_agent_trash_ownership, workspace_dir, container_uid, container_gid)
            if s.get("storage"):
                quota_mode = _workspace_quota_mode()
                if quota_mode == "off":
                    workspace_quota = _WorkspaceQuotaState(
                        project_id=None,
                        quota_bytes=0,
                        hard_quota=False,
                        scope=configured_scope,
                    )
                if quota_mode != "off":
                    try:
                        workspace_quota = await asyncio.to_thread(
                            _apply_agent_quota,
                            user_id,
                            workspace_quota.quota_bytes,
                        )
                    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                        if quota_mode != "auto":
                            raise RuntimeError(
                                f"Unable to enforce Agent persistent-data quota: {exc}"
                            ) from exc
                        log.warning(
                            "Agent persistent-data quota is not enforced for %s: %s",
                            instance_name,
                            exc,
                        )
            binds = [
                f"{home_dir}:/home/user",
                f"{workspace_dir}:{_AGENT_WORKSPACE_MOUNT}",
            ]
        else:
            binds = [f"{host_data_dir}:/home/user"]

        host_config: dict = {"Binds": binds}
        if not network_name:
            host_config["PublishAllPorts"] = True
        # Agent containers persist only their private HOME and workspace.
        # Global Terminal mounts may include host paths such as the Docker socket
        # and must not leak into every user's isolated runtime.
        if self._mounts and not agent_workspace_mode:
            host_config["Mounts"] = [mount.for_instance(user_id, instance_name, context_id) for mount in self._mounts]
        if (settings.log_level or "").strip().upper() in _QUIET_LOG_LEVELS:
            host_config["LogConfig"] = {"Type": "none"}

        # Resources
        if s.get("memory_limit"):
            memory_limit = parse_memory(s["memory_limit"])
            host_config["Memory"] = memory_limit
            host_config["MemorySwap"] = memory_limit
        if s.get("cpu_limit"):
            host_config["NanoCpus"] = parse_cpu_nanos(s["cpu_limit"])
        if agent_workspace_mode:
            # Equal shares make active users compete fairly inside the shared
            # parent pool; NanoCpus remains each user's ceiling.
            host_config["CpuShares"] = 1024
            cgroup_parent = _agent_cgroup_parent()
        else:
            cgroup_parent = os.environ.get(
                "TERMINALS_DOCKER_CGROUP_PARENT", ""
            ).strip()
        if cgroup_parent:
            host_config["CgroupParent"] = cgroup_parent

        # Storage caps the container's writable layer via StorageOpt — not the
        # bind-mounted /home/user where user files persist (Docker can't quota a
        # bind mount).  It also needs a storage driver that supports it (e.g.
        # overlay2 on xfs with pquota); on others the create below fails, so the
        # loop drops the quota and retries.  Use Kubernetes for hard limits.
        if s.get("storage") and not agent_workspace_mode:
            host_config["StorageOpt"] = {"size": str(parse_size(s["storage"]))}
            log.info(
                "Applying storage quota %s to writable layer of %s (/home/user not limited)",
                s["storage"], instance_name,
            )

        # Egress filtering is handled inside the container (dnsmasq + ipset +
        # iptables + capsh) triggered by OPEN_TERMINAL_ALLOWED_DOMAINS env var.
        # Grant CAP_NET_ADMIN so the entrypoint can set up iptables rules
        # (the capability gets permanently dropped via capsh after setup).
        terminal_env = build_terminal_env(
            s.get("env", {}),
            cpu_limit=s.get("cpu_limit"),
            memory_limit=s.get("memory_limit"),
        )
        if agent_workspace_mode:
            terminal_env.pop("OPEN_TERMINAL_SYSTEM_PROMPT", None)
            terminal_env.pop("OPEN_TERMINAL_ALLOWED_DOMAINS", None)
            terminal_env.update(
                {
                    "HOME": "/home/user",
                    "AGENT_WORKSPACE": _AGENT_WORKSPACE_MOUNT,
                    "OPEN_TERMINAL_FILE_BROWSER_ROOT": _AGENT_WORKSPACE_MOUNT,
                }
            )
        if "OPEN_TERMINAL_ALLOWED_DOMAINS" in terminal_env:
            host_config["CapAdd"] = ["NET_ADMIN"]
        if network_name:
            host_config["NetworkMode"] = network_name

        # Env vars
        env = [f"OPEN_TERMINAL_API_KEY={api_key}"]
        for k, v in terminal_env.items():
            env.append(f"{k}={v}")

        config: dict = {
            "Image": image,
            "Env": env,
            "HostConfig": host_config,
            "ExposedPorts": {"8000/tcp": {}},
            "Labels": {
                _MANAGED_BY_LABEL: _instance_namespace(),
                "openwebui.com/terminal-namespace": _instance_namespace(),
                "openwebui.com/user-id": user_id,
                "openwebui.com/policy": policy_id,
                CONTEXT_ID_ANNOTATION: context_id,
                CONTEXT_TYPE_LABEL: (
                    DEFAULT_CONTEXT_ID
                    if context_id == DEFAULT_CONTEXT_ID
                    else context_id.split(":", 1)[0]
                ),
                CONTEXT_HASH_LABEL: context_hash(context_id),
                "openwebui.com/storage-mode": str(
                    s.get("storage_mode") or ""
                ),
            },
        }
        if agent_workspace_mode:
            config = _agent_container_config(
                user_id,
                policy_id,
                context_id,
                s,
                api_key,
                workspace_quota,
            )
        elif policy_id == GPU_TERMINAL_POLICY:
            raise ProvisioningError("GPU terminals require an isolated workspace")

        log.info(
            "Provisioning container %s for user %s (policy=%s, context=%s, network=%s)",
            instance_name,
            user_id,
            policy_id,
            context_id,
            network_name or "default",
        )

        # Executor images are built locally; never consult a registry for them,
        # even with a moving tag or a generic Always pull policy.
        if not agent_workspace_mode:
            await ensure_docker_image(docker, image)

        expected_image_id = None
        if agent_workspace_mode:
            try:
                expected_image_id = (await docker.images.inspect(image)).get("Id")
            except aiodocker.exceptions.DockerError as exc:
                raise ProvisioningError(
                    f"Unable to inspect local Agent image {image}: {exc}"
                ) from exc
        async with self._gpu_pool_lease(docker, instance_name, config):
            container, created, api_key = await self._launch_container(
                docker, config, instance_name, api_key, user_id, agent_workspace_mode,
                expected_image_id, host_config,
            )

        result = await self._extract_instance_info(container, instance_name, api_key)
        try:
            await self._wait_until_ready(result)
        except ProvisioningError:
            if created:
                try:
                    await container.delete(force=True)
                except aiodocker.exceptions.DockerError as exc:
                    if exc.status != 404:
                        log.warning("Could not remove unready container %s: %s", instance_name, exc)
            raise
        return result

    async def _launch_container(
        self, docker, config: dict, instance_name: str, api_key: str, user_id: str,
        agent_workspace_mode: bool, expected_image_id: str | None,
        host_config: dict,
    ):
        max_conflict_retries = 3
        container = None
        created = False
        for attempt in range(max_conflict_retries + 1):
            try:
                container = await docker.containers.create(config, name=instance_name)
                created = True
                await container.start()
                break
            except aiodocker.exceptions.DockerError as exc:
                if exc.status == 409 and attempt < max_conflict_retries:
                    try:
                        old = await docker.containers.get(instance_name)
                        old_info = await old.show()
                        if old_info.get("State", {}).get("Running"):
                            if agent_workspace_mode:
                                matches, reason = _agent_container_matches(
                                    old_info,
                                    config,
                                    expected_image_id=expected_image_id,
                                    allow_image_mismatch=True,
                                    allow_resource_drift=True,
                                )
                                if not matches:
                                    log.warning(
                                        "Preserving incompatible running Agent container %s: %s",
                                        instance_name,
                                        reason,
                                    )
                                    raise RuntimeError(
                                        f"Running Agent container {instance_name} cannot be safely adopted: {reason}"
                                    )
                                _log_resource_drift(instance_name, old_info, config)
                            for entry in old_info.get("Config", {}).get("Env", []):
                                if entry.startswith("OPEN_TERMINAL_API_KEY="):
                                    api_key = entry.split("=", 1)[1]
                                    break
                            container = old
                            log.info("Adopted running container %s", instance_name)
                            break
                        log.warning(
                            "Container %s conflict (attempt %d/%d), removing stopped container",
                            instance_name, attempt + 1, max_conflict_retries,
                        )
                        await old.delete(force=True)
                    except aiodocker.exceptions.DockerError as adopt_exc:
                        log.warning("Could not adopt/remove %s: %s", instance_name, adopt_exc)
                    await asyncio.sleep(1)
                    continue
                # The storage driver may not support StorageOpt size quotas
                # (e.g. overlay2 on ext4).  Drop the quota and retry once rather
                # than failing to provision.  host_config is the same object
                # referenced by config["HostConfig"], so this mutation applies
                # to the next create attempt.
                if "StorageOpt" in host_config:
                    log.warning(
                        "Storage quota not supported by the Docker storage driver "
                        "for %s (%s), provisioning without a storage limit",
                        instance_name, exc,
                    )
                    host_config.pop("StorageOpt", None)
                    continue
                log.error("Failed to provision container for %s: %s", user_id, exc)
                if created and (config.get("Labels") or {}).get(_GPU_DEVICE_LABEL):
                    try:
                        await container.delete(force=True)
                    except aiodocker.exceptions.DockerError:
                        log.exception("Could not remove failed GPU container %s", instance_name)
                raise

        if container is None:
            raise RuntimeError(f"Failed to provision or adopt container {instance_name}")

        return container, created, api_key

    async def _wait_until_ready(self, instance: dict) -> None:
        """Poll the container's /health endpoint until it responds."""

        url = f"http://{instance['host']}:{instance['port']}/health"
        timeout = settings.provision_timeout_seconds
        try:
            async with asyncio.timeout(timeout), httpx.AsyncClient(timeout=3) as client:
                while True:
                    try:
                        resp = await client.get(url)
                        if resp.status_code == 200:
                            log.info("Container %s is ready", instance["instance_name"])
                            return
                    except httpx.TransportError:
                        pass
                    await asyncio.sleep(0.5)
        except TimeoutError as exc:
            raise ProvisioningError(
                f"Container {instance['instance_name']} did not become ready within {timeout:g}s"
            ) from exc

    async def _extract_instance_info(
        self,
        container,
        instance_name: str,
        api_key: str,
    ) -> dict:
        """Read container metadata and return the instance info dict."""
        info = await container.show()
        instance_id = info["Id"]

        # When using a custom Docker network, containers can reach each other
        # by name.  Otherwise, use the published port on the Docker host.
        network_mode = (info.get("HostConfig") or {}).get("NetworkMode") or "default"
        if network_mode not in ("default", "bridge", "host", "none"):
            host = instance_name
            port = 8000
        else:
            port_bindings = (
                info.get("NetworkSettings", {})
                .get("Ports", {})
                .get("8000/tcp", [])
            )
            if port_bindings:
                port = int(port_bindings[0]["HostPort"])
            else:
                port = 8000
            host = settings.docker_host

        return {
            "instance_id": instance_id,
            "instance_name": instance_name,
            "api_key": api_key,
            "host": host,
            "port": port,
        }

    # ------------------------------------------------------------------
    # Reconciliation — rediscover running containers on startup
    # ------------------------------------------------------------------

    async def reconcile(self) -> None:
        """Scan running Docker containers and repopulate ``_instances``.

        Called during startup to recover state after a restart without
        tearing down existing containers.  Uses Docker labels to identify
        user_id and policy_id.  The API key is read from the container's
        ``OPEN_TERMINAL_API_KEY`` env var.
        """
        docker = await self._get_docker()
        containers = await docker.containers.list(
            filters={
                "label": [f"{_MANAGED_BY_LABEL}={_instance_namespace()}"],
                "status": ["running"],
            },
        )

        recovered = 0
        adopted_specs: dict[str, dict] = {}
        for container in containers:
            info = await container.show()
            name = info.get("Name", "").lstrip("/")
            labels = info.get("Config", {}).get("Labels", {})

            user_id = labels.get("openwebui.com/user-id")
            policy_id = labels.get("openwebui.com/policy", "default")
            context_id = normalize_context_id(labels.get(CONTEXT_ID_ANNOTATION))
            agent_workspace_mode = (
                labels.get("openwebui.com/storage-mode") == _AGENT_STORAGE_MODE
            )
            if agent_workspace_mode:
                context_id = DEFAULT_CONTEXT_ID
            if not user_id:
                log.debug("Skipping container %s: no user-id label", name)
                continue

            key = self._key(user_id, policy_id, context_id)

            # Already tracked
            if key in self._instances:
                continue

            api_key = ""
            for entry in info.get("Config", {}).get("Env", []):
                if entry.startswith("OPEN_TERMINAL_API_KEY="):
                    api_key = entry.split("=", 1)[1]
                    break

            base_policy = policy_id
            if policy_id == GPU_TERMINAL_POLICY:
                base_policy = labels.get(_GPU_SOURCE_POLICY_LABEL)
                if not base_policy or not agent_workspace_mode:
                    continue
            if base_policy not in adopted_specs:
                adopted_specs[base_policy] = await self._adopted_spec(base_policy)
            adopted_spec = adopted_specs[base_policy]
            if policy_id == GPU_TERMINAL_POLICY:
                adopted_spec = {**adopted_spec, "gpu_source_policy": base_policy}
            if agent_workspace_mode:
                if adopted_spec.get("storage_mode") != _AGENT_STORAGE_MODE:
                    log.warning(
                        "Skipping Agent container %s because policy %s is unavailable",
                        name,
                        policy_id,
                    )
                    continue
                quota_bytes = (
                    parse_size(adopted_spec["storage"])
                    if adopted_spec.get("storage")
                    else 0
                )
                workspace_quota = _WorkspaceQuotaState(
                    project_id=None,
                    quota_bytes=quota_bytes,
                    hard_quota=False,
                    scope=_agent_quota_scope(),
                )
                quota_mode = _workspace_quota_mode()
                if quota_mode == "off":
                    workspace_quota = _WorkspaceQuotaState(
                        project_id=None,
                        quota_bytes=0,
                        hard_quota=False,
                        scope=_agent_quota_scope(),
                    )
                if quota_bytes and quota_mode != "off":
                    try:
                        # Re-applying is idempotent and proves that the XFS
                        # project mapping and hard limit still exist after a
                        # Terminals service restart. Container environment
                        # variables only describe the previous provision.
                        workspace_quota = await asyncio.to_thread(
                            _apply_agent_quota,
                            user_id,
                            quota_bytes,
                        )
                    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                        if quota_mode != "auto":
                            log.error(
                                "Preserving Agent container %s because its persistent-data "
                                "quota cannot be verified: %s",
                                name,
                                exc,
                            )
                            continue
                        log.warning(
                            "Agent persistent-data quota is not enforced for %s after "
                            "reconciliation: %s",
                            name,
                            exc,
                        )
                expected_name = self._container_name(
                    policy_id, user_id, DEFAULT_CONTEXT_ID
                )
                try:
                    expected = _agent_container_config(
                        user_id,
                        policy_id,
                        DEFAULT_CONTEXT_ID,
                        adopted_spec,
                        api_key,
                        workspace_quota,
                    )
                except (ProvisioningError, RuntimeError) as exc:
                    log.error(
                        "Preserving Agent container %s because policy %s is invalid: %s",
                        name,
                        policy_id,
                        exc,
                    )
                    continue
                try:
                    expected_image_id = (
                        await docker.images.inspect(expected["Image"])
                    ).get("Id")
                except aiodocker.exceptions.DockerError as exc:
                    log.warning(
                        "Skipping Agent container %s because image inspection failed: %s",
                        name,
                        exc,
                    )
                    continue
                matches, reason = _agent_container_matches(
                    info,
                    expected,
                    expected_image_id=expected_image_id,
                    allow_image_mismatch=True,
                    allow_resource_drift=True,
                )
                if matches:
                    _log_resource_drift(name, info, expected)
                if name != expected_name:
                    matches, reason = False, "container name differs"
                if not matches:
                    log.error(
                        "Preserving incompatible Agent container %s during reconcile: %s",
                        name,
                        reason,
                    )
                    continue

            instance_info = await self._extract_instance_info(container, name, api_key)
            self._instances[key] = instance_info
            self._specs[key] = adopted_spec
            await self._seed_adopted_activity(key, user_id, policy_id, context_id)
            recovered += 1
            log.info("Reconciled container %s → %s:%s", name, instance_info["host"], instance_info["port"])

        if recovered:
            log.info("Reconciled %d running container(s)", recovered)

    # ------------------------------------------------------------------
    # Container lifecycle
    # ------------------------------------------------------------------

    async def start(self, instance_id: str) -> bool:
        current = await self.status(instance_id)
        if current == "running":
            return True
        if current == "stopped":
            docker = await self._get_docker()
            try:
                container = await docker.containers.get(instance_id)
                inspected = await container.show()
                if inspected.get("Config", {}).get("Labels", {}).get(_GPU_DEVICE_LABEL):
                    # Explicit requests re-provision through the pool and
                    # verify the current device and image configuration.
                    return False
                await container.start()
                return True
            except (aiodocker.exceptions.DockerError, ProvisioningError) as exc:
                log.error("Failed to restart container %s: %s", instance_id, exc)
                return False
        return False  # missing

    async def teardown(self, instance_id: str) -> None:
        docker = await self._get_docker()
        try:
            container = await docker.containers.get(instance_id)
            await container.stop(t=10)
        except aiodocker.exceptions.DockerError:
            pass
        try:
            container = await docker.containers.get(instance_id)
            await container.delete(force=True)
        except aiodocker.exceptions.DockerError:
            log.warning("Could not remove container %s (may already be gone)", instance_id)

    async def purge_agent_conversation(self, user_id: str, workspace_root: str) -> dict:
        """Remove a private chat directory without stopping other conversations."""
        if not re.fullmatch(re.escape(_AGENT_WORKSPACE_MOUNT) + r"/\.wangh/chats/[0-9a-f]{64}", workspace_root):
            raise ValueError("Invalid private conversation directory")
        workspace = _agent_workspace_path(user_id)
        target = workspace / workspace_root.removeprefix(_AGENT_WORKSPACE_MOUNT + "/")
        if not target.parent.resolve().is_relative_to(workspace):
            raise ValueError("Conversation directory escapes the private workspace")

        def remove():
            try:
                if target.is_symlink():
                    target.unlink()
                else:
                    shutil.rmtree(target)
            except FileNotFoundError:
                return False
            return True

        removed = await asyncio.to_thread(remove)
        return {"purged": True, "removed_directories": int(removed)}

    async def maintain_agent_trash(self, user_id: str, operation: str, **kwargs) -> dict:
        return await asyncio.to_thread(_maintain_agent_trash, user_id, operation, **kwargs)

    async def maintain_agent_orphans(self, user_id: str, operation: str, **kwargs) -> dict:
        return await asyncio.to_thread(_maintain_agent_orphans, user_id, operation, **kwargs)

    async def purge_agent_workspace(
        self,
        user_id: str,
        policy_id: str = "default",
    ) -> dict[str, int | bool]:
        """Remove one user's Agent container, private state, and workspace."""
        docker = await self._get_docker()
        containers = await docker.containers.list(
            all=True,
            filters={
                "label": [
                    f"{_MANAGED_BY_LABEL}={_instance_namespace()}",
                    f"openwebui.com/user-id={user_id}",
                    f"openwebui.com/storage-mode={_AGENT_STORAGE_MODE}",
                ]
            },
        )
        for container in containers:
            await container.delete(force=True)

        requested_key = self._key(user_id, policy_id, DEFAULT_CONTEXT_ID)
        for key in list(self._instances):
            if key[0] != user_id:
                continue
            spec = self._specs.get(key) or {}
            if key != requested_key and spec.get("storage_mode") != _AGENT_STORAGE_MODE:
                continue
            self._instances.pop(key, None)
            self._specs.pop(key, None)
            self._activity.pop(key, None)
            self._activity_wall.pop(key, None)
            self._running_checked_at.pop(key, None)
            self._activity_synced_at.pop(key, None)
            self._locks.pop(key, None)
        removed_directories = await asyncio.to_thread(
            _remove_agent_directories,
            user_id,
        )
        return {
            "purged": True,
            "removed_containers": len(containers),
            "removed_directories": removed_directories,
        }

    async def reset(
        self,
        user_id: str,
        policy_id: str,
        context_id: str = DEFAULT_CONTEXT_ID,
        spec: dict | None = None,
    ) -> None:
        if policy_id == GPU_TERMINAL_POLICY:
            return
        if (spec or {}).get("storage_mode") == _AGENT_STORAGE_MODE:
            _clear_directory(_agent_home_path(user_id))
            _clear_directory(_agent_workspace_path(user_id))
            return
        _clear_directory(self._home_dir(user_id, context_id).resolve())

    async def status(self, instance_id: str) -> str:
        docker = await self._get_docker()
        try:
            container = await docker.containers.get(instance_id)
            info = await container.show()
            state = info.get("State", {})
            if state.get("Running"):
                return "running"
            return "stopped"
        except aiodocker.exceptions.DockerError:
            return "missing"

    async def close(self) -> None:
        if self._docker is not None:
            await self._docker.close()
            self._docker = None
