import copy
import logging
import re
import sys

from fastapi import Request

from open_webui.socket.utils import RedisDict
from open_webui.routers import openai

from open_webui.models.models import Models
from open_webui.models.access_grants import AccessGrants
from open_webui.models.groups import Groups

from open_webui.utils.model_cache import invalidate_model_caches, model_connection_cache_key

from open_webui.config import (
    BYPASS_ADMIN_ACCESS_CONTROL,
)

from open_webui.env import BYPASS_MODEL_ACCESS_CONTROL, GLOBAL_LOG_LEVEL
from open_webui.models.users import UserModel
from open_webui.utils.provider_models import build_connection_model_entries
from open_webui.utils.image_generation import image_model_family
from open_webui.utils.model_presentation import with_default_model_group
from open_webui.utils.model_capabilities import (
    is_web_tool_model, model_web_tool_defaults, with_default_web_fetch,
)

logging.basicConfig(stream=sys.stdout, level=GLOBAL_LOG_LEVEL)
log = logging.getLogger(__name__)


async def fetch_openai_models(request: Request, user: UserModel = None):
    openai_response = await openai.get_all_models(request, user=user)
    return openai_response["data"]


async def get_all_base_models(
    request: Request, user: UserModel = None, refresh: bool = False
):
    if refresh:
        await invalidate_model_caches(request)

    if not request.app.state.config.ENABLE_OPENAI_API:
        return []
    models = await fetch_openai_models(request, user)
    groups = getattr(request.app.state.config, "MODEL_GROUPS", ()) or ()
    return [{**model, "meta": with_default_model_group(
        {"tags": model.get("tags") or [], **(model.get("meta") or {})},
        model_id=model.get("catalogModelId") or model["id"],
        provider=model.get("catalogProvider") or model.get("provider_family") or "",
        groups=groups, api_type=model.get("api_type"),
    )} for model in models if not is_web_tool_model(model)]


