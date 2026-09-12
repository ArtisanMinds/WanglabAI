"""Administrator-owned model grouping, independent from provider routing."""

import unicodedata
from urllib.parse import quote


DEFAULT_MODEL_GROUP_ICON = "/static/favicon.png"


def normalize_model_group(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()) or "Default"


def model_display_tags(model: dict) -> list[str]:
    info = model.get("info") or {}
    meta = info.get("meta") or model.get("meta") or {}
    raw = meta.get("tags", model.get("tags", []))
    tags = []
    for value in raw if isinstance(raw, list) else []:
        value = value.get("name") if isinstance(value, dict) else value
        if isinstance(value, str) and value.strip():
            label = normalize_model_group(value)
            if label not in tags:
                tags.append(label)
    return tags


def model_group_name(model: dict) -> str:
    tags = model_display_tags(model)
    if tags:
        return tags[0]
    meta = (model.get("info") or {}).get("meta") or model.get("meta") or {}
    if (meta.get("capabilities") or {}).get("is_image_model") is True:
        return "Image"
    return "Default"


def model_is_hidden(model: dict) -> bool:
    meta = (model.get("info") or {}).get("meta") or model.get("meta") or {}
    return meta.get("hidden") is True


def model_group_icon_url(name: str) -> str:
    return f"/api/v1/models/group/profile/image?name={quote(name, safe='')}"


def sort_model_directory(
    models: list[dict], groups: list[dict], model_order: list[str]
) -> list[dict]:
    group_order = {
        normalize_model_group(group["name"]).casefold(): index
        for index, group in enumerate(groups)
    }
    order = {model_id: index for index, model_id in enumerate(model_order)}

    def key(model):
        name = model_group_name(model)
        return (
            group_order.get(name.casefold(), len(group_order)),
            name.casefold(),
            order.get(model.get("id"), len(order)),
            str(model.get("name") or model.get("id") or "").casefold(),
        )

    return sorted(models, key=key)
