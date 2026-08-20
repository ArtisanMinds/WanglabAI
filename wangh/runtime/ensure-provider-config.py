#!/usr/bin/env python3
"""Make a candidate's persisted provider configuration use its New API relay.

Restored OpenWebUI databases may contain provider URLs that only exist in the
production Docker network.  The candidate opts into this script explicitly so
the persisted model metadata remains available while every provider slot uses
the candidate-only New API endpoint and credential.
"""

from __future__ import annotations

import copy
import os
import sys
from typing import Any

from open_webui.config import get_config, save_config


def _enabled() -> bool:
    return os.environ.get("WANGLAB_ENFORCE_NEW_API_CONFIG", "false").lower() in {
        "1",
        "true",
        "yes",
    }


def _as_nonempty(value: Any, name: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise RuntimeError(f"{name} is required when candidate provider enforcement is enabled")
    return result


def enforce() -> bool:
    if not _enabled():
        return False

    base_url = _as_nonempty(os.environ.get("OPENAI_API_BASE_URL"), "OPENAI_API_BASE_URL")
    api_key = _as_nonempty(os.environ.get("OPENAI_API_KEY"), "OPENAI_API_KEY")

    config = get_config()
    openai = config.setdefault("openai", {})
    if not isinstance(openai, dict):
        openai = {}
        config["openai"] = openai

    old_urls = openai.get("api_base_urls")
    old_keys = openai.get("api_keys")
    slot_count = max(
        len(old_urls) if isinstance(old_urls, list) else 0,
        len(old_keys) if isinstance(old_keys, list) else 0,
        1,
    )

    # Keep the existing slot count and api_configs/model aliases intact. Model
    # records store urlIdx values, so collapsing the arrays would invalidate
    # restored models even though the provider itself is reachable.
    openai["api_base_urls"] = [base_url] * slot_count
    openai["api_keys"] = [api_key] * slot_count
    if not isinstance(openai.get("api_configs"), dict):
        openai["api_configs"] = {}

    # A restored config may contain the platform Agent terminal from an older
    # deployment without access grants.  This terminal is a broker for
    # per-user isolated workspaces, so every authenticated user needs read
    # access to the connection itself; the terminal backend still derives the
    # workspace and container identity from the authenticated user/run.
    terminal_server = config.get("terminal_server")
    if isinstance(terminal_server, dict):
        connections = terminal_server.get("connections")
        if isinstance(connections, list):
            for connection in connections:
                if not isinstance(connection, dict):
                    continue
                policy = connection.get("config")
                if not isinstance(policy, dict) or not policy.get(
                    "agent_policy_enabled"
                ):
                    continue
                grants = policy.get("access_grants")
                if not isinstance(grants, list):
                    grants = []
                    policy["access_grants"] = grants
                wildcard_read = {
                    "principal_type": "user",
                    "principal_id": "*",
                    "permission": "read",
                }
                if not any(
                    isinstance(grant, dict)
                    and grant.get("principal_type") == "user"
                    and grant.get("principal_id") == "*"
                    and grant.get("permission") == "read"
                    for grant in grants
                ):
                    grants.append(wildcard_read)

    if config == get_config():
        return False
    save_config(config)
    return True


if __name__ == "__main__":
    changed = enforce()
    print("candidate provider configuration " + ("updated" if changed else "ready"))
