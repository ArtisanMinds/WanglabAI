import asyncio
import logging
import time
from typing import Any
from urllib.parse import quote

import aiohttp

from open_webui.env import (
    AGENT_TERMINAL_POLICY_AUTOCONFIGURE,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_WORKSPACE_QUOTA_BYTES,
)

log = logging.getLogger(__name__)

_POLICY_CACHE_TTL = 300.0
_policy_cache: dict[tuple[str, str], float] = {}
_policy_locks: dict[tuple[str, str], asyncio.Lock] = {}


class AgentTerminalPolicyError(RuntimeError):
    pass


def _number(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _size_bytes(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    suffixes = {"ki": 1024, "mi": 1024**2, "gi": 1024**3, "ti": 1024**4}
    suffix = text[-2:].lower()
    multiplier = suffixes.get(suffix, 1)
    number = text[:-2] if suffix in suffixes else text
    parsed = _number(number)
    return int(parsed * multiplier) if parsed is not None else None


def expected_agent_policy() -> dict[str, Any]:
    return {
        "cpu_limit": str(AGENT_USER_CPU_CORES),
        "memory_limit": str(AGENT_USER_MEMORY_BYTES),
        "storage": str(AGENT_WORKSPACE_QUOTA_BYTES),
        "storage_mode": "per-user",
    }


def policy_matches(data: Any, expected: dict[str, Any] | None = None) -> bool:
    if not isinstance(data, dict):
        return False
    expected = expected or expected_agent_policy()
    return bool(
        _number(data.get("cpu_limit")) == _number(expected.get("cpu_limit"))
        and _size_bytes(data.get("memory_limit"))
        == _size_bytes(expected.get("memory_limit"))
        and _size_bytes(data.get("storage")) == _size_bytes(expected.get("storage"))
        and data.get("storage_mode") == expected.get("storage_mode")
    )


async def ensure_agent_terminal_policy(connection: dict) -> None:
    config = connection.get("config") or {}
    if not isinstance(config, dict) or not config.get("agent_policy_enabled"):
        return
    if not AGENT_TERMINAL_POLICY_AUTOCONFIGURE:
        return

    base_url = str(connection.get("url") or "").rstrip("/")
    policy_id = str(config.get("agent_policy_id") or AGENT_TERMINAL_POLICY_ID).strip()
    if not base_url or not policy_id:
        raise AgentTerminalPolicyError("Agent Terminal policy ID is not configured")
    if connection.get("auth_type", "bearer") != "bearer" or not connection.get("key"):
        log.debug(
            "Skipping Agent Terminal policy auto-configuration for non-admin connection %s",
            connection.get("id") or base_url,
        )
        return

    cache_key = (base_url, policy_id)
    if _policy_cache.get(cache_key, 0) > time.monotonic():
        return

    lock = _policy_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        if _policy_cache.get(cache_key, 0) > time.monotonic():
            return

        url = f"{base_url}/api/v1/policies/{quote(policy_id, safe='')}"
        headers = {
            "Authorization": f"Bearer {connection['key']}",
            "Content-Type": "application/json",
        }
        timeout = aiohttp.ClientTimeout(total=15, connect=5)
        expected = expected_agent_policy()
        current: dict[str, Any] = {}

        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            async with session.get(url, headers=headers) as response:
                if response.status == 200:
                    payload = await response.json(content_type=None)
                    current = payload.get("data") if isinstance(payload, dict) else {}
                    current = current if isinstance(current, dict) else {}
                elif response.status != 404:
                    detail = (await response.text())[:500]
                    raise AgentTerminalPolicyError(
                        f"Unable to read Agent Terminal policy ({response.status}): {detail}"
                    )

            if not policy_matches(current, expected):
                body = {**current, **expected}
                async with session.put(url, headers=headers, json=body) as response:
                    detail = await response.text()
                    if response.status != 200:
                        raise AgentTerminalPolicyError(
                            f"Unable to configure Agent Terminal policy ({response.status}): "
                            f"{detail[:500]}"
                        )
                    try:
                        configured = await response.json(content_type=None)
                    except (aiohttp.ContentTypeError, ValueError):
                        configured = {}
                    configured_data = (
                        configured.get("data") if isinstance(configured, dict) else {}
                    )
                    if not policy_matches(configured_data, expected):
                        raise AgentTerminalPolicyError(
                            "Agent Terminal policy was clamped below the configured resource limits"
                        )

        _policy_cache[cache_key] = time.monotonic() + _POLICY_CACHE_TTL
