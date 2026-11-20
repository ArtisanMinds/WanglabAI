import json
import logging
import re
import time
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from aiocache import cached
import requests

from fastapi import Depends, HTTPException, Request, APIRouter
from fastapi.responses import (
    StreamingResponse,
    JSONResponse,
    PlainTextResponse,
)
from pydantic import BaseModel

from open_webui.models.models import Models
from open_webui.models.access_grants import AccessGrants
from open_webui.models.groups import Groups
from open_webui.env import (
    MODELS_CACHE_TTL,
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT,
    AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST,
    ENABLE_FORWARD_USER_INFO_HEADERS,
    FORWARD_SESSION_INFO_HEADER_CHAT_ID,
    BYPASS_MODEL_ACCESS_CONTROL,
    AIOHTTP_CLIENT_READ_BUFFER_SIZE,
)
from open_webui.models.users import UserModel

from open_webui.constants import ERROR_MESSAGES
from open_webui.utils.credit.utils import check_credit_by_user_id

from open_webui.utils.payload import (
    apply_model_params_to_body_openai,
    apply_system_prompt_to_body,
)
from open_webui.utils.misc import (
    cleanup_response,
    convert_logit_bias_input_to_json,
    stream_chunks_handler,
    stream_wrapper,
)
from open_webui.utils.provider_models import (
    connection_api_type,
    build_connection_model_entries,
    connection_model_source,
    resolve_connection_model,
)

from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.credit.usage import CreditDeduct
from open_webui.utils.new_api_billing import (
    extract_new_api_request_id,
    resolve_new_api_usage,
)
from open_webui.utils.headers import include_user_info_headers
from open_webui.utils.anthropic import is_anthropic_url, get_anthropic_models
from open_webui.utils.anthropic_replay import strip_anthropic_private_fields
from open_webui.utils.model_cache import invalidate_model_caches, model_connection_cache_key
from open_webui.utils.model_connection_sync import sync_connection_model_names
from open_webui.utils.context_limits import apply_output_limits
from open_webui.utils.image_generation import (
    decode_image_reference,
    image_api_url,
    image_generation_protocol,
    image_prompt_and_references,
    normalize_image_options,
    openai_image_size,
    resolve_image_aspect_ratio,
)

log = logging.getLogger(__name__)

_OPENAI_REASONING_MODEL_PATTERN = re.compile(
    r"(?<![a-z0-9])gpt-5[.-](?:5|6)(?![a-z0-9])",
    re.IGNORECASE,
)


def _append_api_suffix(url: str, suffix: str) -> str:
    base = (url or "").strip().rstrip("/")
    if not base:
        return base

    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    normalized_path = (
        path if path.endswith(suffix) else (f"{path}{suffix}" if path else suffix)
    )
    return urlunsplit(
        (parts.scheme, parts.netloc, normalized_path, parts.query, parts.fragment)
    ).rstrip("/")


def _normalize_openai_api_base_url(url: str) -> str:
    return _append_api_suffix(url, "/v1")


def _normalize_anthropic_api_base_url(url: str) -> str:
    return _append_api_suffix(url, "/v1")


def _credit_idempotency_key(request: Request, *identities: object) -> str | None:
    prefix = str(
        getattr(request.state, "credit_idempotency_prefix", "") or ""
    ).strip()
    for identity in identities:
        value = str(identity or "").strip()
        if value:
            # Provider/New API request ids are stable across retries.  DSH
            # relay calls retain their run-scoped prefix; ordinary OpenAI
            # calls still need a provider-scoped key so a repeated finalizer
            # cannot deduct the same receipt twice.
            return f"{prefix}:{value}" if prefix else f"provider:{value}"
    return None


async def send_get_request(
    url, key=None, user: UserModel = None, headers: Optional[dict] = None
):
    timeout = aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST)
    try:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            request_headers = {
                **({"Authorization": f"Bearer {key}"} if key else {}),
            }
            if isinstance(headers, dict):
                request_headers.update(headers)

            if ENABLE_FORWARD_USER_INFO_HEADERS and user:
                request_headers = include_user_info_headers(request_headers, user)

            async with session.get(
                url,
                headers=request_headers,
                ssl=AIOHTTP_CLIENT_SESSION_SSL,
            ) as response:
                return await response.json()
    except Exception as e:
        log.error(f"Connection error: {e}")
        return None


