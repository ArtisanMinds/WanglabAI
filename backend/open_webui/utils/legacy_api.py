"""Tombstones for OpenWebUI capability APIs removed from WanglabAI."""

from __future__ import annotations


REMOVED_API_PREFIXES = frozenset(
    {
        "/api/v1/configs/terminal_servers",
        "/api/v1/configs/tool_servers",
        "/api/v1/functions",
        "/api/v1/prompts",
        "/api/v1/skills",
        "/api/v1/terminals",
        "/api/v1/tools",
    }
)

# Exact WangH paths removed after their lifecycle moved to the native DSH
# surface. They must not shadow the live workspace subroutes below them.
REMOVED_API_PATHS = frozenset(
    {
        "/api/v1/wanglab/agents/runtime/warmup",
        "/api/v1/wanglab/agents/workspace",
    }
)


def is_removed_api_path(path: object) -> bool:
    """Return whether *path* addresses a removed legacy capability surface."""

    normalized = str(path or "").rstrip("/") or "/"
    return normalized in REMOVED_API_PATHS or any(
        normalized == prefix or normalized.startswith(f"{prefix}/")
        for prefix in REMOVED_API_PREFIXES
    )


__all__ = ["REMOVED_API_PATHS", "REMOVED_API_PREFIXES", "is_removed_api_path"]
