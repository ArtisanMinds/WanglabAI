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
        return conversation_workspace_path(None, user_id, chat_id)
    return conversation_workspace_path(
        project_id, user_id, chat_id, workspace_root=state.get("workspace_root")
    )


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