async def get_models_request(
    url,
    key=None,
    user: UserModel = None,
    api_type: str = "",
    api_config: Optional[dict] = None,
):
    api_type = connection_api_type(api_type)
    if api_type == "anthropic" or (not api_type and is_anthropic_url(url)):
        return await get_anthropic_models(
            _normalize_anthropic_api_base_url(url), key, user=user
        )

    if api_type == "gemini":
        from open_webui.routers.gemini import (
            _build_gemini_headers,
            _resolve_gemini_bases,
        )

        _, native_base, _ = _resolve_gemini_bases(url)
        headers = _build_gemini_headers(key or "", api_config or {}, user=user)
        return await send_get_request(
            f"{native_base}/models",
            None,
            user=None,
            headers=headers,
        )

    if api_type == "responses":
        from open_webui.routers.response import _normalize_responses_base_url

        return await send_get_request(
            f"{_normalize_responses_base_url(url)}/models", key, user=user
        )

    if api_type == "mix_think":
        return await send_get_request(
            f"{_normalize_openai_api_base_url(url)}/models", key, user=user
        )

    return await send_get_request(
        f"{_normalize_openai_api_base_url(url)}/models", key, user=user
    )


def openai_reasoning_model_handler(payload):
    """
    Handle reasoning model specific parameters
    """
    if "max_tokens" in payload:
        payload["max_completion_tokens"] = payload["max_tokens"]
        del payload["max_tokens"]

    if payload["messages"][0]["role"] == "system":
        payload["messages"][0]["role"] = "developer"

    return payload


async def get_headers_and_cookies(
    request: Request,
    url,
    key=None,
    config=None,
    metadata: Optional[dict] = None,
    user: UserModel = None,
):
    cookies = {}
    headers = {
        "Content-Type": "application/json",
        **(
            {
                "HTTP-Referer": "https://openwebui.com/",
                "X-Title": "Open WebUI",
            }
            if "openrouter.ai" in url
            else {}
        ),
    }

    if ENABLE_FORWARD_USER_INFO_HEADERS and user:
        headers = include_user_info_headers(headers, user)
        if metadata and metadata.get("chat_id"):
            headers[FORWARD_SESSION_INFO_HEADER_CHAT_ID] = metadata.get("chat_id")

    token = None
    auth_type = config.get("auth_type")

    if auth_type == "bearer" or auth_type is None:
        # Default to bearer if not specified
        token = f"{key}"
    elif auth_type == "none":
        token = None
    elif auth_type == "session":
        cookies = request.cookies
        token = request.state.token.credentials
    elif auth_type == "system_oauth":
        cookies = request.cookies

        oauth_token = None
        try:
            if request.cookies.get("oauth_session_id", None):
                oauth_token = await request.app.state.oauth_manager.get_oauth_token(
                    user.id,
                    request.cookies.get("oauth_session_id", None),
                )
        except Exception as e:
            log.error(f"Error getting OAuth token: {e}")

        if oauth_token:
            token = f"{oauth_token.get('access_token', '')}"

    if token:
        headers["Authorization"] = f"Bearer {token}"

    if config.get("headers") and isinstance(config.get("headers"), dict):
        headers = {**headers, **config.get("headers")}

    return headers, cookies


router = APIRouter()


@router.get("/config")
async def get_config(request: Request, user=Depends(get_admin_user)):
    return {
        "ENABLE_OPENAI_API": request.app.state.config.ENABLE_OPENAI_API,
        "OPENAI_API_BASE_URLS": request.app.state.config.OPENAI_API_BASE_URLS,
        "OPENAI_API_KEYS": request.app.state.config.OPENAI_API_KEYS,
        "OPENAI_API_CONFIGS": request.app.state.config.OPENAI_API_CONFIGS,
    }


class OpenAIConfigForm(BaseModel):
    ENABLE_OPENAI_API: Optional[bool] = None
    OPENAI_API_BASE_URLS: list[str]
    OPENAI_API_KEYS: list[str]
    OPENAI_API_CONFIGS: dict


