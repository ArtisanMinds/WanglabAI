from __future__ import annotations

import json
import logging
from typing import Optional

import aiohttp
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from open_webui.env import (
    AIOHTTP_CLIENT_READ_BUFFER_SIZE,
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT,
)
from open_webui.utils.credit.usage import CreditDeduct
from open_webui.utils.misc import (
    cleanup_response,
    stream_chunks_handler,
    stream_wrapper,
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


def _requires_responses_api(tools: Optional[list[dict]]) -> bool:
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "").strip().lower()
        if not tool_type or tool_type == "function":
            continue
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
    from open_webui.routers.openai import (
        get_headers_and_cookies,
        is_openai_reasoning_model,
        openai_reasoning_model_handler,
    )
    from open_webui.utils.provider_models import resolve_connection_model

    payload = {**form_data}
    metadata = payload.pop("metadata", None)
    requested_effort = _normalize_responses_effort(payload.get("reasoning_effort"))
    requires_responses_api = _requires_responses_api(payload.get("tools") or [])
    previous_response_id = payload.get("previous_response_id")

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

    if (
        requested_effort == "none"
        and not requires_responses_api
        and not previous_response_id
    ):
        chat_payload = {**payload}
        chat_payload.pop("reasoning_effort", None)

        if is_openai_reasoning_model(str(chat_payload.get("model") or "")):
            chat_payload = openai_reasoning_model_handler(chat_payload)
        elif "max_completion_tokens" in chat_payload and "max_tokens" not in chat_payload:
            chat_payload["max_tokens"] = chat_payload.pop("max_completion_tokens")

        request_url = f"{api_base}/chat/completions"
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
                data=json.dumps(chat_payload, ensure_ascii=False),
                headers=headers,
                cookies=cookies,
                ssl=AIOHTTP_CLIENT_SESSION_SSL,
            )

            if "text/event-stream" in response.headers.get("Content-Type", ""):
                streaming = True
                return StreamingResponse(
                    stream_wrapper(
                        user,
                        model_id,
                        form_data,
                        response,
                        session,
                        stream_chunks_handler,
                    ),
                    status_code=response.status,
                    headers=dict(response.headers),
                )

            try:
                response_data = await response.json()
            except Exception:
                response_data = await response.text()

            if response.status >= 400:
                if isinstance(response_data, (dict, list)):
                    return JSONResponse(status_code=response.status, content=response_data)
                return PlainTextResponse(status_code=response.status, content=response_data)

            with CreditDeduct(
                user=user,
                model_id=model_id,
                body=form_data,
                is_stream=False,
            ) as credit_deduct:
                credit_deduct.run(response=response_data)
                return credit_deduct.add_usage_to_resp(response_data)
        finally:
            if not streaming:
                await cleanup_response(response, session)

    payload = convert_chat_completions_to_responses_payload(payload)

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

        if response.status >= 400:
            if isinstance(response_data, (dict, list)):
                return JSONResponse(status_code=response.status, content=response_data)
            return PlainTextResponse(status_code=response.status, content=response_data)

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
