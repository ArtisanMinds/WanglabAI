"""Administrator-owned groups with provider defaults for ungrouped models."""

import unicodedata
from urllib.parse import quote

from open_webui.utils.image_generation import image_model_family
from open_webui.utils.provider_models import connection_api_type


DEFAULT_MODEL_GROUP_ICON = "/static/favicon.png"

_PROVIDER_GROUP_NAMES = {
    "openai": ("OpenAI",),
    "anthropic": ("Anthropic", "Claude"),
    "deepseek": ("DeepSeek",),
    "google": ("Google", "Gemini"),
    "xai": ("xAI", "Grok"),
    "moonshotai": ("Moonshot AI", "Kimi"),
    "zai": ("Zhipu", "Z.AI", "GLM"),
    "mistral": ("Mistral",),
    "minimax": ("MiniMax",),
}


def provider_group_name(provider: str, groups=()) -> str | None:
    """Reuse a configured provider group's name, preserving its icon and order."""
    names = _PROVIDER_GROUP_NAMES.get(provider)
    if not names:
        return None
    aliases = {name.casefold() for name in names}
    return next((group["name"] for group in groups
                 if str(group.get("name", "")).casefold() in aliases), names[0])


def with_default_model_group(metadata: dict, *, model_id: str, provider: str, groups=(), reset=False, api_type=None) -> dict:
    """Use the selected provider's default group; image connections always use Image."""
    metadata = dict(metadata)
    api = connection_api_type(api_type)
    tags = list(metadata.get("tags") or [])
    first = tags[0] if tags else None
    current = first.get("name") if isinstance(first, dict) else first
    if api != "image" and not reset and str(current or "").strip().casefold() not in {"", "default"}:
        return metadata
    group = (
        "Image" if api == "image" or (not api and (
            image_model_family(model_id)
            or (metadata.get("capabilities") or {}).get("is_image_model") is True
        ))
        else provider_group_name(provider, groups)
    )
    if group is None and reset:
        group = "Default"
    if group:
        metadata["tags"] = [{"name": group}, *[
            tag for tag in tags[1:]
            if (tag.get("name") if isinstance(tag, dict) else tag) != group
        ]]
    return metadata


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