@router.post("/config/update")
async def update_config(
    request: Request, form_data: OpenAIConfigForm, user=Depends(get_admin_user)
):
    previous_configs = request.app.state.config.OPENAI_API_CONFIGS
    previous_urls = request.app.state.config.OPENAI_API_BASE_URLS
    request.app.state.config.ENABLE_OPENAI_API = form_data.ENABLE_OPENAI_API
    request.app.state.config.OPENAI_API_BASE_URLS = form_data.OPENAI_API_BASE_URLS
    request.app.state.config.OPENAI_API_KEYS = form_data.OPENAI_API_KEYS

    if len(request.app.state.config.OPENAI_API_KEYS) != len(
        request.app.state.config.OPENAI_API_BASE_URLS
    ):
        if len(request.app.state.config.OPENAI_API_KEYS) > len(
            request.app.state.config.OPENAI_API_BASE_URLS
        ):
            request.app.state.config.OPENAI_API_KEYS = (
                request.app.state.config.OPENAI_API_KEYS[
                    : len(request.app.state.config.OPENAI_API_BASE_URLS)
                ]
            )
        else:
            request.app.state.config.OPENAI_API_KEYS += [""] * (
                len(request.app.state.config.OPENAI_API_BASE_URLS)
                - len(request.app.state.config.OPENAI_API_KEYS)
            )

    request.app.state.config.OPENAI_API_CONFIGS = form_data.OPENAI_API_CONFIGS

    keys = list(map(str, range(len(request.app.state.config.OPENAI_API_BASE_URLS))))
    request.app.state.config.OPENAI_API_CONFIGS = {
        key: value
        for key, value in request.app.state.config.OPENAI_API_CONFIGS.items()
        if key in keys
    }

    sync_connection_model_names(
        previous_configs, request.app.state.config.OPENAI_API_CONFIGS,
        previous_urls=previous_urls, urls=request.app.state.config.OPENAI_API_BASE_URLS,
        groups=getattr(request.app.state.config, "MODEL_GROUPS", ()) or (),
    )
    await invalidate_model_caches(request)

    return {
        "ENABLE_OPENAI_API": request.app.state.config.ENABLE_OPENAI_API,
        "OPENAI_API_BASE_URLS": request.app.state.config.OPENAI_API_BASE_URLS,
        "OPENAI_API_KEYS": request.app.state.config.OPENAI_API_KEYS,
        "OPENAI_API_CONFIGS": request.app.state.config.OPENAI_API_CONFIGS,
    }


async def get_all_models_responses(request: Request, user: UserModel) -> list:
    if not request.app.state.config.ENABLE_OPENAI_API:
        return []

    api_base_urls = request.app.state.config.OPENAI_API_BASE_URLS
    api_keys = list(request.app.state.config.OPENAI_API_KEYS)
    api_configs = request.app.state.config.OPENAI_API_CONFIGS

    num_urls = len(api_base_urls)
    num_keys = len(api_keys)

    if num_keys != num_urls:
        if num_keys > num_urls:
            api_keys = api_keys[:num_urls]
            request.app.state.config.OPENAI_API_KEYS = api_keys
        else:
            api_keys += [""] * (num_urls - num_keys)
            request.app.state.config.OPENAI_API_KEYS = api_keys

    responses = []
    for idx, url in enumerate(api_base_urls):
        api_config = api_configs.get(
            str(idx),
            api_configs.get(url, {}),
        )

        if not api_config.get("enable", True):
            responses.append(None)
            continue

        api_type = connection_api_type(api_config.get("api_type"))
        configured_cache_key, configured_cache_retention = next(
            (
                (key, api_config.get(key))
                for key in (
                    "cache_retention",
                    "cacheRetention",
                    "prompt_cache_retention",
                )
                if isinstance(api_config.get(key), str)
                and api_config.get(key).strip()
            ),
            (None, None),
        )
        configured_models = build_connection_model_entries(api_config)
        model_list = {
            "object": "list",
            "data": [
                {
                    "id": model_info["id"],
                    "name": model_info["name"],
                    "owned_by": "openai",
                    "openai": {"id": model_info["id"]},
                    "urlIdx": idx,
                    "api_type": api_type,
                    # Keep the provider's exact model id beside the user-facing
                    # alias. DSH uses this opaque id when resolving its native
                    # catalog; no reasoning vocabulary is copied here.
                    **(
                        {"catalogModelId": model_info["model"]}
                        if model_info.get("model")
                        else {}
                    ),
                    **(
                        {"provider_family": model_info["provider_family"]}
                        if model_info.get("provider_family")
                        else {}
                    ),
                    **(
                        {"catalogProvider": model_info["catalogProvider"]}
                        if model_info.get("catalogProvider")
                        else {}
                    ),
                    **(
                        {"contextWindow": model_info["contextWindow"]}
                        if model_info.get("contextWindow")
                        else {}
                    ),
                    **(
                        {"maxTokens": model_info["maxTokens"]}
                        if model_info.get("maxTokens")
                        else {}
                    ),
                    **(
                        {
                            (
                                "prompt_cache_retention"
                                if configured_cache_key == "prompt_cache_retention"
                                else "cache_retention"
                            ): configured_cache_retention
                        }
                        if configured_cache_retention is not None
                        else {}
                    ),
                }
                for model_info in configured_models
            ],
        }

        connection_type = api_config.get("connection_type", "external")
        tags = api_config.get("tags", [])
        for model in model_list["data"]:
            if api_type:
                model["api_type"] = api_type
            if tags:
                model["tags"] = tags
            if connection_type:
                model["connection_type"] = connection_type

        responses.append(model_list)

    log.debug(f"get_all_models:responses() {responses}")
    return responses


