import hashlib
import json
import posixpath
from urllib.parse import quote

from open_webui.env import (
    AGENT_MAX_CONCURRENT_JOBS_PER_USER,
    AGENT_SHARED_CPU_CORES,
    AGENT_SHARED_MEMORY_BYTES,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_WORKSPACE_QUOTA_BYTES,
)

# One private executor filesystem is shared by a user's conversations. These
# Paths are resolved inside the authenticated user's private executor.
AGENT_WORKSPACE_ROOT = "/home/user/workspace"
AGENT_WORKSPACE_ATTACHMENTS_DIRECTORY = ".attachments"
AGENT_WORKSPACE_PROJECTS_DIRECTORY = ".projects"
AGENT_GENERAL_WORKSPACE_DIRECTORY = ".wangh/general"
AGENT_CONVERSATION_WORKSPACE_DIRECTORY = ".wangh/chats"


def normalize_workspace_root(path: str) -> str:
    """Validate a persisted executor path without consulting the WebUI host FS."""
    if not isinstance(path, str) or "\x00" in path or "\\" in path:
        raise ValueError("Invalid workspace directory")
    root = posixpath.normpath(path)
    if not root.startswith(f"{AGENT_WORKSPACE_ROOT}/"):
        raise ValueError("Workspace directory is outside the private workspace")
    return root


def workspace_key(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()


def project_workspace_path(project_id: int) -> str:
    """Return the private Terminal path used as a project's DSH cwd."""
    return (
        f"{AGENT_WORKSPACE_ROOT}/{AGENT_WORKSPACE_PROJECTS_DIRECTORY}/"
        f"{int(project_id)}"
    )


def general_workspace_path(user_id: str) -> str:
    """Return the user-isolated cwd for chats without a project."""
    digest = workspace_key(str(user_id))
    return f"{AGENT_WORKSPACE_ROOT}/{AGENT_GENERAL_WORKSPACE_DIRECTORY}/{digest}"


def conversation_workspace_path(
    project_id: int | None,
    user_id: str,
    chat_id: str | None = None,
    *,
    workspace_root: str | None = None,
) -> str:
    """Return the persisted directory, or the existing unbound/project root."""
    if workspace_root is not None:
        return normalize_workspace_root(workspace_root)
    if project_id is not None:
        return project_workspace_path(project_id)
    if chat_id is not None:
        conversation_id = str(chat_id).strip()
        if (
            not conversation_id
            or conversation_id in {".", ".."}
            or "/" in conversation_id
            or "\\" in conversation_id
            or "\x00" in conversation_id
        ):
            raise ValueError("Invalid conversation workspace id")
        digest = workspace_key(f"{user_id}:{conversation_id}")
        return (
            f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}/"
            f"{digest}"
        )
    return general_workspace_path(user_id)


def conversation_execution_root(
    project_id: int | None, user_id: str, chat_id: str, state: object
) -> str:
    """Return the directory a chat outside any folder actually runs in.

    The native DSH cwd (``workspace_root``) is immutable. Once a chat has been
    moved, deleted out of a folder or branched into its own space, it runs in
    its private per-chat directory instead and the native cwd is an alias.
    """
    if isinstance(state, str):
        try:
            state = json.loads(state)
        except ValueError:
            state = None
    state = state if isinstance(state, dict) else {}
    if state.get("workspace_folder_selected") is True and not state.get("workspace_folder_id"):
        if state.get("workspace_private_root"):
            return normalize_workspace_root(state["workspace_private_root"])
        return conversation_workspace_path(None, user_id, chat_id)
    return conversation_workspace_path(
        project_id, user_id, chat_id, workspace_root=state.get("workspace_root")
    )


def conversation_private_workspace_root(user_id: str, chat_id: str, state: object) -> str:
    """Locate only this conversation's files, excluding shared folder data.

    Old native sessions may retain a folder cwd after moving or branching.
    That cwd is an address alias, never the source of a private file copy.
    """
    state = state if isinstance(state, dict) else {}
    prefix = f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}/"
    private = state.get("workspace_private_root")
    if private:
        root = normalize_workspace_root(private)
        if root.startswith(prefix):
            return root
    if state.get("workspace_folder_selected") is True and not state.get("workspace_folder_id"):
        return conversation_workspace_path(None, user_id, chat_id)
    native = state.get("workspace_root")
    if isinstance(native, str) and native.startswith(prefix):
        return normalize_workspace_root(native)
    return conversation_workspace_path(None, user_id, chat_id)


WORKSPACE_MOVES_KEY = "workspace_moves"


def _json_value(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def workspace_move_entries(value: object) -> tuple[tuple[str, str, str], ...]:
    """Return valid ``(from, to, root)`` records of files moved out of a chat dir.

    ``value`` is a session state or its ``workspace_moves`` list. Invalid
    records are skipped so one stale entry cannot break history links.
    """
    value = _json_value(value)
    if isinstance(value, dict):
        value = _json_value(value.get(WORKSPACE_MOVES_KEY))
    entries = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            source = normalize_workspace_root(item.get("from"))
            target = normalize_workspace_root(item.get("to"))
            root = normalize_workspace_root(item.get("root"))
        except ValueError:
            continue
        if target != root and target.startswith(f"{root}/"):
            entries.append((source, target, root))
    return tuple(entries)


def translate_moved_path(path: object, moves) -> tuple[str, str] | None:
    """Map a path under a moved entry to ``(new path, new root)``, or ``None``."""
    if not isinstance(path, str) or not path.startswith("/"):
        return None
    candidate = posixpath.normpath(path)
    match = None
    for source, target, root in moves:
        if (candidate == source or candidate.startswith(f"{source}/")) and (
            match is None or len(source) > len(match[0])
        ):
            match = (source, target, root)
    if match is None:
        return None
    source, target, root = match
    return target + candidate[len(source):], root


def conversation_history_roots(state: object, *, exclude=()) -> tuple[str, ...]:
    """List the roots a chat ran in before, readable only for history links."""
    state = _json_value(state)
    state = state if isinstance(state, dict) else {}
    previous = _json_value(state.get("workspace_roots"))
    candidates = [
        state.get("workspace_private_root"),
        state.get("workspace_root"),
        *(previous if isinstance(previous, list) else []),
        *(root for _source, _target, root in workspace_move_entries(state)),
    ]
    excluded = {posixpath.normpath(root) for root in exclude if isinstance(root, str)}
    roots = []
    for candidate in candidates:
        try:
            root = normalize_workspace_root(candidate)
        except ValueError:
            continue
        if root not in excluded and root not in roots:
            roots.append(root)
    return tuple(roots)


def unique_entry_name(name: str, taken) -> str:
    """Return ``name`` or ``name (2)``, ``name (3)``…, keeping the extension."""
    if name not in taken:
        return name
    stem, extension = posixpath.splitext(name)
    if not stem:
        stem, extension = name, ""
    index = 2
    while f"{stem} ({index}){extension}" in taken:
        index += 1
    return f"{stem} ({index}){extension}"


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


def workspace_limits() -> dict:
    """Return DSH/Terminal execution quotas, excluding the shared WebUI service.

    Shared values describe the configured runtime budget, not measured host
    memory or a subtraction of control-plane usage from a user's allocation.
    """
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
    identity_user_id: str | None = None,
    run_id: str | None = None,
    job_id: str | None = None,
    session_id: str | None = None,
    context_id: str | None = None,
) -> dict[str, str]:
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
