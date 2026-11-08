"""Admin configuration for per-user memory (persisted in the config table)."""

from __future__ import annotations

import os
from typing import Any

from open_webui.utils.user_memory.recall import DEFAULT_TOKEN_BUDGET, DEFAULT_TOP_K

_KEYS = (
    "ENABLE_USER_MEMORY",
    "USER_MEMORY_MODEL",
    "USER_MEMORY_RECALL_TOP_K",
    "USER_MEMORY_RECALL_TOKEN_BUDGET",
)

DEFAULTS: dict[str, Any] = {
    # Available to every account; each user still opts in (default off).
    "ENABLE_USER_MEMORY": os.environ.get("ENABLE_USER_MEMORY", "True").lower() == "true",
    "USER_MEMORY_MODEL": os.environ.get("USER_MEMORY_MODEL", ""),
    "USER_MEMORY_RECALL_TOP_K": int(os.environ.get("USER_MEMORY_RECALL_TOP_K", DEFAULT_TOP_K)),
    "USER_MEMORY_RECALL_TOKEN_BUDGET": int(
        os.environ.get("USER_MEMORY_RECALL_TOKEN_BUDGET", DEFAULT_TOKEN_BUDGET)
    ),
}

_PATHS = {
    "ENABLE_USER_MEMORY": "user_memory.enable",
    "USER_MEMORY_MODEL": "user_memory.model",
    "USER_MEMORY_RECALL_TOP_K": "user_memory.recall.top_k",
    "USER_MEMORY_RECALL_TOKEN_BUDGET": "user_memory.recall.token_budget",
}


def install(app_config) -> None:
    """Attach PersistentConfig entries to ``app.state.config`` once at startup."""
    from open_webui.config import PersistentConfig

    for key in _KEYS:
        setattr(app_config, key, PersistentConfig(key, _PATHS[key], DEFAULTS[key]))


def read(app_config) -> dict[str, Any]:
    """Current values; falls back to defaults when ``install`` never ran (tests)."""
    values: dict[str, Any] = {}
    for key in _KEYS:
        try:
            values[key] = getattr(app_config, key)
        except (AttributeError, KeyError):
            values[key] = DEFAULTS[key]
    values["USER_MEMORY_RECALL_TOP_K"] = max(1, min(10, int(values["USER_MEMORY_RECALL_TOP_K"] or DEFAULT_TOP_K)))
    values["USER_MEMORY_RECALL_TOKEN_BUDGET"] = max(
        200, min(4000, int(values["USER_MEMORY_RECALL_TOKEN_BUDGET"] or DEFAULT_TOKEN_BUDGET))
    )
    values["ENABLE_USER_MEMORY"] = bool(values["ENABLE_USER_MEMORY"])
    values["USER_MEMORY_MODEL"] = str(values["USER_MEMORY_MODEL"] or "")
    return values


def write(app_config, values: dict[str, Any]) -> dict[str, Any]:
    for key in _KEYS:
        if key in values:
            setattr(app_config, key, values[key])
    return read(app_config)
