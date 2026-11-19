"""Keep managed models on the same native identity as their connection entries."""

from copy import deepcopy
import logging
import time

from open_webui.internal.db import get_db_context
from open_webui.models.access_grants import AccessGrant
from open_webui.models.models import Model
from open_webui.utils.model_presentation import with_default_model_group
from open_webui.utils.provider_models import (
    build_connection_model_entries,
    connection_model_source,
    connection_api_type,
    has_configured_connection_models,
    parse_connection_model_entry,
)

log = logging.getLogger(__name__)


def _entries(configs):
    return [
        (index, entry)
        for index, config in configs.items()
        for entry in build_connection_model_entries(config)
        if entry.get("model")
    ]


def _binding(model, entries):
    if model.base_model_id is not None:
        return None
    meta = model.meta.model_dump() if hasattr(model.meta, "model_dump") else model.meta or {}
    for value in (meta.get("catalogModelId"), model.id, model.name):
        key = str(value or "").strip().casefold()
        if not key:
            continue
        for fields in (("model", "id"), ("name",)):
            matches = [
                item for item in entries
                if any(str(item[1].get(field) or "").casefold() == key for field in fields)
            ]
            if matches:
                return matches[0]
    return None


def sync_connection_model_names(previous_configs, configs, *, previous_urls=(), urls=(), groups=(), db=None):
    """Sync direct model names, catalog providers and display groups, and remove
    managed models the admin dropped from their connection."""
    previous_entries, entries = _entries(previous_configs), _entries(configs)
    changed = 0
    removed: list[str] = []
    with get_db_context(db) as session:
        rows = session.query(Model).filter(Model.base_model_id.is_(None)).order_by(Model.id).with_for_update()
        for row in rows:
            previous = _binding(row, previous_entries)
            binding = None
            if previous:
                matches = [item for item in entries if item[1]["model"] == previous[1]["model"]]
                binding = next((item for item in matches if item[0] == previous[0]), next(iter(matches), None))
            binding = binding or _binding(row, entries)
            if binding is None:
                if previous and _removed_from_connections(
                    previous, previous_configs, configs, previous_urls=previous_urls, urls=urls
                ):
                    removed.append(row.id)
                continue
            entry = binding[1]
            metadata = {**(row.meta or {}), "catalogModelId": entry["model"]}
            provider = entry.get("catalogProvider") or entry.get("provider_family")
            previous_provider = (previous[1].get("catalogProvider") or previous[1].get("provider_family")) if previous else None
            if provider:
                metadata["catalogProvider"] = provider
            elif previous_provider:
                metadata.pop("catalogProvider", None)
            metadata = with_default_model_group(
                metadata, model_id=entry["model"], provider=provider or "", groups=groups,
                api_type=entry.get("provider"),
                reset=previous_provider != provider or bool(
                    previous and previous[1].get("provider") == "image" and entry.get("provider") != "image"
                ),
            )
            if row.name != entry["name"] or row.meta != metadata:
                row.name = entry["name"]
                row.meta = metadata
                row.updated_at = int(time.time())
                changed += 1
        if removed:
            # Usage, billing, run and chat rows keep model ids as plain strings,
            # so removing the definition leaves history intact. Presets built on
            # a removed model are deactivated, not deleted, to keep their prompts.
            session.query(AccessGrant).filter(
                AccessGrant.resource_type == "model", AccessGrant.resource_id.in_(removed)
            ).delete(synchronize_session=False)
            session.query(Model).filter(Model.id.in_(removed)).delete(synchronize_session=False)
            session.query(Model).filter(
                Model.base_model_id.in_(removed), Model.is_active.is_(True)
            ).update({"is_active": False, "updated_at": int(time.time())}, synchronize_session=False)
            log.info("Removed models dropped from connections: %s", ", ".join(removed))
            changed += len(removed)
        if changed:
            session.commit()
    return changed


def _connection_identity(url, config):
    return (
        str(url or "").strip().rstrip("/").casefold(),
        connection_api_type(config.get("api_type")),
    )


def _config_for(configs, index, url=""):
    return configs.get(str(index), configs.get(url, {}))


def _removed_from_connections(previous, previous_configs, configs, *, previous_urls=(), urls=()):
    """Whether an explicitly listed model was dropped by the admin.

    A connection with no explicit model list serves the provider's full
    directory, so emptying a list is not a removal; deleting the connection is.
    """
    index = previous[0]
    position = int(index) if str(index).isdigit() else len(previous_urls)
    if position < len(previous_urls):
        previous_url = previous_urls[position]
        previous_config = _config_for(previous_configs, index, previous_url)
        identity = _connection_identity(previous_url, previous_config)
        remaining = [
            _config_for(configs, new_index, url)
            for new_index, url in enumerate(urls)
            if _connection_identity(url, _config_for(configs, new_index, url)) == identity
        ]
        if not remaining:
            return True
        return all(has_configured_connection_models(config) for config in remaining)
    if index not in configs:
        return index in previous_configs
    return has_configured_connection_models(configs[index])


def prepare_model_connection_name(configs, form, *, previous=None, groups=()):
    """Bind a direct model edit and return a connection update only for a rename."""
    if form.base_model_id is not None:
        return None
    binding = _binding(previous or form, _entries(configs))
    if binding is None:
        return None
    index, entry = binding
    provider = entry.get("catalogProvider") or entry.get("provider_family")
    form.meta = form.meta.model_copy(update=with_default_model_group(
        {**form.meta.model_dump(), "catalogModelId": entry["model"],
         **({"catalogProvider": provider} if provider else {})},
        model_id=entry["model"], provider=provider or "", groups=groups,
        api_type=entry.get("provider"),
    ))
    old_name = previous.name if previous is not None else entry["name"]
    if form.name == old_name:
        form.name = entry["name"]
        return None
    form.name = form.name.strip() or entry["model"]
    if form.name == entry["name"]:
        return None

    updated = deepcopy(configs)
    connection = updated[index]
    source = connection_model_source(connection)

    def rename(raw, model_id=None):
        parsed = parse_connection_model_entry(
            connection.get("api_type"),
            {**raw, "id": model_id} if model_id is not None and isinstance(raw, dict) else raw,
        )
        if not parsed or parsed.get("model") != entry["model"]:
            return raw
        if isinstance(raw, dict):
            result = {**raw, "name": form.name}
            result.pop("display_name", None)
            return result
        return {
            "id": parsed["model"], "name": form.name,
            **({"provider_family": parsed["provider_family"]} if parsed.get("provider_family") else {}),
        }

    source_key = "models" if "models" in connection else "model_ids"
    connection[source_key] = (
        {model_id: rename(raw, model_id) for model_id, raw in source.items()}
        if isinstance(source, dict) else [rename(raw) for raw in source]
    )
    return updated
