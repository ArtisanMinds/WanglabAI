"""Prepare the mixed Chat/image connection split without changing credentials."""

from copy import deepcopy

from open_webui.utils.image_generation import image_model_family
from open_webui.utils.provider_models import build_connection_model_entries


def split_mixed_image_connection(configs, urls, keys, source_index, chat_index):
    """Return a migrated copy; reject routes whose connection settings differ."""
    result = deepcopy(configs)
    source, target = result[str(source_index)], result[str(chat_index)]
    if source.get("api_type") != "openai" or target.get("api_type") != "openai":
        raise ValueError("Both connections must use Chat protocol")
    if urls[source_index] != urls[chat_index] or keys[source_index] != keys[chat_index]:
        raise ValueError("Connection addresses or credentials differ")
    ignored = {"models", "model_ids", "image_options_transport"}
    if {k: v for k, v in source.items() if k not in ignored} != {k: v for k, v in target.items() if k not in ignored}:
        raise ValueError("Connection settings differ")
    rows = source.get("models")
    target_rows = target.get("models")
    if not isinstance(rows, list) or not isinstance(target_rows, list):
        raise ValueError("Expected structured model lists")
    if any(not isinstance(row, dict) for row in rows + target_rows):
        raise ValueError("Expected structured model entries")
    images, chat = [], []
    for row in rows:
        entries = build_connection_model_entries({"api_type": "openai", "models": [row]})
        if len(entries) != 1:
            raise ValueError("Invalid model entry")
        (images if image_model_family(entries[0]["model"]) else chat).append(row)
    if not images:
        raise ValueError("No recognized image models in source connection")
    existing = {entry["model"].casefold() for entry in build_connection_model_entries(target)}
    for row in chat:
        model_id = build_connection_model_entries({"api_type": "openai", "models": [row]})[0]["model"].casefold()
        if model_id in existing:
            raise ValueError("Duplicate Chat model")
        existing.add(model_id)
    source["models"] = images
    source["api_type"] = "image"
    target["models"].extend(chat)
    return result
