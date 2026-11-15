"""Synthetic audit payloads only: never read real audit logs or user data."""
import json
from unittest.mock import AsyncMock, Mock

import pytest
from starlette.requests import Request

from open_webui.utils.audit import (
    AuditContext, AuditLevel, AuditLoggingMiddleware, redact_secrets,
)


@pytest.mark.parametrize("field", [
    "password", "new_password", "PASSWORD", "client_secret", "access_token",
    "refresh_token", "OPENAI_API_KEYS", "api_key", "authorization", "tokens",
])
def test_masks_secret_fields_without_changing_public_values(field):
    result = json.loads(redact_secrets(json.dumps({field: "sensitive", "url": "public"})))
    assert result == {field: "********", "url": "public"}


@pytest.mark.parametrize("body", [
    '{"api_key":"secret-prefix',
    '{"api_key":"secret-prefix\\',
    '{"api_keys":["first-secret", "second-prefix',
    '{"api_keys":["first-secret", "second-prefix\\',
    '{"nested":{"Token":"escaped\\\"secret"}}',
    '{"api_keys":["first-secret", "second-secret"],"url":"safe"}',
])
def test_masks_lists_escaped_strings_and_truncated_secrets(body):
    redacted = redact_secrets(body)
    assert "secret" not in redacted
    assert "prefix" not in redacted
    assert "********" in redacted
    if '"url"' in body:
        assert '"url":"safe"' in redacted


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [4096, 35])
async def test_request_and_response_are_redacted_after_chunk_capture(limit):
    async def app(scope, receive, send):
        pass

    middleware = AuditLoggingMiddleware(app, audit_level=AuditLevel.REQUEST_RESPONSE)
    middleware._get_authenticated_user = AsyncMock(return_value=None)
    middleware.audit_logger.write = Mock()
    context = AuditContext(max_body_size=limit)
    request_body = b'{"url":"safe","OPENAI_API_KEYS":["private-request-secret"]}'
    response_body = b'{"url":"safe","access_token":"private-response-secret"}'
    for offset in range(0, len(request_body), 7):
        await middleware._capture_request(
            {"type": "http.request", "body": request_body[offset:offset + 7]}, context
        )
    await middleware._capture_response({"type": "http.response.start", "status": 200}, context)
    for offset in range(0, len(response_body), 7):
        await middleware._capture_response(
            {"type": "http.response.body", "body": response_body[offset:offset + 7]}, context
        )
    request = Request({"type": "http", "method": "POST", "path": "/api/test",
                       "scheme": "http", "server": ("test", 80), "headers": [],
                       "query_string": b""})
    await middleware._log_audit_entry(request, context)
    entry = middleware.audit_logger.write.call_args.args[0]
    assert entry.response_status_code == 200
    for value in [entry.request_object, entry.response_object]:
        assert "private" not in value
        assert "********" in value
        assert '"url":"safe"' in value