async def get_filtered_models(models, user, db=None):
    # Filter models based on user access control
    model_ids = [model["id"] for model in models.get("data", [])]
    model_infos = {
        model_info.id: model_info
        for model_info in Models.get_models_by_ids(model_ids, db=db)
    }
    user_group_ids = {
        group.id for group in Groups.get_groups_by_member_id(user.id, db=db)
    }

    # Batch-fetch accessible resource IDs in a single query instead of N has_access calls
    accessible_model_ids = AccessGrants.get_accessible_resource_ids(
        user_id=user.id,
        resource_type="model",
        resource_ids=list(model_infos.keys()),
        permission="read",
        user_group_ids=user_group_ids,
        db=db,
    )

    filtered_models = []
    for model in models.get("data", []):
        model_info = model_infos.get(model["id"])
        if model_info:
            if user.id == model_info.user_id or model_info.id in accessible_model_ids:
                filtered_models.append(model)
    return filtered_models


@cached(
    ttl=MODELS_CACHE_TTL,
    key_builder=lambda _func, request, user=None: (
        f"openai_all_models_{user.id if user else ''}_{model_connection_cache_key(request)}"
    ),
)
async def get_all_models(request: Request, user: UserModel) -> dict[str, list]:
    log.info("get_all_models()")

    if not request.app.state.config.ENABLE_OPENAI_API:
        return {"data": []}

    responses = await get_all_models_responses(request, user=user)

    def extract_data(response):
        if isinstance(response, dict):
            return response.get("data")
        if isinstance(response, list):
            return response
        return None

    def get_merged_models(model_lists):
        log.debug(f"merge_models_lists {model_lists}")
        models = {}

        for idx, model_list in enumerate(model_lists):
            if model_list is None or "error" in model_list:
                continue

            for model in model_list:
                model_id = model.get("id") or model.get("name")
                if not model_id or model_id in models:
                    continue

                model_entry = {
                    **model,
                    "name": model.get("name", model_id),
                    "owned_by": "openai",
                    "openai": model,
                    "connection_type": model.get("connection_type", "external"),
                    "urlIdx": idx,
                }

                models[model_id] = model_entry

        return models

    models = get_merged_models(map(extract_data, responses))
    log.debug(f"models: {models}")

    request.app.state.OPENAI_MODELS = models
    return {"data": list(models.values())}


@router.get("/models")
@router.get("/models/{url_idx}")
async def get_models(
    request: Request, url_idx: Optional[int] = None, user=Depends(get_verified_user)
):
    if not request.app.state.config.ENABLE_OPENAI_API:
        raise HTTPException(status_code=503, detail="OpenAI API is disabled")

    models = {
        "data": [],
    }

    if url_idx is None:
        models = await get_all_models(request, user=user)
    else:
        url = request.app.state.config.OPENAI_API_BASE_URLS[url_idx]
        api_config = request.app.state.config.OPENAI_API_CONFIGS.get(
            str(url_idx),
            request.app.state.config.OPENAI_API_CONFIGS.get(url, {}),
        )
        api_type = connection_api_type(api_config.get("api_type"))
        configured_models = build_connection_model_entries(api_config)
        models = {
            "object": "list",
            "data": [
                {
                    "id": model_info["id"],
                    "name": model_info["name"],
                    "owned_by": "openai",
                    "openai": {"id": model_info["id"]},
                    "urlIdx": url_idx,
                    "api_type": api_type,
                    **(
                        {"catalogModelId": model_info["model"]}
                        if model_info.get("model")
                        else {}
                    ),
                    **(
                        {"provider_family": model_info["provider_family"]}
                        if model_info.get("provider_family")
                        else {}
                    ),
                    **(
                        {"catalogProvider": model_info["catalogProvider"]}
                        if model_info.get("catalogProvider")
                        else {}
                    ),
                    **(
                        {"contextWindow": model_info["contextWindow"]}
                        if model_info.get("contextWindow")
                        else {}
                    ),
                    **(
                        {"maxTokens": model_info["maxTokens"]}
                        if model_info.get("maxTokens")
                        else {}
                    ),
                }
                for model_info in configured_models
            ],
        }

    if user.role == "user" and not BYPASS_MODEL_ACCESS_CONTROL:
        models["data"] = await get_filtered_models(models, user)

    return models


