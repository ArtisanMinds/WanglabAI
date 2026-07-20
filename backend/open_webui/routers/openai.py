import hashlib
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
    FileResponse,
    StreamingResponse,
    JSONResponse,
    PlainTextResponse,
)
from pydantic import BaseModel

from open_webui.models.models import Models
from open_webui.models.access_grants import AccessGrants
from open_webui.models.groups import Groups
from open_webui.config import (
    CACHE_DIR,
)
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
    build_configured_model_entries,
    resolve_connection_model,
)

from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.credit.usage import CreditDeduct
from open_webui.utils.headers import include_user_info_headers
from open_webui.utils.anthropic import is_anthropic_url, get_anthropic_models
from open_webui.utils.model_cache import invalidate_model_caches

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
    normalized_path = f"{path}{suffix}" if path else suffix
    return urlunsplit(
        (parts.scheme, parts.netloc, normalized_path, parts.query, parts.fragment)
    ).rstrip("/")


def _normalize_openai_api_base_url(url: str) -> str:
    return _append_api_suffix(url, "/v1")


def _normalize_anthropic_api_base_url(url: str) -> str:
    return _append_api_suffix(url, "/v1")


async def send_get_request(url, key=None, user: UserModel = None, headers: Optional[dict] = None):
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
    if is_anthropic_url(url) or api_type == "anthropic":
        return await get_anthropic_models(
            _normalize_anthropic_api_base_url(url), key, user=user
        )

    if api_type == "gemini":
        from open_webui.routers.gemini import _build_gemini_headers, _resolve_gemini_bases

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

    await invalidate_model_caches(request)

    return {
        "ENABLE_OPENAI_API": request.app.state.config.ENABLE_OPENAI_API,
        "OPENAI_API_BASE_URLS": request.app.state.config.OPENAI_API_BASE_URLS,
        "OPENAI_API_KEYS": request.app.state.config.OPENAI_API_KEYS,
        "OPENAI_API_CONFIGS": request.app.state.config.OPENAI_API_CONFIGS,
    }


