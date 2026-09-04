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
        entry.pop("model", None)
        entry.pop("model_id", None)
        entry.pop("upstream_id", None)
        entry.pop("protocol", None)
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


def _legacy_catalog_provider(value: Any, api_type: str) -> str | None:
    """Resolve a legacy row's DSH catalog from its native id and connection.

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
        "anthropic": (("claude-", "anthropic"),),
        "anthropic-messages": (("claude-", "anthropic"),),
        "responses": (
            ("gpt-", "openai"),
            ("grok-", "xai"),
        ),
        "gemini": (("gemini-", "google"),),
        "google-generative-ai": (("gemini-", "google"),),
        "openai": (("deepseek-", "deepseek"),),
        "chat": (("deepseek-", "deepseek"),),
        "completions": (("deepseek-", "deepseek"),),
    }
    for prefix, catalog_provider in rules.get(protocol, ()):
        if native_id.startswith(prefix):
            return catalog_provider
    return None


def _annotate_legacy_row(value: Any, api_type: str) -> Any:
    """Attach official DSH identity to one verifiable legacy row."""

    if isinstance(value, dict):
        entry = copy.deepcopy(value)
        entry.pop("protocol", None)
        entry.pop("api", None)
        if any(
            str(entry.get(key) or "").strip()
            for key in ("catalogProvider", "catalog_provider", "family", "provider_family")
        ):
            return entry
    else:
        entry = {}
    catalog_provider = _legacy_catalog_provider(value, api_type)
    if catalog_provider is None:
        return entry if isinstance(value, dict) else value
    if isinstance(value, dict):
        native_id = _entry_native_id(entry)
        display_name = _model_display(entry) or native_id
    else:
        parts = [part.strip() for part in str(value or "").split(";") if part.strip()]
        native_id = _entry_native_id(value)
        display_name = parts[0] if len(parts) > 1 else native_id
    if not native_id:
        return value
    entry["id"] = native_id
    entry["name"] = display_name
    entry["provider_family"] = catalog_provider
    entry["catalogProvider"] = catalog_provider
    for key in (
        "model",
        "model_id",
        "upstream_id",
        "catalog_provider",
        "family",
        "protocol",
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
        api_type = str(raw.get("api_type") or "openai")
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
    """Keep DeepSeek on one Chat Completions connection and ensure V4 Flash.

    Older candidate databases put DeepSeek behind several incompatible wire
    formats. Move those rows to Chat Completions, or add the canonical V4 Flash
    row when the administrator directory does not contain DeepSeek at all.
    """

    changed = False
    deepseek_rows: list[Any] = []
    chat_types = {"", "openai", "chat", "completions", "openai-completions"}
    for index, raw in list(api_configs.items()):
        if not isinstance(raw, dict):
            continue
        if str(raw.get("api_type") or "").casefold() in chat_types:
            continue
        found: list[Any] = []
        rows = raw.get("models") if "models" in raw else raw.get("model_ids", [])
        if isinstance(rows, dict):
            keep: dict[str, Any] = {}
            for model_id, config in rows.items():
                row = {**config, "id": model_id} if isinstance(config, dict) else {"id": model_id}
                if _deepseek_entry(row):
                    found.append(_entry_with_metadata(row))
                else:
                    keep[model_id] = config
        elif isinstance(rows, (list, tuple)):
            keep = []
            for row in rows:
                if _deepseek_entry(row):
                    found.append(_entry_with_metadata(row))
                else:
                    keep.append(row)
        else:
            continue
        if not found:
            continue
        deepseek_rows.extend(found)
        target_key = "models" if "models" in raw else "model_ids"
        raw[target_key] = keep
        changed = True

    flash_present = any(
        _entry_native_id(row).casefold() == "deepseek-v4-flash"
        for row in deepseek_rows
    )
    for raw in api_configs.values():
        if not isinstance(raw, dict) or str(
            raw.get("api_type") or ""
        ).casefold() not in chat_types:
            continue
        rows = raw.get("models") if "models" in raw else raw.get("model_ids", [])
        if isinstance(rows, dict):
            entries = [
                {**config, "id": model_id}
                if isinstance(config, dict)
                else {"id": model_id}
                for model_id, config in rows.items()
            ]
        elif isinstance(rows, (list, tuple)):
            entries = rows
        else:
            continue
        if any(
            _entry_native_id(row).casefold() == "deepseek-v4-flash"
            for row in entries
        ):
            flash_present = True
            break
    if not flash_present:
        deepseek_rows = [
            *deepseek_rows,
            {
                "id": "deepseek-v4-flash",
                "name": "DeepSeek V4 Flash",
                "provider_family": "deepseek",
                "catalogProvider": "deepseek",
            }
        ]
    if not deepseek_rows:
        return changed

    # All candidate slots use one New API endpoint and key, so an existing
    # Chat Completions connection is the exact route to extend.
    # Reusing it keeps restored urlIdx references stable and avoids growing a
    # new connection on every repair.
    target_index: int | None = None
    for index, raw in api_configs.items():
        if not isinstance(raw, dict) or str(
            raw.get("api_type") or ""
        ).casefold() not in chat_types:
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
    source_key = "models" if "models" in target else "model_ids"
    existing_rows = target.get(source_key, [])
    if not existing_rows:
        row = deepseek_rows[0]
        target["models"] = {
            _entry_native_id(row): {
                key: value for key, value in row.items() if key != "id"
            }
        }
        target.pop("model_ids", None)
        return True
    if isinstance(existing_rows, dict):
        configured = copy.deepcopy(existing_rows)
        existing_ids = {str(model_id).casefold() for model_id in configured}
        for row in deepseek_rows:
            native_id = _entry_native_id(row)
            if native_id and native_id.casefold() not in existing_ids:
                configured[native_id] = {
                    key: value for key, value in row.items() if key != "id"
                }
                existing_ids.add(native_id.casefold())
        target["models"] = configured
        target.pop("model_ids", None)
        return True

    existing_rows = list(existing_rows) if isinstance(existing_rows, (list, tuple)) else []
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