class ConnectionVerificationForm(BaseModel):
    url: str
    key: str

    config: Optional[dict] = None


@router.post("/verify")
async def verify_connection(
    request: Request,
    form_data: ConnectionVerificationForm,
    user=Depends(get_admin_user),
):
    url = form_data.url
    key = form_data.key

    api_config = form_data.config or {}

    async with aiohttp.ClientSession(
        trust_env=True,
        timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST),
    ) as session:
        try:
            headers, cookies = await get_headers_and_cookies(
                request, url, key, api_config, user=user
            )
            api_type = connection_api_type(api_config.get("api_type"))

            if api_type == "anthropic" or (not api_type and is_anthropic_url(url)):
                result = await get_anthropic_models(
                    _normalize_anthropic_api_base_url(url), key
                )
                if result is None:
                    raise HTTPException(
                        status_code=500, detail="Failed to connect to Anthropic API"
                    )
                if "error" in result:
                    raise HTTPException(status_code=500, detail=result["error"])
                return result
            else:
                models_url = f"{_normalize_openai_api_base_url(url)}/models"
                if api_type == "gemini":
                    from open_webui.routers.gemini import _resolve_gemini_bases

                    _, native_base, _ = _resolve_gemini_bases(url)
                    models_url = f"{native_base}/models"
                elif api_type == "responses":
                    from open_webui.routers.response import (
                        _normalize_responses_base_url,
                    )

                    models_url = f"{_normalize_responses_base_url(url)}/models"

                async with session.get(
                    models_url,
                    headers=headers,
                    cookies=cookies,
                    ssl=AIOHTTP_CLIENT_SESSION_SSL,
                ) as r:
                    try:
                        response_data = await r.json()
                    except Exception:
                        response_data = await r.text()

                    if r.status != 200:
                        if isinstance(response_data, (dict, list)):
                            return JSONResponse(
                                status_code=r.status, content=response_data
                            )
                        else:
                            return PlainTextResponse(
                                status_code=r.status, content=response_data
                            )

                    return response_data

        except aiohttp.ClientError as e:
            log.exception(f"Client error: {str(e)}")
            raise HTTPException(
                status_code=500, detail="Open WebUI: Server Connection Error"
            )
        except Exception as e:
            log.exception(f"Unexpected error: {e}")
            raise HTTPException(
                status_code=500, detail="Open WebUI: Server Connection Error"
            )


def is_openai_reasoning_model(model: str) -> bool:
    return bool(_OPENAI_REASONING_MODEL_PATTERN.search(str(model or "")))