@router.post("/audio/speech")
async def speech(request: Request, user=Depends(get_verified_user)):
    idx = None
    try:
        for current_idx, configured_url in enumerate(
            request.app.state.config.OPENAI_API_BASE_URLS
        ):
            if _normalize_openai_api_base_url(configured_url) == "https://api.openai.com/v1":
                idx = current_idx
                break
        if idx is None:
            raise ValueError()

        body = await request.body()
        name = hashlib.sha256(body).hexdigest()

        SPEECH_CACHE_DIR = CACHE_DIR / "audio" / "speech"
        SPEECH_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        file_path = SPEECH_CACHE_DIR.joinpath(f"{name}.mp3")
        file_body_path = SPEECH_CACHE_DIR.joinpath(f"{name}.json")

        if file_path.is_file():
            return FileResponse(file_path)

        url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
        key = request.app.state.config.OPENAI_API_KEYS[idx]
        api_config = request.app.state.config.OPENAI_API_CONFIGS.get(
            str(idx),
            request.app.state.config.OPENAI_API_CONFIGS.get(url, {}),  # Legacy support
        )

        headers, cookies = await get_headers_and_cookies(
            request, url, key, api_config, user=user
        )

        r = None
        try:
            r = requests.post(
                url=f"{_normalize_openai_api_base_url(url)}/audio/speech",
                data=body,
                headers=headers,
                cookies=cookies,
                stream=True,
            )

            r.raise_for_status()

            with open(file_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)

            with open(file_body_path, "w") as f:
                json.dump(json.loads(body.decode("utf-8")), f)

            return FileResponse(file_path)

        except Exception as e:
            log.exception(e)

            detail = None
            if r is not None:
                try:
                    res = r.json()
                    if "error" in res:
                        detail = f"External: {res['error']}"
                except Exception:
                    detail = f"External: {e}"

            raise HTTPException(
                status_code=r.status_code if r else 500,
                detail=detail if detail else "Open WebUI: Server Connection Error",
            )

    except ValueError:
        raise HTTPException(status_code=401, detail=ERROR_MESSAGES.OPENAI_NOT_FOUND)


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

        api_type = api_config.get("api_type", "")
        configured_models = build_configured_model_entries(
            api_type, api_config.get("model_ids", [])
        )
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
                    **(
                        {"provider_family": model_info["provider_family"]}
                        if model_info.get("provider_family")
                        else {}
                    ),
                    **(
                        {
                            "thinking_modes": model_info["thinking_modes"],
                            "thinking_default": model_info["thinking_default"],
                        }
                        if model_info.get("thinking_modes")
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
    key=lambda _, user: f"openai_all_models_{user.id}" if user else "openai_all_models",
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

                if model.get("thinking_modes"):
                    model_entry["thinking_modes"] = model["thinking_modes"]
                    model_entry["thinking_default"] = model.get(
                        "thinking_default", model["thinking_modes"][0]
                    )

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
        api_type = api_config.get("api_type", "")
        configured_models = build_configured_model_entries(
            api_type, api_config.get("model_ids", [])
        )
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
                        {"provider_family": model_info["provider_family"]}
                        if model_info.get("provider_family")
                        else {}
                    ),
                    **(
                        {
                            "thinking_modes": model_info["thinking_modes"],
                            "thinking_default": model_info["thinking_default"],
                        }
                        if model_info.get("thinking_modes")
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
            api_type = api_config.get("api_type", "")

            if is_anthropic_url(url) or api_type == "anthropic":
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
                    from open_webui.routers.response import _normalize_responses_base_url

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


def _is_grok_image_model(
    model_name: object, model: Optional[dict], model_info: object = None
) -> bool:
    workspace_meta = getattr(model_info, "meta", None)
    capabilities = getattr(workspace_meta, "capabilities", None) or (
        (model or {}).get("info", {}).get("meta", {}).get("capabilities") or {}
    )
    is_image_model = capabilities.get("is_image_model") is True
    normalized_name = str(model_name or "").strip().lower()
    return is_image_model and "grok" in normalized_name


def _last_user_prompt(messages: object) -> str:
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content", "")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            texts = [
                str(part.get("text") or "").strip()
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            return "\n".join(filter(None, texts)).strip()
    return ""


async def _generate_grok_imagine_image(
    request: Request,
    form_data: dict,
    user: UserModel,
    *,
    url: str,
    key: str,
    api_config: dict,
    model_id: str,
    upstream_model: str,
    metadata: Optional[dict] = None,
):
    prompt = _last_user_prompt(form_data.get("messages"))
    if not prompt:
        raise HTTPException(status_code=400, detail="Image prompt is required")

    image_payload: dict = {
        "model": upstream_model,
        "prompt": prompt,
        "response_format": "b64_json",
        "user": str(user.id),
    }
    for key_name in ("n", "aspect_ratio", "resolution"):
        if form_data.get(key_name) is not None:
            image_payload[key_name] = form_data[key_name]

    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config, metadata, user=user
    )
    request_url = f"{_normalize_openai_api_base_url(url)}/images/generations"
    session = None
    response = None
    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        )
        response = await session.post(
            request_url,
            data=json.dumps(image_payload, ensure_ascii=False),
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )
        try:
            response_data = await response.json()
        except Exception:
            response_data = await response.text()

        if response.status >= 400:
            if isinstance(response_data, (dict, list)):
                return JSONResponse(status_code=response.status, content=response_data)
            return PlainTextResponse(status_code=response.status, content=str(response_data))
        if not isinstance(response_data, dict):
            return PlainTextResponse(status_code=502, content=str(response_data))

        markdown_images: list[str] = []
        for image in response_data.get("data", []) or []:
            if not isinstance(image, dict):
                continue
            image_url = image.get("url")
            encoded = image.get("b64_json")
            if not image_url and isinstance(encoded, str) and encoded:
                mime_type = str(image.get("mime_type") or "image/jpeg")
                image_url = f"data:{mime_type};base64,{encoded}"
            if isinstance(image_url, str) and image_url:
                markdown_images.append(f"![Generated Image]({image_url})")

        if not markdown_images:
            return JSONResponse(
                status_code=502,
                content={"error": {"message": "Image provider returned no images"}},
            )

        usage = response_data.get("usage") or {}
        chat_response = {
            "id": f"image-{int(time.time())}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model_id,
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
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": 1,
                "total_tokens": 1,
                **(
                    {"cost_in_usd_ticks": usage.get("cost_in_usd_ticks")}
                    if isinstance(usage, dict)
                    and usage.get("cost_in_usd_ticks") is not None
                    else {}
                ),
            },
        }

        with CreditDeduct(
            user=user,
            model_id=model_id,
            body=form_data,
            is_stream=False,
        ) as credit_deduct:
            credit_deduct.run(response=chat_response)
            return credit_deduct.add_usage_to_resp(chat_response)
    finally:
        await cleanup_response(response, session)


