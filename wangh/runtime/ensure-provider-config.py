#!/usr/bin/env python3
"""Make a candidate's persisted provider configuration use its New API relay.

Restored OpenWebUI databases may contain provider URLs that only exist in the
production Docker network.  The candidate opts into this script explicitly so
the persisted model metadata remains available while every provider slot uses
the candidate-only New API endpoint and credential.
"""

from __future__ import annotations

import copy
import json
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
        raise RuntimeError(
            f"{name} is required when candidate provider enforcement is enabled"
        )
    return result


def _model_display(value: Any) -> str:
    """Return the display half of an OpenWebUI model mapping."""

    if isinstance(value, dict):
        return str(
            value.get("name") or value.get("display_name") or value.get("id") or ""
        ).strip()
    return str(value or "").split(";", 1)[0].strip()


def _model_family(value: Any) -> str:
    """Return only an explicitly persisted catalog/provider family.

    Display names and administrator tags are presentation data.  Guessing a
    provider from their first word is especially dangerous for labels such as
    ``China OpenAI`` and can route a model through the wrong DSH adapter.
    """

    if isinstance(value, dict):
        for key in (
            "catalogProvider",
            "catalog_provider",
            "provider_family",
            "family",
        ):
            family = str(value.get(key) or "").strip().casefold().replace("_", "-")
            if family:
                return family
    return ""


def _deepseek_entry(value: Any) -> bool:
    family = _model_family(value)
    if family in {"deepseek", "deepseek-ai", "deepseek-official"}:
        return True
    # A legacy string row is safe to classify only from its native model-id
    # half (``Display name;deepseek-*``), never from the display label.
    native_id = _entry_native_id(value)
    return native_id.casefold().startswith("deepseek-")


def _entry_with_metadata(value: Any) -> Any:
    """Make one model row explicit in the DSH/pi-ai vocabulary.

    Structured rows are the preferred persisted form. Legacy string rows are
    retained when they do not need metadata so unrelated administrator models
    keep their exact spelling and ordering.
    """

    if isinstance(value, dict):
        entry = copy.deepcopy(value)
        native_id = str(
            entry.get("model")
            or entry.get("model_id")
            or entry.get("upstream_id")
            or entry.get("id")
            or ""
        ).strip()
        display_name = str(
            entry.get("name")
            or entry.get("display_name")
            or entry.get("id")
            or native_id
        ).strip()
        if native_id:
            entry["id"] = native_id
        if display_name:
            entry["name"] = display_name
        entry["provider_family"] = "deepseek"
        entry["catalogProvider"] = "deepseek"
        entry["protocol"] = "openai-completions"
        entry.pop("model", None)
        entry.pop("model_id", None)
        entry.pop("upstream_id", None)
        entry.pop("api", None)
        return entry
    parts = [part.strip() for part in str(value or "").split(";") if part.strip()]
    if len(parts) != 2:
        return value
    return {
        "id": parts[1].split(",", 1)[0].strip(),
        "name": parts[0],
        "provider_family": "deepseek",
        "catalogProvider": "deepseek",
        "protocol": "openai-completions",
    }


def _entry_native_id(value: Any) -> str:
    if isinstance(value, dict):
        return str(
            value.get("model")
            or value.get("model_id")
            or value.get("upstream_id")
            or value.get("id")
            or ""
        ).strip()
    parts = [part.strip() for part in str(value or "").split(";")]
    return (parts[1] if len(parts) > 1 else parts[0]).split(",", 1)[0].strip()


def _legacy_catalog_metadata(value: Any, api_type: str) -> tuple[str, str] | None:
    """Resolve a legacy row from its native id and wire protocol only.

    Display names and administrator tags are presentation data.  They are
    deliberately excluded here.  The prefixes below are the stable model-id
    namespaces used by the installed DSH catalog and only run during the
    candidate's idempotent startup migration, never while routing a request.
    """

    native_id = _entry_native_id(value).casefold()
    if not native_id:
        return None
    protocol = api_type.casefold().replace("_", "-")
    rules = {
        "anthropic": (("claude-", "anthropic", "anthropic-messages"),),
        "anthropic-messages": (("claude-", "anthropic", "anthropic-messages"),),
        "responses": (
            ("gpt-", "openai", "openai-responses"),
            ("grok-", "xai", "openai-responses"),
        ),
        "gemini": (("gemini-", "google", "google-generative-ai"),),
        "google-generative-ai": (("gemini-", "google", "google-generative-ai"),),
        # Chat Completions is retained for DeepSeek's official adapter.  GPT
        # and Grok rows on this protocol remain hand-declared because their
        # catalog entries speak Responses, not Chat Completions.
        "openai": (("deepseek-", "deepseek", "openai-completions"),),
        "chat": (("deepseek-", "deepseek", "openai-completions"),),
        "completions": (("deepseek-", "deepseek", "openai-completions"),),
    }
    for prefix, catalog_provider, native_protocol in rules.get(protocol, ()):
        if native_id.startswith(prefix):
            return catalog_provider, native_protocol
    return None


