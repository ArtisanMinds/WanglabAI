import asyncio
from unittest.mock import patch

import pytest

from open_webui.utils.middleware import non_streaming_chat_response_handler


def _context(response_call=("provider-call", 1, 1)):
    return {
        "request": object(),
        "user": object(),
        "metadata": {
            "agent_run_id": "run-1",
            "_agent_pending_provider_call": response_call,
        },
        "events": [],
        "event_emitter": None,
    }


def test_agent_rejects_non_json_provider_response():
    with patch("open_webui.utils.middleware.record_provider_failed") as failed:
        with pytest.raises(RuntimeError, match="unsupported response"):
            asyncio.run(non_streaming_chat_response_handler("not-json", _context()))

    failed.assert_called_once()


def test_agent_rejects_provider_error_without_event_emitter():
    response = {"error": {"detail": "provider unavailable"}}
    with patch("open_webui.utils.middleware.record_provider_failed") as failed:
        with pytest.raises(RuntimeError, match="provider unavailable"):
            asyncio.run(non_streaming_chat_response_handler(response, _context()))

    failed.assert_called_once()
