from __future__ import annotations

import json
import logging
import hmac
import hashlib
import re
from copy import deepcopy
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from open_webui.env import (
    AIOHTTP_CLIENT_READ_BUFFER_SIZE,
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT,
    WEBUI_SECRET_KEY,
)
from open_webui.utils.credit.usage import CreditDeduct
from open_webui.utils.new_api_billing import (
    extract_new_api_request_id,
    resolve_new_api_usage,
    settle_credit_deduct_from_new_api,
)
from open_webui.utils.misc import (
    cleanup_response,
)
from open_webui.utils.openai_responses import (
    convert_chat_completions_to_responses_payload,
    convert_responses_to_chat_completions,
    responses_stream_to_chat_completions,
)

log = logging.getLogger(__name__)


def _normalize_responses_base_url(url: str) -> str:
    base = (url or "").strip()
    if not base:
        return base
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if not path.endswith("/v1"):
        path = f"{path}/v1" if path else "/v1"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment)).rstrip("/")


def _is_gpt_5_6(model: str) -> bool:
    return bool(
        re.search(
            r"(?:^|[^0-9])gpt[-_. ]?5[-_. ]?6(?:$|[^0-9])",
            str(model or ""),
            re.IGNORECASE,
        )
    )


def _is_grok(model: str) -> bool:
    return bool(
        re.search(
            r"(?:^|[^a-z0-9])grok(?:$|[^a-z0-9])",
            str(model or ""),
            re.IGNORECASE,
        )
    )


def _is_grok_4_5(model: str) -> bool:
    return bool(
        re.search(
            r"(?:^|[^0-9])grok[-_. ]?4[-_. ]?5(?:$|[^0-9])",
            str(model or ""),
            re.IGNORECASE,
        )
    )


def _is_grok_4_6(model: str) -> bool:
    return bool(
        re.search(
            r"(?:^|[^0-9])grok[-_. ]?4[-_. ]?6(?:$|[^0-9])",
            str(model or ""),
            re.IGNORECASE,
        )
    )


def _normalize_responses_effort(value: Optional[str], model: str = "") -> str:
    effort = str(value or "").strip().lower()

    if _is_gpt_5_6(model):
        if effort == "high":
            return "xhigh"
        if effort in {"low", "medium", "xhigh", "max"}:
            return effort
        return "low"

    if _is_grok_4_6(model):
        if effort == "max":
            return "xhigh"
        if effort in {"low", "medium", "high", "xhigh"}:
            return effort
        return "high"

    if not effort or effort in {"none", "instant"}:
        effort = "none"
    elif effort not in {"low", "medium", "high", "xhigh", "max"}:
        effort = "none"

    if _is_grok_4_5(model):
        return effort if effort in {"low", "medium", "high"} else "high"
    if effort == "max":
        return "xhigh"
    return effort