@router.post("/chat/completions")
async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
    bypass_filter: Optional[bool] = False,
    bypass_system_prompt: bool = False,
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
        if model_info.base_model_id:
            base_model_id = (
                request.base_model_id
                if hasattr(request, "base_model_id")
                else model_info.base_model_id
            )  # Use request's base_model_id if available
            payload["model"] = base_model_id
            model_id = base_model_id

        params = model_info.params.model_dump()

        if params:
            system = params.pop("system", None)

            payload = apply_model_params_to_body_openai(params, payload)
            if not bypass_system_prompt:
                payload = apply_system_prompt_to_body(system, payload, metadata, user)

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
    if not models or model_id not in models:
        await get_all_models(request, user=user)
        models = request.app.state.OPENAI_MODELS
    model = models.get(model_id)

    if model:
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

    if "pipeline" in model and model.get("pipeline"):
        payload["user"] = {
            "name": user.name,
            "id": user.id,
            "email": user.email,
            "role": user.role,
        }

    url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
    key = request.app.state.config.OPENAI_API_KEYS[idx]

    configured_mapping = resolve_connection_model(
        api_config.get("api_type", ""),
        api_config.get("model_ids", []),
        payload.get("model", ""),
    )
    upstream_model = str(
        (configured_mapping or {}).get("model") or payload.get("model", "")
    )
    if _is_grok_image_model(upstream_model, model, model_info):
        return await _generate_grok_imagine_image(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
            upstream_model=upstream_model,
            metadata=metadata,
        )

    if is_anthropic_url(url) or api_config.get("api_type") == "anthropic":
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

    if api_config.get("api_type") == "gemini":
        from open_webui.routers.gemini import (
            generate_chat_completion as gemini_chat_completion,
        )

        return await gemini_chat_completion(
            request,
            payload,
            user,
            url=url,
            key=key,
            api_config=api_config,
            model_id=model_id,
        )

    if api_config.get("api_type") == "responses":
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

    if api_config.get("api_type") == "mix_think":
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

            return StreamingResponse(
                stream_wrapper(
                    user, model_id, form_data, r, session, stream_chunks_handler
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

            with CreditDeduct(
                user=user,
                model_id=model_id,
                body=form_data,
                is_stream=False,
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


async def embeddings(request: Request, form_data: dict, user):
    if user:
        check_credit_by_user_id(
            user_id=user.id, form_data={}, request=request
        )

    idx = 0
    body = json.dumps(form_data)
    model_id = form_data.get("model")
    models = request.app.state.OPENAI_MODELS
    if not models or model_id not in models:
        await get_all_models(request, user=user)
        models = request.app.state.OPENAI_MODELS
    if model_id in models:
        idx = models[model_id]["urlIdx"]

    url = request.app.state.config.OPENAI_API_BASE_URLS[idx]
    key = request.app.state.config.OPENAI_API_KEYS[idx]
    api_config = request.app.state.config.OPENAI_API_CONFIGS.get(
        str(idx),
        request.app.state.config.OPENAI_API_CONFIGS.get(url, {}),  # Legacy support
    )

    r = None
    session = None
    streaming = False

    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config, user=user
    )
    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
        )
        r = await session.request(
            method="POST",
            url=f"{_normalize_openai_api_base_url(url)}/embeddings",
            data=body,
            headers=headers,
            cookies=cookies,
        )

        if r.status >= 400:
            try:
                response_data = await r.json()
            except Exception:
                response_data = await r.text()
            if isinstance(response_data, (dict, list)):
                return JSONResponse(status_code=r.status, content=response_data)
            return PlainTextResponse(status_code=r.status, content=response_data)

        if "text/event-stream" in r.headers.get("Content-Type", ""):
            if user:
                with CreditDeduct(
                    user=user,
                    model_id=model_id,
                    body={
                        "messages": [{"role": "user", "content": form_data["input"]}]
                    },
                    is_stream=False,
                ) as credit_deduct:
                    credit_deduct.run(form_data["input"])
            streaming = True
            return StreamingResponse(
                stream_wrapper(user, model_id, form_data, r, session),
                status_code=r.status,
                headers=dict(r.headers),
            )
        else:
            try:
                response_data = await r.json()
            except Exception:
                response_data = await r.text()

            if user:
                with CreditDeduct(
                    user=user,
                    model_id=model_id,
                    body={
                        "messages": [{"role": "user", "content": form_data["input"]}]
                    },
                    is_stream=False,
                ) as credit_deduct:
                    if "usage" in response_data:
                        credit_deduct.is_official_usage = True
                        prompt_tokens = response_data["usage"]["prompt_tokens"]
                        credit_deduct.usage.prompt_tokens = prompt_tokens
                        credit_deduct.usage.total_tokens = prompt_tokens
                    else:
                        credit_deduct.run(form_data["input"])

            return response_data
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=r.status if r else 500,
            detail="Open WebUI: Server Connection Error",
        )
    finally:
        if not streaming:
            await cleanup_response(r, session)
