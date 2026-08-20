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


def is_removed_api_path(path: object) -> bool:
    """Return whether *path* addresses a removed legacy capability surface."""

    normalized = str(path or "").rstrip("/") or "/"
    return any(
        normalized == prefix or normalized.startswith(f"{prefix}/")
        for prefix in REMOVED_API_PREFIXES
    )


__all__ = ["REMOVED_API_PREFIXES", "is_removed_api_path"]