async def get_all_models(request, refresh: bool = False, user: UserModel = None):
    connection_key = model_connection_cache_key(request)
    refresh = refresh or getattr(request.app.state, "MODEL_CONNECTION_CACHE_KEY", None) != connection_key
    if (
        request.app.state.MODELS
        and request.app.state.BASE_MODELS
        and (request.app.state.config.ENABLE_BASE_MODELS_CACHE and not refresh)
    ):
        base_models = request.app.state.BASE_MODELS
    else:
        base_models = await get_all_base_models(request, user=user, refresh=refresh)
        request.app.state.BASE_MODELS = base_models
        request.app.state.MODEL_CONNECTION_CACHE_KEY = connection_key

    # deep copy the base models to avoid modifying the original list
    models = [model.copy() for model in base_models]

    custom_models = Models.get_all_models()

    base_model_lookup = {model["id"]: model for model in models}

    def model_key(value):
        return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

    # A model managed in OpenWebUI is often a display alias (for example
    # ``ChatGPT 4o``) while the provider advertises an opaque id
    # (``gpt-4o``).  Index both the fetched provider rows and the persisted
    # connection mappings so an alias remains routable without requiring a
    # base_model_id column to be populated.
    provider_aliases = {}
    for base_model in models:
        for value in (
            base_model.get("id"),
            base_model.get("name"),
            (
                (base_model.get("openai") or {}).get("id")
                if isinstance(base_model.get("openai"), dict)
                else None
            ),
        ):
            key = model_key(value)
            if key:
                provider_aliases.setdefault(key, base_model)

    config = getattr(request.app.state, "config", None)
    base_urls = getattr(config, "OPENAI_API_BASE_URLS", ()) or ()
    api_configs = getattr(config, "OPENAI_API_CONFIGS", {}) or {}
    for index, _url in enumerate(base_urls):
        api_config = api_configs.get(str(index), {})
        if not isinstance(api_config, dict) or not api_config.get("enable", True):
            continue
        api_type = api_config.get("api_type", "")
        for entry in build_connection_model_entries(api_config):
            provider_model = {
                "id": entry.get("id"),
                "name": entry.get("name") or entry.get("id"),
                "owned_by": "openai",
                "connection_type": api_config.get("connection_type", "external"),
                "urlIdx": index,
                "api_type": api_type,
                "catalogModelId": entry.get("model"),
                "catalogProvider": entry.get("catalogProvider"),
                "provider_family": entry.get("provider_family"),
                "contextWindow": entry.get("contextWindow"),
                "maxTokens": entry.get("maxTokens"),
                "openai": {"id": entry.get("id")},
            }
            for value in (
                entry.get("id"),
                entry.get("display_name"),
                entry.get("model"),
            ):
                key = model_key(value)
                if key:
                    provider_aliases[key] = provider_model

    def provider_for_custom(custom_model):
        for value in (
            custom_model.base_model_id,
            custom_model.meta.model_dump().get("catalogModelId"),
            custom_model.id,
            custom_model.name,
        ):
            candidate = provider_aliases.get(model_key(value))
            if candidate:
                return candidate
        return None

    existing_ids = {m["id"] for m in models}

    # A managed row without base_model_id replaces the fetched provider row it
    # names, so one native model is listed once.  Rows matched by exact id keep
    # their own provider row; the earliest alias claims any other one.
    def fetched_row_for(provider_model):
        if not provider_model:
            return None
        native_id = provider_model.get("catalogModelId") or provider_model.get("id")
        for row in models:
            if row.get("id") == provider_model.get("id") or (
                native_id and (row.get("catalogModelId") or row.get("id")) == native_id
            ):
                return row
        return None

    exact_ids = {row.id for row in custom_models if row.id in base_model_lookup}
    claimed_rows = {}
    claimed_by = set()
    for custom_model in sorted(
        (row for row in custom_models if row.base_model_id is None and row.id not in exact_ids),
        key=lambda row: (row.created_at or 0, row.id),
    ):
        row = fetched_row_for(provider_for_custom(custom_model))
        if row is not None and row["id"] not in exact_ids and id(row) not in claimed_by:
            claimed_by.add(id(row))
            claimed_rows[custom_model.id] = row

    for custom_model in custom_models:
        if custom_model.base_model_id is None:
            model = base_model_lookup.get(custom_model.id)
            provider_model = provider_for_custom(custom_model)
            claimed = claimed_rows.get(custom_model.id) if model is None else None
            if claimed is not None:
                # Presets based on the native id still resolve through the lookup.
                existing_ids.discard(claimed["id"])
                if not custom_model.is_active:
                    models.remove(claimed)
                    continue
                model = claimed
                base_model_lookup[custom_model.id] = model
                existing_ids.add(custom_model.id)

            if not custom_model.is_active:
                if model is not None:
                    models.remove(model)
                    base_model_lookup.pop(custom_model.id, None)
                    existing_ids.discard(custom_model.id)
                continue

            if model is None:
                # Management rows are authoritative even when the upstream
                # /models response uses a different id or omits the model.
                model = {
                    "id": custom_model.id,
                    "name": custom_model.name,
                    "object": "model",
                    "created": custom_model.created_at,
                    "owned_by": "openai",
                    "connection_type": "external",
                    "preset": True,
                }
                if provider_model:
                    for key in (
                        "owned_by",
                        "connection_type",
                        "urlIdx",
                        "api_type",
                        "provider_family",
                        "catalogModelId",
                        "catalogProvider",
                        "contextWindow",
                        "maxTokens",
                        "openai",
                    ):
                        if provider_model.get(key) is not None:
                            model[key] = copy.deepcopy(provider_model[key])
                models.append(model)
                base_model_lookup[custom_model.id] = model
                existing_ids.add(custom_model.id)

            model["id"] = custom_model.id
            model["name"] = provider_model["name"] if provider_model else custom_model.name
            model["info"] = custom_model.model_dump()

            if "params" in model["info"]:
                del model["info"]["params"]

        elif custom_model.is_active:
            if custom_model.id in existing_ids:
                continue

            owned_by = "openai"
            connection_type = None
            provider_fields = {}

            base_model = base_model_lookup.get(custom_model.base_model_id)
            if base_model:
                owned_by = base_model.get("owned_by", "unknown")
                connection_type = base_model.get("connection_type", None)
                for key in (
                    "api_type",
                    "provider_family",
                    "urlIdx",
                    "catalogModelId",
                    "catalogProvider",
                    "contextWindow",
                    "maxTokens",
                    "cache_retention",
                    "prompt_cache_retention",
                    "openai",
                ):
                    if key in base_model:
                        provider_fields[key] = copy.deepcopy(base_model[key])

            if base_model is None:
                provider_model = provider_for_custom(custom_model)
                if provider_model:
                    owned_by = provider_model.get("owned_by", owned_by)
                    connection_type = provider_model.get(
                        "connection_type", connection_type
                    )
                    for key in (
                        "urlIdx",
                        "api_type",
                        "provider_family",
                        "catalogModelId",
                        "catalogProvider",
                        "contextWindow",
                        "maxTokens",
                        "openai",
                    ):
                        if provider_model.get(key) is not None:
                            provider_fields[key] = copy.deepcopy(provider_model[key])

            model = {
                "id": f"{custom_model.id}",
                "name": custom_model.name,
                "object": "model",
                "created": custom_model.created_at,
                "owned_by": owned_by,
                "connection_type": connection_type,
                "preset": True,
                **provider_fields,
            }

            info = custom_model.model_dump()
            if "params" in info:
                # Remove params to avoid exposing sensitive info
                del info["params"]
            if base_model:
                base_meta = (base_model.get("info") or {}).get("meta") or {}
                if isinstance(base_meta, dict):
                    info_meta = info.get("meta") or {}
                    info["meta"] = {**base_meta, **info_meta}

            model["info"] = info

            models.append(model)

    for model in models:
        if model.get("api_type") == "image" or image_model_family(model.get("catalogModelId") or model.get("id")):
            meta = model.setdefault("info", {}).setdefault("meta", {})
            capabilities = meta.get("capabilities")
            if not isinstance(capabilities, dict):
                capabilities = meta["capabilities"] = {}
            for key, value in {"text": True, "vision": True, "is_image_model": True, "output_text": False}.items():
                capabilities.setdefault(key, value)
            if model.get("api_type") == "image":
                capabilities["is_image_model"] = True
                capabilities["output_text"] = False
        meta = model.setdefault("info", {}).setdefault("meta", {})
        model["info"]["meta"] = with_default_model_group(
            meta, model_id=model.get("catalogModelId") or meta.get("catalogModelId") or model["id"],
            provider=model.get("catalogProvider") or model.get("provider_family") or meta.get("catalogProvider") or "",
            groups=getattr(config, "MODEL_GROUPS", ()) or (),
            api_type=model.get("api_type"),
        )

    # Apply global model defaults to all models
    # Per-model overrides take precedence over global defaults
    default_metadata = (
        getattr(request.app.state.config, "DEFAULT_MODEL_METADATA", None) or {}
    )

    if default_metadata:
        for model in models:
            info = model.get("info")

            if info is None:
                model["info"] = {"meta": copy.deepcopy(default_metadata)}
                continue

            meta = info.setdefault("meta", {})
            for key, value in default_metadata.items():
                if key == "capabilities":
                    # Merge capabilities: defaults as base, per-model overrides win
                    existing = meta.get("capabilities") or {}
                    meta["capabilities"] = {**value, **existing}
                elif meta.get(key) is None:
                    meta[key] = copy.deepcopy(value)

    models = [model for model in models if not is_web_tool_model(model)]
    for model in models:
        info = model.setdefault("info", {})
        info["meta"] = with_default_web_fetch(
            info.get("meta"), enabled=model_web_tool_defaults(model)["fetch"],
        )

    log.debug(f"get_all_models() returned {len(models)} models")

    models_dict = {model["id"]: model for model in models}
    if isinstance(request.app.state.MODELS, RedisDict):
        request.app.state.MODELS.set(models_dict)
    else:
        request.app.state.MODELS = models_dict

    return models