def _annotate_legacy_row(value: Any, api_type: str) -> Any:
    """Attach official DSH identity to one verifiable legacy row."""

    if isinstance(value, dict) and any(
        str(value.get(key) or "").strip()
        for key in ("catalogProvider", "catalog_provider", "family", "provider_family")
    ):
        return value
    metadata = _legacy_catalog_metadata(value, api_type)
    if metadata is None:
        return value
    catalog_provider, protocol = metadata
    if isinstance(value, dict):
        entry = copy.deepcopy(value)
        native_id = _entry_native_id(entry)
        display_name = _model_display(entry) or native_id
    else:
        parts = [part.strip() for part in str(value or "").split(";") if part.strip()]
        native_id = _entry_native_id(value)
        display_name = parts[0] if len(parts) > 1 else native_id
        entry = {}
    if not native_id:
        return value
    entry["id"] = native_id
    entry["name"] = display_name
    entry["provider_family"] = catalog_provider
    entry["catalogProvider"] = catalog_provider
    entry["protocol"] = protocol
    for key in (
        "model",
        "model_id",
        "upstream_id",
        "catalog_provider",
        "family",
        "api",
    ):
        entry.pop(key, None)
    return entry


def _annotate_legacy_connection_models(api_configs: dict[str, Any]) -> bool:
    """Upgrade verifiable legacy model rows without guessing labels."""

    changed = False
    for raw in api_configs.values():
        if not isinstance(raw, dict):
            continue
        api_type = str(raw.get("api_type") or "")
        if not api_type:
            continue
        key = "models" if "models" in raw else "model_ids"
        rows = raw.get(key)
        if isinstance(rows, list):
            updated = [_annotate_legacy_row(row, api_type) for row in rows]
            if updated != rows:
                raw[key] = updated
                changed = True
        elif isinstance(rows, tuple):
            updated = [_annotate_legacy_row(row, api_type) for row in rows]
            if updated != list(rows):
                raw[key] = updated
                changed = True
        elif isinstance(rows, dict):
            updated: dict[str, Any] = {}
            for model_id, config in rows.items():
                if isinstance(config, dict):
                    source = {**config, "id": model_id}
                    annotated = _annotate_legacy_row(source, api_type)
                    annotated.pop("id", None)
                else:
                    annotated = config
                updated[model_id] = annotated
            if updated != rows:
                raw[key] = updated
                changed = True
    return changed


def _split_deepseek_connection(
    api_configs: dict[str, Any], api_keys: list[Any], base_urls: list[Any]
) -> bool:
    """Split DeepSeek rows out of a legacy Anthropic connection.

    Older candidate databases put DeepSeek and Claude behind one
    ``api_type=anthropic`` row. DSH cannot infer a wire adapter from that
    presentation label. Keep Claude in place and append one explicit OpenAI
    Chat Completions row for DeepSeek, preserving the URL/key index arrays.
    """

    changed = False
    deepseek_rows: list[Any] = []
    for index, raw in list(api_configs.items()):
        if (
            not isinstance(raw, dict)
            or str(raw.get("api_type") or "").casefold() != "anthropic"
        ):
            continue
        rows = raw.get("models") if "models" in raw else raw.get("model_ids", [])
        if not isinstance(rows, (list, tuple)):
            continue
        keep: list[Any] = []
        found: list[Any] = []
        for row in rows:
            if _deepseek_entry(row):
                found.append(_entry_with_metadata(row))
            else:
                keep.append(row)
        if not found:
            continue
        deepseek_rows.extend(found)
        target_key = "models" if "models" in raw else "model_ids"
        if keep:
            raw[target_key] = keep
        else:
            raw["model_ids"] = []
            raw.pop("models", None)
        changed = True

    if not deepseek_rows:
        return changed

    # All candidate slots are normalized to one New API endpoint and key, so
    # an existing Chat Completions connection is the exact route to extend.
    # Reusing it keeps restored urlIdx references stable and avoids growing a
    # new connection on every repair.
    target_index: int | None = None
    for index, raw in api_configs.items():
        if not isinstance(raw, dict) or str(
            raw.get("api_type") or ""
        ).casefold() not in {"openai", "chat", "completions"}:
            continue
        target_index = int(index)
        if raw.get("enable", True) is not False:
            break
    if target_index is None:
        target_index = max((int(index) for index in api_configs), default=-1) + 1
        api_configs[str(target_index)] = {}
    while len(base_urls) <= target_index:
        base_urls.append(base_urls[0] if base_urls else "")
    while len(api_keys) <= target_index:
        api_keys.append(api_keys[0] if api_keys else "")
    target = api_configs[str(target_index)]
    target.update(
        {
            "enable": True,
            "api_type": "openai",
            "auth_type": target.get("auth_type", "bearer"),
        }
    )
    existing_rows = (
        target.get("models") if "models" in target else target.get("model_ids", [])
    )
    existing_rows = (
        list(existing_rows) if isinstance(existing_rows, (list, tuple)) else []
    )
    existing_ids = {
        _entry_native_id(row).casefold()
        for row in existing_rows
        if _entry_native_id(row)
    }
    for row in deepseek_rows:
        native_id = _entry_native_id(row).casefold()
        if native_id and native_id not in existing_ids:
            existing_rows.append(row)
            existing_ids.add(native_id)
    target["models"] = existing_rows
    target.pop("model_ids", None)
    return True


