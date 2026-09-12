"""Keep provider display names and managed models on the same native identity."""

from copy import deepcopy
import time

from open_webui.internal.db import get_db_context
from open_webui.models.models import Model
from open_webui.utils.provider_models import (
    build_connection_model_entries,
    connection_model_source,
    parse_connection_model_entry,
)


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


def sync_connection_model_names(previous_configs, configs, *, db=None):
    """Update direct model rows without changing IDs, presets, parameters or grants."""
    previous_entries, entries = _entries(previous_configs), _entries(configs)
    changed = 0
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
                continue
            entry = binding[1]
            metadata = {**(row.meta or {}), "catalogModelId": entry["model"]}
            if row.name != entry["name"] or row.meta != metadata:
                row.name = entry["name"]
                row.meta = metadata
                row.updated_at = int(time.time())
                changed += 1
        if changed:
            session.commit()
    return changed


def prepare_model_connection_name(configs, form, *, previous=None):
    """Bind a direct model edit and return a connection update only for a rename."""
    if form.base_model_id is not None:
        return None
    binding = _binding(previous or form, _entries(configs))
    if binding is None:
        return None
    index, entry = binding
    form.meta = form.meta.model_copy(update={"catalogModelId": entry["model"]})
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