def check_model_access(user, model, model_info=None, db=None):
    model_id = model.get("id")
    if not model_info or model_info.id != model_id:
        model_info = Models.get_model_by_id(model_id, db=db)

    if not model_info:
        raise Exception("Model not found")

    user_group_ids = None
    if user.id != model_info.user_id:
        user_group_ids = {
            group.id for group in Groups.get_groups_by_member_id(user.id, db=db)
        }

    if not (
        user.id == model_info.user_id
        or AccessGrants.has_access(
            user_id=user.id,
            resource_type="model",
            resource_id=model_info.id,
            permission="read",
            user_group_ids=user_group_ids,
            db=db,
        )
    ):
        raise Exception("Model not found")


def get_filtered_models(models, user, db=None):
    # Filter out models that the user does not have access to
    if (
        user.role == "user"
        or (user.role == "admin" and not BYPASS_ADMIN_ACCESS_CONTROL)
    ) and not BYPASS_MODEL_ACCESS_CONTROL:
        model_infos = {}
        for model in models:
            info = model.get("info")
            if info:
                model_infos[model["id"]] = info

        user_group_ids = {
            group.id for group in Groups.get_groups_by_member_id(user.id, db=db)
        }

        accessible_model_ids = AccessGrants.get_accessible_resource_ids(
            user_id=user.id,
            resource_type="model",
            resource_ids=list(model_infos.keys()),
            permission="read",
            user_group_ids=user_group_ids,
            db=db,
        )

        filtered_models = []
        for model in models:
            model_info = model_infos.get(model["id"])
            if model_info:
                if (
                    (user.role == "admin" and BYPASS_ADMIN_ACCESS_CONTROL)
                    or user.id == model_info.get("user_id")
                    or model["id"] in accessible_model_ids
                ):
                    filtered_models.append(model)

        return filtered_models
    else:
        return models