def _sync_openai_redis_config(openai: dict[str, Any]) -> None:
    """Keep AppConfig's Redis mirror aligned with the migrated database row.

    The candidate migration runs in a short-lived process before Uvicorn.
    ``save_config`` updates the database, but an earlier WebUI process may have
    left PersistentConfig values in Redis.  AppConfig gives those values
    precedence, so failing to update them can restore an obsolete protocol
    directory immediately after a successful migration.
    """

    redis_url = str(
        os.environ.get("REDIS_URL") or os.environ.get("WEBSOCKET_REDIS_URL") or ""
    ).strip()
    if not redis_url:
        return

    import redis

    prefix = str(os.environ.get("REDIS_KEY_PREFIX") or "open-webui").strip()
    values = {
        "OPENAI_API_BASE_URLS": openai["api_base_urls"],
        "OPENAI_API_KEYS": openai["api_keys"],
        "OPENAI_API_CONFIGS": openai["api_configs"],
    }
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    try:
        with client.pipeline(transaction=True) as pipeline:
            for name, value in values.items():
                pipeline.set(
                    f"{prefix}:config:{name}",
                    json.dumps(value, ensure_ascii=False, separators=(",", ":")),
                )
            pipeline.execute()
    finally:
        client.close()


def enforce() -> bool:
    if not _enabled():
        return False

    base_url = _as_nonempty(
        os.environ.get("OPENAI_API_BASE_URL"), "OPENAI_API_BASE_URL"
    )
    api_key = _as_nonempty(os.environ.get("OPENAI_API_KEY"), "OPENAI_API_KEY")

    config = copy.deepcopy(get_config())
    openai = config.setdefault("openai", {})
    if not isinstance(openai, dict):
        openai = {}
        config["openai"] = openai

    old_urls = openai.get("api_base_urls")
    old_keys = openai.get("api_keys")
    slot_count = max(
        len(old_urls) if isinstance(old_urls, list) else 0,
        len(old_keys) if isinstance(old_keys, list) else 0,
        (
            max(
                (
                    int(index) + 1
                    for index in (openai.get("api_configs") or {})
                    if str(index).isdigit()
                ),
                default=0,
            )
            if isinstance(openai.get("api_configs"), dict)
            else 0
        ),
        1,
    )

    # Keep the existing slot count and api_configs/model aliases intact. Model
    # records store urlIdx values, so collapsing the arrays would invalidate
    # restored models even though the provider itself is reachable.
    openai["api_base_urls"] = [base_url] * slot_count
    openai["api_keys"] = [api_key] * slot_count
    if not isinstance(openai.get("api_configs"), dict):
        openai["api_configs"] = {}
    # Normalize the restored administrator directory before DSH sees it. The
    # operation is idempotent: a second boot finds the already-separated
    # OpenAI row and does not duplicate DeepSeek entries.
    _split_deepseek_connection(
        openai["api_configs"],
        openai["api_keys"],
        openai["api_base_urls"],
    )
    _annotate_legacy_connection_models(openai["api_configs"])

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

    changed = config != get_config()
    if changed:
        save_config(config)
    # Run this even when the database was already migrated: Redis may still
    # contain values written by the previous image.
    _sync_openai_redis_config(openai)
    return changed


if __name__ == "__main__":
    changed = enforce()
    print("candidate provider configuration " + ("updated" if changed else "ready"))
