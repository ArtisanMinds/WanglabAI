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
from open_webui.utils.new_api_billing import (
    extract_new_api_request_id,
    resolve_new_api_usage,
)
from open_webui.utils.anthropic_replay import strip_anthropic_private_fields
from open_webui.utils.misc import (
    cleanup_response,
    stream_chunks_handler,
    stream_wrapper,
)

log = logging.getLogger(__name__)


def _normalize_effort(value: Optional[str]) -> str:
    effort = str(value or "").strip().lower()
    if effort == "think":
        return "think"
    return "instant"


def _resolve_upstream_model(cfg: dict, effort: str) -> str:
    if effort == "think":
        return cfg.get("think_model") or cfg.get("instant_model", "")
    return cfg.get("instant_model", "")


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
    strip_anthropic_private_fields(payload.get("messages"))

    effort = _normalize_effort(payload.pop("reasoning_effort", None))

    api_type = (api_config or {}).get("api_type", "")
    cfg = resolve_connection_model(
        api_type, connection_model_source(api_config), payload.get("model", "")
    ) or {}

    upstream_model = _resolve_upstream_model(cfg, effort)
    if not upstream_model:
        return JSONResponse(
            status_code=400,
            content={"error": {"message": f"No upstream model for effort={effort}"}},
        )

    payload["model"] = upstream_model

    if "max_completion_tokens" in payload and "max_tokens" not in payload:
        payload["max_tokens"] = payload.pop("max_completion_tokens")
    elif "max_completion_tokens" in payload:
        del payload["max_completion_tokens"]

    headers, cookies = await get_headers_and_cookies(
        request, url, key, api_config or {}, metadata, user=user
    )

    api_base = (url or "").strip().rstrip("/")
    if not api_base.endswith("/v1"):
        api_base = f"{api_base}/v1"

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
            data=json.dumps(payload, ensure_ascii=False),
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )

        if "text/event-stream" in response.headers.get("Content-Type", ""):
            streaming = True
            provider_request_id = extract_new_api_request_id(response.headers)
            return StreamingResponse(
                stream_wrapper(
                    user,
                    model_id,
                    form_data,
                    response,
                    session,
                    stream_chunks_handler,
                    billing_base_url=url,
                    billing_api_key=key,
                    provider_request_id=provider_request_id,
                    credit_idempotency_key=(
                        f"provider:{provider_request_id}"
                        if provider_request_id
                        else None
                    ),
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

        provider_request_id = extract_new_api_request_id(response.headers)
        if provider_request_id and isinstance(response_data, dict):
            enriched, _record = await resolve_new_api_usage(
                response_data.get("usage"),
                base_url=url,
                api_key=key,
                headers=response.headers,
                request_id=provider_request_id,
                session=session,
            )
            response_data["usage"] = enriched

        with CreditDeduct(
            user=user,
            model_id=model_id,
            body=form_data,
            is_stream=False,
            idempotency_key=(
                f"provider:{provider_request_id}" if provider_request_id else None
            ),
        ) as credit_deduct:
            credit_deduct.run(response=response_data)
            return credit_deduct.add_usage_to_resp(response_data)
    finally:
        if not streaming:
            await cleanup_response(response, session)
