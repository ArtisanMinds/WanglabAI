from __future__ import annotations

import json
import logging
import hmac
import hashlib
from typing import Optional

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
    base = (url or "").strip().rstrip("/")
    return f"{base}/v1" if base else base


def _normalize_responses_effort(value: Optional[str]) -> str:
    effort = str(value or "").strip().lower()
    if not effort or effort in {"none", "instant"}:
        return "none"
    if effort == "max":
        return "xhigh"
    if effort in {"low", "medium", "high", "xhigh"}:
        return effort
    return "none"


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
    from open_webui.utils.provider_models import resolve_connection_model

    payload = {**form_data}
    metadata = payload.pop("metadata", None)
    payload["reasoning_effort"] = _normalize_responses_effort(
        payload.get("reasoning_effort")
    )

    # Resolve display name to actual API model ID
    mapping = resolve_connection_model(
        "responses", (api_config or {}).get("model_ids", []), payload.get("model", "")
    )
    if mapping and mapping.get("model"):
        payload["model"] = mapping["model"]

    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config or {}, metadata, user=user
    )

    api_base = _normalize_responses_base_url(url)
    payload = convert_chat_completions_to_responses_payload(payload)
    payload["prompt_cache_key"] = str(
        (api_config or {}).get("prompt_cache_key")
        or _prompt_cache_key(metadata, user)
    )
    prompt_cache_retention = (api_config or {}).get("prompt_cache_retention")
    if prompt_cache_retention in {"in_memory", "24h"}:
        payload["prompt_cache_retention"] = prompt_cache_retention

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
        response = await session.post(
            request_url,
            data=json.dumps(payload, ensure_ascii=False),
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )

        if response.status >= 400:
            try:
                response_data = await response.json()
            except Exception:
                response_data = await response.text()
            if isinstance(response_data, (dict, list)):
                return JSONResponse(status_code=response.status, content=response_data)
            return PlainTextResponse(status_code=response.status, content=response_data)

        if "text/event-stream" in response.headers.get("Content-Type", ""):
            streaming = True

            async def _stream_gen():
                try:
                    with CreditDeduct(
                        user=user, model_id=model_id, body=form_data, is_stream=True
                    ) as credit_deduct:
                        async for chunk in responses_stream_to_chat_completions(
                            response, model_id
                        ):
                            credit_deduct.run(response=chunk)
                            yield chunk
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

        with CreditDeduct(
            user=user,
            model_id=model_id,
            body=form_data,
            is_stream=False,
        ) as credit_deduct:
            credit_deduct.run(response=openai_response)
            return credit_deduct.add_usage_to_resp(openai_response)
    except Exception as exc:
        log.exception(exc)
        raise
    finally:
        if not streaming:
            await cleanup_response(response, session)