async def _generate_native_image(
    request: Request,
    form_data: dict,
    user: UserModel,
    *,
    url: str,
    key: str,
    api_config: dict,
    model_id: str,
    upstream_model: str,
    image_api: str,
    metadata: Optional[dict] = None,
):
    from open_webui.utils.image_generation import IMAGE_GENERATION_TIMEOUT_SECONDS
    from open_webui.utils.middleware import trim_image_model_messages

    try:
        prompt, references = image_prompt_and_references(
            trim_image_model_messages(form_data.get("messages") or [])
        )
        options = normalize_image_options(form_data.get("image_generation"))
        ratio = options["aspectRatio"] if image_api == "xai" else resolve_image_aspect_ratio(options, references)
        image_payload = {"model": upstream_model, "prompt": prompt, "n": 1}
        seedream = upstream_model.rsplit("/", 1)[-1].lower().startswith(("seedream-", "doubao-seedream-"))
        if image_api == "xai":
            if len(references) > 5:
                raise ValueError("Grok accepts at most five reference images")
            image_payload.update({"response_format": "b64_json", "resolution": options["resolution"].lower(), "aspect_ratio": ratio})
            if api_config.get("image_options_transport") == "new_api":
                # New API's channel override restores these fields after its
                # ImageRequest serializer has removed unknown top-level keys.
                image_payload["extra_fields"] = {
                    "resolution": image_payload["resolution"],
                    "aspect_ratio": ratio,
                }
            if len(references) == 1:
                image_payload["image"] = {"type": "image_url", "url": references[0]}
            elif references:
                image_payload["images"] = [{"type": "image_url", "url": url} for url in references]
        else:
            if len(references) > 16:
                raise ValueError("GPT Image accepts at most sixteen reference images")
            if seedream and options["resolution"] == "1K":
                options = {**options, "resolution": "2K"}
            image_payload["size"] = openai_image_size(options, ratio)
            if seedream and references:
                image_payload["image"] = references
            if upstream_model.rsplit("/", 1)[-1].lower().startswith("gpt-image-"):
                # Receive generated bytes with the response instead of depending
                # on a second download from the provider's temporary image host.
                image_payload["response_format"] = "b64_json"
        if references and image_api == "openai" and not seedream:
            body = aiohttp.FormData()
            for name, value in image_payload.items():
                body.add_field(name, str(value))
            for index, reference in enumerate(references):
                mime, data = decode_image_reference(reference)
                body.add_field("image[]", data, filename=f"reference-{index}.{mime.split('/')[-1]}", content_type=mime)
        else:
            body = json.dumps(image_payload, ensure_ascii=False)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config, metadata, user=user
    )
    if references and image_api == "openai" and not seedream:
        headers = {name: value for name, value in headers.items() if name.lower() != "content-type"}
    request_url = image_api_url(url, "images/edits" if references and not seedream else "images/generations")
    session = None
    response = None
    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=IMAGE_GENERATION_TIMEOUT_SECONDS, connect=15),
            read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        )
        response = await session.post(
            request_url,
            data=body,
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )
        provider_request_id = extract_new_api_request_id(response.headers)
        if provider_request_id:
            request.state.new_api_request_id = provider_request_id
        try:
            response_data = await response.json()
        except Exception:
            response_data = await response.text()

        if response.status >= 400:
            if isinstance(response_data, (dict, list)):
                return JSONResponse(status_code=response.status, content=response_data)
            return PlainTextResponse(
                status_code=response.status, content=str(response_data)
            )
        if not isinstance(response_data, dict):
            return PlainTextResponse(status_code=502, content=str(response_data))

        markdown_images: list[str] = []
        for image in response_data.get("data", []) or []:
            if not isinstance(image, dict):
                continue
            image_url = image.get("url")
            encoded = image.get("b64_json")
            if isinstance(encoded, str) and encoded:
                mime_type = str(image.get("mime_type") or ("image/png" if image_api == "openai" else "image/jpeg"))
                image_url = f"data:{mime_type};base64,{encoded}"
            if isinstance(image_url, str) and image_url:
                markdown_images.append(f"![Generated Image]({image_url})")

        if not markdown_images:
            return JSONResponse(
                status_code=502,
                content={"error": {"message": "Image provider returned no images"}},
            )

        usage = response_data.get("usage")
        usage = dict(usage) if isinstance(usage, dict) else {}
        usage["image_count"] = len(markdown_images)
        chat_response = {
            "id": response_data.get("id") or provider_request_id or f"image-{int(time.time())}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": response_data.get("model") or upstream_model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "\n\n".join(markdown_images),
                    },
                    "finish_reason": "stop",
                }
            ],
            # Image accounting is a provider fact.  Do not manufacture a
            # one-token completion to force the text-model price path.
            "usage": usage,
        }

        provider_request_id = extract_new_api_request_id(response.headers)
        if provider_request_id:
            enriched, _record = await resolve_new_api_usage(
                chat_response.get("usage"),
                base_url=url,
                api_key=key,
                headers=response.headers,
                request_id=provider_request_id,
                session=session,
            )
            chat_response["usage"] = enriched

        with CreditDeduct(
            user=user,
            model_id=model_id,
            body=form_data,
            is_stream=False,
            idempotency_key=_credit_idempotency_key(request, provider_request_id, response_data.get("id")),
        ) as credit_deduct:
            credit_deduct.run(response=chat_response)
            return credit_deduct.add_usage_to_resp(chat_response)
    finally:
        await cleanup_response(response, session)