def _prompt_cache_key(metadata: Optional[dict], user) -> str:
    metadata = metadata or {}
    user_id = getattr(user, "id", None) or metadata.get("user_id") or "anonymous"

    parent_message = metadata.get("parent_message") or {}
    if not isinstance(parent_message, dict):
        parent_message = {}

    conversation_id = (
        metadata.get("chat_id")
        or parent_message.get("id")
        or metadata.get("parent_message_id")
        or metadata.get("message_id")
        or "default"
    )
    raw = f"responses-cache-v1:{user_id}:{conversation_id}"
    digest = hmac.new(
        str(WEBUI_SECRET_KEY or "").encode("utf-8"),
        raw.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest[:48]



def _extract_stateful_responses_context(
    messages: object,
) -> tuple[list[dict], Optional[str]]:
    if not isinstance(messages, list):
        return [], None

    previous_response_id = None
    anchor_index = -1

    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue

        response_id = message.get("provider_response_id")
        if response_id:
            previous_response_id = str(response_id)
            anchor_index = index
            break

    if not previous_response_id:
        return [deepcopy(message) for message in messages if isinstance(message, dict)], None

    return (
        [
            deepcopy(message)
            for message in messages[anchor_index + 1 :]
            if isinstance(message, dict)
        ],
        previous_response_id,
    )



def _is_previous_response_not_found_error(response_data: object) -> bool:
    if not isinstance(response_data, dict):
        return False

    error = response_data.get("error")
    if isinstance(error, dict):
        code = error.get("code") or error.get("type") or error.get("message")
        if isinstance(code, str) and "previous_response_not_found" in code:
            return True

    detail = response_data.get("detail")
    if isinstance(detail, dict):
        code = detail.get("code") or detail.get("type") or detail.get("message")
        if isinstance(code, str) and "previous_response_not_found" in code:
            return True

    return False


async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user,
    *,
    url: str,
    key: str,
    api_config: Optional[dict] = None,
    model_id: str = "",
):
    from open_webui.routers.openai import get_headers_and_cookies
    from open_webui.utils.provider_models import (
        connection_model_source,
        resolve_connection_model,
    )

    payload = {**form_data}
    metadata = payload.pop("metadata", None)
    mapping = resolve_connection_model(
        "responses", connection_model_source(api_config), payload.get("model", "")
    )
    if mapping and mapping.get("model"):
        payload["model"] = mapping["model"]
    payload["reasoning_effort"] = _normalize_responses_effort(
        payload.get("reasoning_effort"), payload.get("model", "")
    )
    full_history_payload = deepcopy(payload)

    previous_response_id = None
    if _is_grok(payload.get("model", "")):
        stateful_messages, previous_response_id = _extract_stateful_responses_context(
            payload.get("messages")
        )
        payload["messages"] = stateful_messages

    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config or {}, metadata, user=user
    )

    api_base = _normalize_responses_base_url(url)
    is_grok = _is_grok(payload.get("model", ""))
    prompt_cache_key = (api_config or {}).get("prompt_cache_key")
    prompt_cache_retention = (api_config or {}).get("prompt_cache_retention")

    def build_request_payload(
        chat_payload: dict, *, previous_response_id_override: Optional[str] = None
    ) -> dict:
        request_payload = convert_chat_completions_to_responses_payload(
            deepcopy(chat_payload)
        )
        if previous_response_id_override:
            request_payload["previous_response_id"] = previous_response_id_override
        if prompt_cache_key:
            request_payload["prompt_cache_key"] = str(prompt_cache_key)
        else:
            request_payload["prompt_cache_key"] = _prompt_cache_key(metadata, user)

        if is_grok:
            request_payload["store"] = True
            include = request_payload.get("include")
            if not isinstance(include, list):
                include = []
            if "reasoning.encrypted_content" not in include:
                include.append("reasoning.encrypted_content")
            request_payload["include"] = include
        elif prompt_cache_retention in {"in_memory", "24h"}:
            request_payload["prompt_cache_retention"] = prompt_cache_retention

        return request_payload

    payload = build_request_payload(
        payload, previous_response_id_override=previous_response_id
    )

    request_url = f"{api_base}/responses"
    session = None
    response = None
    streaming = False

    try:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        )

        async def _post_request(request_payload: dict):
            return await session.post(
                request_url,
                data=json.dumps(request_payload, ensure_ascii=False),
                headers=headers,
                cookies=cookies,
                ssl=AIOHTTP_CLIENT_SESSION_SSL,
            )

        response = await _post_request(payload)

        if response.status >= 400:
            try:
                response_data = await response.json()
            except Exception:
                response_data = await response.text()

            if (
                previous_response_id
                and _is_previous_response_not_found_error(response_data)
            ):
                response.close()
                payload = build_request_payload(full_history_payload)
                response = await _post_request(payload)
                if response.status >= 400:
                    try:
                        response_data = await response.json()
                    except Exception:
                        response_data = await response.text()
                else:
                    response_data = None

            if response.status >= 400:
                if isinstance(response_data, (dict, list)):
                    return JSONResponse(status_code=response.status, content=response_data)
                return PlainTextResponse(status_code=response.status, content=response_data)

        if "text/event-stream" in response.headers.get("Content-Type", ""):
            streaming = True
            request_id = extract_new_api_request_id(response.headers)

            async def _stream_gen():
                try:
                    with CreditDeduct(
                        user=user,
                        model_id=model_id,
                        body=form_data,
                        is_stream=True,
                        idempotency_key=(
                            f"provider:{request_id}" if request_id else None
                        ),
                    ) as credit_deduct:
                        async for chunk in responses_stream_to_chat_completions(
                            response, model_id
                        ):
                            credit_deduct.run(response=chunk)
                            yield chunk
                        await settle_credit_deduct_from_new_api(
                            credit_deduct,
                            base_url=url,
                            api_key=key,
                            headers=response.headers,
                            session=session,
                        )
                        yield credit_deduct.usage_message.encode()
                finally:
                    response.close()
                    await session.close()

            return StreamingResponse(
                _stream_gen(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )

        try:
            response_data = await response.json()
        except Exception:
            response_data = await response.text()

        if not isinstance(response_data, dict):
            return PlainTextResponse(status_code=502, content=str(response_data))

        openai_response = convert_responses_to_chat_completions(
            response_data, model_id=model_id
        )

        request_id = extract_new_api_request_id(response.headers)
        if request_id:
            enriched, _record = await resolve_new_api_usage(
                openai_response.get("usage"),
                base_url=url,
                api_key=key,
                headers=response.headers,
                request_id=request_id,
                session=session,
            )
            openai_response["usage"] = enriched

        with CreditDeduct(
            user=user,
            model_id=model_id,
            body=form_data,
            is_stream=False,
            idempotency_key=(f"provider:{request_id}" if request_id else None),
        ) as credit_deduct:
            credit_deduct.run(response=openai_response)
            return credit_deduct.add_usage_to_resp(openai_response)
    except Exception as exc:
        log.exception(exc)
        raise
    finally:
        if not streaming:
            await cleanup_response(response, session)