async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
    bypass_filter: Optional[bool] = False,
    bypass_system_prompt: bool = False,
    bypass_model_params: bool = False,
):
    check_credit_by_user_id(user_id=user.id, form_data=form_data, request=request)

    if BYPASS_MODEL_ACCESS_CONTROL:
        bypass_filter = True

    idx = 0

    payload = {**form_data}
    metadata = payload.pop("metadata", None)

    model_id = form_data.get("model")
    model_info = Models.get_model_by_id(model_id)

    if model_info:
        if not model_info.is_active:
            raise HTTPException(status_code=404, detail="Model not found")
        if model_info.base_model_id:
            base_model_id = (
                request.base_model_id
                if hasattr(request, "base_model_id")
                else model_info.base_model_id
            )  # Use request's base_model_id if available
            payload["model"] = base_model_id
            model_id = base_model_id

        if not bypass_model_params:
            params = model_info.params.model_dump()

            if params:
                system = params.pop("system", None)

                payload = apply_model_params_to_body_openai(params, payload)
                if not bypass_system_prompt:
                    payload = apply_system_prompt_to_body(system, payload, metadata, user)

        apply_output_limits(payload, model_info.meta.model_dump())

        if not bypass_filter and user.role == "user":
            user_group_ids = {
                group.id for group in Groups.get_groups_by_member_id(user.id)
            }
            if not (
                user.id == model_info.user_id
                or AccessGrants.has_access(
                    user_id=user.id,
                    resource_type="model",
                    resource_id=model_info.id,
                    permission="read",
                    user_group_ids=user_group_ids,
                )
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Model not found",
                )
    elif not bypass_filter:
        if user.role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Model not found",
            )

    models = request.app.state.OPENAI_MODELS
    model = models.get(model_id) if models else None
    if model is None and model_info:
        # The managed directory resolves display aliases to their configured
        # connection even when the provider directory contains only native IDs.
        managed_models = getattr(request.app.state, "MODELS", {}) or {}
        model = managed_models.get(model_id)
    if model is None:
        await get_all_models(request, user=user)
        model = request.app.state.OPENAI_MODELS.get(model_id)

    if model and "urlIdx" in model:
        idx = model["urlIdx"]
    else:
        raise HTTPException(
            status_code=404,
            detail="Model not found",
        )

    api_config = request.app.state.config.OPENAI_API_CONFIGS.get(
        str(idx),
        request.app.state.config.OPENAI_API_CONFIGS.get(
            request.app.state.config.OPENAI_API_BASE_URLS[idx], {}
        ),  # Legacy support
    )
    if not api_config.get("enable", True):
        raise HTTPException(status_code=404, detail="Model not found")

    url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
    key = request.app.state.config.OPENAI_API_KEYS[idx]
    request.state.provider_base_url = url

    connection_model_id = str(
        model.get("catalogModelId") or payload.get("model") or ""
    )
    configured_mapping = resolve_connection_model(
        api_config.get("api_type", ""),
        connection_model_source(api_config),
        connection_model_id,
    )
    upstream_model = str(
        (configured_mapping or {}).get("model") or connection_model_id
    )
    payload["model"] = upstream_model
    from open_webui.utils.agent_runtime import is_image_model

    image_model = {**(model or {}), **({"info": model_info.model_dump()} if model_info else {})}
    image_api = image_generation_protocol(image_model, upstream_model) if is_image_model(image_model) else None
    if is_image_model(image_model) and connection_api_type(api_config.get("api_type")) == "image" and image_api is None:
        image_api = "openai"
    if image_api is not None:
        try:
            payload["image_generation"] = normalize_image_options(payload.get("image_generation"), model=image_model)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    if image_api in {"openai", "xai"}:
        return await _generate_native_image(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
            upstream_model=upstream_model,
            image_api=image_api,
            metadata=metadata,
        )

    api_type = "gemini" if image_api == "gemini" else connection_api_type(api_config.get("api_type"))
    if api_type == "anthropic" or (not api_type and is_anthropic_url(url)):
        from open_webui.routers.anthropic import (
            generate_chat_completion as anthropic_chat_completion,
        )

        return await anthropic_chat_completion(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
        )

    if api_type == "gemini":
        from open_webui.utils.agent_runtime import is_image_model
        from open_webui.routers.gemini import (
            generate_chat_completion as gemini_chat_completion,
        )

        if is_image_model(model) or (model_info and is_image_model({"info": model_info.model_dump()})):
            capabilities = (image_model.get("info") or {}).get("meta", {}).get("capabilities") or {}
            payload = {
                "model": upstream_model,
                "messages": payload.get("messages", []),
                "stream": False,
                "image_generation": payload.get("image_generation"),
                "modalities": ["text", "image"] if capabilities.get("output_text") is True else ["image"],
            }
        return await gemini_chat_completion(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
        )

    if api_type == "responses":
        from open_webui.routers.response import (
            generate_chat_completion as responses_chat_completion,
        )

        return await responses_chat_completion(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
        )

    if api_type == "mix_think":
        from open_webui.routers.mix_think import (
            generate_chat_completion as mix_think_chat_completion,
        )

        return await mix_think_chat_completion(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
        )

    strip_anthropic_private_fields(payload.get("messages"))

    if is_openai_reasoning_model(payload["model"]):
        payload = openai_reasoning_model_handler(payload)
    elif "api.openai.com" not in url:
        if "max_completion_tokens" in payload:
            payload["max_tokens"] = payload["max_completion_tokens"]
            del payload["max_completion_tokens"]

    if "max_tokens" in payload and "max_completion_tokens" in payload:
        del payload["max_tokens"]

    if "logit_bias" in payload and payload["logit_bias"]:
        logit_bias = convert_logit_bias_input_to_json(payload["logit_bias"])

        if logit_bias:
            payload["logit_bias"] = json.loads(logit_bias)

    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config, metadata, user=user
    )

    request_url = f"{_normalize_openai_api_base_url(url)}/chat/completions"

    payload = json.dumps(payload)

    r = None
    session = None
    streaming = False
    response = None

    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        )

        r = await session.request(
            method="POST",
            url=request_url,
            data=payload,
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )
        # Harness relay consumes the New API billing join key after the
        # provider stream closes.  Keep it on request state because the
        # historical non-stream path returns a plain dict and therefore
        # cannot carry upstream response headers without changing the public
        # OpenAI response shape.
        upstream_request_id = r.headers.get("X-Oneapi-Request-Id")
        if upstream_request_id:
            request.state.new_api_request_id = upstream_request_id

        if r.status >= 400:
            try:
                response = await r.json()
            except Exception:
                response = await r.text()
            if isinstance(response, (dict, list)):
                return JSONResponse(status_code=r.status, content=response)
            return PlainTextResponse(status_code=r.status, content=response)

        if "text/event-stream" in r.headers.get("Content-Type", ""):
            streaming = True

            provider_request_id = extract_new_api_request_id(r.headers)
            if provider_request_id:
                request.state.new_api_request_id = provider_request_id

            return StreamingResponse(
                stream_wrapper(
                    user,
                    model_id,
                    form_data,
                    r,
                    session,
                    stream_chunks_handler,
                    billing_base_url=url,
                    billing_api_key=key,
                    provider_request_id=provider_request_id,
                    credit_idempotency_key=_credit_idempotency_key(
                        request, provider_request_id
                    ),
                ),
                status_code=r.status,
                headers=dict(r.headers),
            )
        else:
            try:
                response = await r.json()
            except Exception as e:
                log.error(e)
                response = await r.text()

            provider_request_id = extract_new_api_request_id(r.headers)
            if provider_request_id:
                request.state.new_api_request_id = provider_request_id
                usage = response.get("usage") if isinstance(response, dict) else None
                billing_key = _credit_idempotency_key(request, provider_request_id)
                enriched, _record = await resolve_new_api_usage(
                    usage if isinstance(usage, dict) else {},
                    base_url=url,
                    api_key=key,
                    request_id=provider_request_id,
                    **({"wait_for_receipt": True} if billing_key.startswith(f"library:{user.id}:") else {}),
                )
                if isinstance(response, dict):
                    response["usage"] = enriched

            with CreditDeduct(
                user=user,
                model_id=model_id,
                body=form_data,
                is_stream=False,
                idempotency_key=_credit_idempotency_key(
                    request,
                    provider_request_id,
                    response.get("id") if isinstance(response, dict) else None,
                ),
            ) as credit_deduct:
                credit_deduct.run(response=response)
                return credit_deduct.add_usage_to_resp(response)
    except Exception as e:
        log.exception(e)

        raise HTTPException(
            status_code=r.status if r else 500,
            detail="Open WebUI: Server Connection Error",
        )
    finally:
        if not streaming:
            await cleanup_response(r, session)
