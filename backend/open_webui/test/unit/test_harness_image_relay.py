import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import anyio
import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

from open_webui.routers import agents, gemini
from open_webui.utils import files, middleware


def _event(value):
    return f"data: {json.dumps(value)}\n\n"


async def _chunks(values):
    for value in values:
        yield value


def _request():
    app = Starlette(routes=[Route(
        "/api/v1/files/{id}/content", lambda request: None,
        name="get_file_content_by_id",
    )])
    request = Request({
        "type": "http", "method": "POST", "scheme": "http",
        "server": ("testserver", 80), "path": "/relay/chat/completions",
        "query_string": b"", "headers": [], "app": app,
    })
    request.state.metadata = {"chat_id": "chat-a", "message_id": "message-a"}
    return request


@pytest.fixture
def relay(monkeypatch):
    receipt = AsyncMock()
    workspace = (SimpleNamespace(root="/workspace/project", project_id=7), "src")
    monkeypatch.setattr(agents, "_record_relay_usage", receipt)
    monkeypatch.setattr(files, "get_conversation_workspace_target", Mock(return_value=workspace))
    return SimpleNamespace(
        request=_request(),
        run=SimpleNamespace(id="run-a", model_id="image-alias", protocol="openai-completions"),
        user=SimpleNamespace(id="user-a", role="user"),
        workspace=workspace,
        receipt=receipt,
    )


@pytest.mark.asyncio
async def test_image_stream_collects_trailing_usage_without_replacing_provider_identity():
    closed = Mock()

    async def source():
        try:
            yield _event({
                "id": "provider-image", "model": "actual-model", "created": 5,
                "choices": [{"delta": {"content": "partial"}, "finish_reason": "length"}],
                "usage": {"prompt_tokens": 4},
            })
            yield "data: [DONE]\n\n"
            yield _event({
                "id": "", "model": "image-alias", "created": 6, "choices": [],
                "usage": {"completion_tokens": 9, "new_api_request_id": "receipt-a"},
            })
        finally:
            closed()

    result = await agents._collect_image_completion(StreamingResponse(source()), {})
    assert result["id"] == "provider-image"
    assert result["model"] == "actual-model"
    assert result["created"] == 5
    assert result["choices"][0]["finish_reason"] == "length"
    assert result["usage"] == {
        "prompt_tokens": 4, "completion_tokens": 9, "new_api_request_id": "receipt-a",
    }
    closed.assert_called_once_with()


@pytest.mark.asyncio
async def test_image_stream_rejects_incomplete_output_and_keeps_receipt_data():
    result = {}
    source = _chunks([_event({
        "id": "partial-id", "model": "actual-model",
        "choices": [{"delta": {"content": "partial"}, "finish_reason": None}],
        "usage": {"completion_tokens": 2},
    })])
    with pytest.raises(HTTPException, match="before completion"):
        await agents._collect_image_completion(StreamingResponse(source), result)
    assert result["id"] == "partial-id"
    assert result["usage"]["completion_tokens"] == 2


@pytest.mark.parametrize("structured", [False, True])
def test_image_result_requires_durable_storage(relay, monkeypatch, structured):
    monkeypatch.setattr(files.requests, "get", Mock(side_effect=files.requests.HTTPError("expired")))
    url = "https://provider.test/expired.png"
    content = [{"type": "image_url", "image_url": {"url": url}}] if structured else f"![Image]({url})"
    with pytest.raises(HTTPException, match="could not be saved") as error:
        agents._image_completion_content(
            relay.request, {"choices": [{"message": {"content": content}}]},
            relay.request.state.metadata, relay.user,
        )
    assert error.value.status_code == 502


@pytest.mark.parametrize("wrapped", ["{url}", "<{url}>", "[Image]({url})"])
@pytest.mark.asyncio
async def test_gemini_image_url_becomes_a_preview_and_original_download(relay, monkeypatch, wrapped):
    url = "https://images.provider.test/result.png?signature=fixture&expires=123"
    native_file = SimpleNamespace(id="generated-a", filename="generated-image.png")
    original = b"original-image-bytes"
    downloaded = files.requests.Response()
    downloaded.status_code = 200
    downloaded.headers["Content-Type"] = "image/png"
    downloaded._content = original
    downloaded._content_consumed = True
    get = Mock(return_value=downloaded)
    upload = Mock(return_value=native_file)
    monkeypatch.setattr(files.requests, "get", get)
    monkeypatch.setattr(files, "upload_file_handler", upload)
    monkeypatch.setattr(files.Chats, "insert_chat_files", Mock())
    monkeypatch.setattr(files, "save_generated_images_to_workspace", AsyncMock())
    monkeypatch.setattr(agents, "generate_image_completion", AsyncMock(return_value=(
        gemini._gemini_response_to_openai({
            "candidates": [{"content": {"parts": [{"text": wrapped.format(url=url)}]}, "finishReason": "STOP"}],
        }, "nano-banana-pro")
    )))
    monkeypatch.setattr(agents, "_relay_run_and_model", AsyncMock(return_value=(
        relay.run, {"info": {"meta": {"capabilities": {"is_image_model": True}}}}, False,
    )))

    response = await agents.harness_chat_completion_relay(
        relay.request, {"model": "image-alias", "messages": [{"role": "user", "content": "Draw a cup"}]},
        x_wanglab_agent_run_id=relay.run.id, user=relay.user,
    )
    chunks = [chunk async for chunk in response.body_iterator]
    event = json.loads(chunks[0].removeprefix("data: "))
    content = event["choices"][0]["delta"]["content"]
    assert "![Generated Image](/api/v1/files/generated-a/content)" in content
    assert "[Download](/api/v1/files/generated-a/content?attachment=true)" in content
    assert url not in content
    get.assert_called_once_with(
        url, headers={"Accept-Encoding": "identity"},
        allow_redirects=False, timeout=30, stream=True,
    )
    assert upload.call_args.kwargs["file"].file.getvalue() == original
    relay.receipt.assert_awaited_once()


@pytest.mark.parametrize("content", [
    "https://provider.test/help",
    "https://provider.test/report.pdf",
    "[Documentation](https://provider.test/help)",
    "See https://provider.test/help for details.",
    "![Image](https://provider.test/result.png)\n\n[Download](https://provider.test/result.png)",
])
def test_image_text_normalization_preserves_other_links_and_existing_images(content):
    assert files.normalize_generated_image_text(content) == content


def test_bare_base64_image_uses_existing_upload_and_download_path(relay, monkeypatch):
    upload = Mock(return_value=SimpleNamespace(id="generated-a", filename="generated-image.png"))
    monkeypatch.setattr(files, "upload_file_handler", upload)
    monkeypatch.setattr(files.Chats, "insert_chat_files", Mock())
    content = agents._image_completion_content(
        relay.request, {"choices": [{"message": {"content": "data:image/png;base64,aW1hZ2U="}}]},
        relay.request.state.metadata, relay.user,
    )
    assert "![Generated Image](/api/v1/files/generated-a/content)" in content
    assert "/api/v1/files/generated-a/content?attachment=true" in content
    upload.assert_called_once()


@pytest.mark.asyncio
async def test_image_relay_uses_current_input_and_original_downloadable_workspace_file(relay, monkeypatch):
    previous = "/api/v1/files/previous/content"
    native_file = SimpleNamespace(id="generated-a", filename="generated-image.png")
    image_bytes = b"original-image"
    encoded = base64.b64encode(image_bytes).decode()
    uploads = []

    def upload(request, *, file, metadata, user, **kwargs):
        uploads.append((file.file.read(), metadata, user.id))
        return native_file

    async def save(request, user):
        assert request.state.image_workspace_target is relay.workspace
        assert request.state.generated_image_files == [(native_file, image_bytes, "image/png")]
        request.state.generated_image_files = []

    async def generate(request, payload, user):
        assert request.state.credit_idempotency_prefix == "provider"
        assert user is relay.user
        assert set(payload) == {"model", "messages", "stream", "metadata"}
        assert payload["stream"] is False
        assert payload["model"] == "image-alias"
        assert payload["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Old prompt"}]}, {
            "role": "assistant", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,b2xk"}},
            ],
        }, {
            "role": "user", "content": [
                {"type": "text", "text": "Use a white background."},
            ],
        }]
        request.state.new_api_request_id = "receipt-a"
        request.state.provider_base_url = "https://new-api.test/v1"
        return {
            "id": "provider-a", "model": "actual-image-model", "created": 123,
            "choices": [{
                "message": {"role": "assistant", "content": f"![Image](data:image/png;base64,{encoded})"},
                "finish_reason": "length",
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }

    association = Mock()
    monkeypatch.setattr(agents, "generate_image_completion", generate)
    monkeypatch.setattr(files, "upload_file_handler", upload)
    monkeypatch.setattr(files.Chats, "insert_chat_files", association)
    monkeypatch.setattr(files, "save_generated_images_to_workspace", save)
    loader = Mock(return_value="data:image/png;base64,b2xk")
    monkeypatch.setattr(middleware, "get_image_base64_from_url", loader)
    response = agents._image_chat_completion_relay(relay.request, {
        "tools": [{"type": "function", "function": {"name": "bash"}}],
        "reasoning_effort": "high", "messages": [
            {"role": "system", "content": "Harness prompt"},
            {"role": "user", "content": "Old prompt"},
            {"role": "assistant", "content": f"![Previous]({previous})"},
            {"role": "tool", "content": "Old tool output"},
            {"role": "user", "content": "Use a white background."},
        ],
    }, relay.run, relay.user)
    events = []
    async for chunk in response.body_iterator:
        events.extend(
            json.loads(frame.removeprefix("data: "))
            for frame in chunk.strip().split("\n\n")
            if frame != "data: [DONE]"
        )
    loader.assert_called_once_with(previous, relay.user)
    assert len(events) == 2
    assert events[0]["model"] == events[1]["model"] == "actual-image-model"
    assert "usage" not in events[0]
    assert events[1]["usage"] == {"prompt_tokens": 10, "completion_tokens": 20}
    assert events[1]["choices"][0]["finish_reason"] == "length"
    content = events[0]["choices"][0]["delta"]["content"]
    assert "/api/v1/files/generated-a/content" in content
    assert "attachment=true" in content
    assert "data:image/" not in content
    assert uploads == [(image_bytes, relay.request.state.metadata, "user-a")]
    association.assert_called_once_with(
        chat_id="chat-a", message_id="message-a", file_ids=["generated-a"], user_id="user-a", db=None,
    )
    receipt = relay.receipt.call_args.kwargs
    assert receipt["provider_response_id"] == "provider-a"
    assert receipt["provider_request_id"] == "receipt-a"
    assert receipt["raw_usage"] == events[1]["usage"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancellation", ["asyncio", "anyio"])
async def test_image_stop_closes_adapter_and_persists_partial_receipt(relay, monkeypatch, cancellation):
    started = asyncio.Event()
    closed = asyncio.Event()
    recorded = []

    async def source():
        try:
            yield _event({
                "id": "provider-a", "model": "actual-image-model", "choices": [],
                "usage": {"prompt_tokens": 7},
            })
            started.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def generate(request, *_args):
        request.state.new_api_request_id = "receipt-stop"
        request.state.provider_base_url = "https://new-api.test/v1"
        return StreamingResponse(source())

    async def receipt(**kwargs):
        await anyio.sleep(0)
        recorded.append(kwargs)

    monkeypatch.setattr(agents, "generate_image_completion", generate)
    monkeypatch.setattr(agents, "_record_relay_usage", receipt)
    response = agents._image_chat_completion_relay(relay.request, {
        "messages": [{"role": "user", "content": "Draw a square"}],
    }, relay.run, relay.user)

    async def consume():
        async for _chunk in response.body_iterator:
            pytest.fail("Cancelled generation must not emit a successful result")

    if cancellation == "asyncio":
        task = asyncio.create_task(consume())
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        async with anyio.create_task_group() as group:
            group.start_soon(consume)
            await asyncio.wait_for(started.wait(), timeout=1)
            group.cancel_scope.cancel()
    assert closed.is_set()
    assert len(recorded) == 1
    assert recorded[0]["provider_request_id"] == "receipt-stop"
    assert recorded[0]["provider_response_id"] == "provider-a"
    assert recorded[0]["raw_usage"] == {"prompt_tokens": 7}


@pytest.mark.asyncio
async def test_image_provider_error_is_a_terminal_error_event(relay, monkeypatch):
    monkeypatch.setattr(agents, "generate_image_completion", AsyncMock(return_value=JSONResponse(
        status_code=400, content={"error": {"message": "Unsupported image size"}},
    )))
    response = agents._image_chat_completion_relay(relay.request, {
        "messages": [{"role": "user", "content": "Draw a square"}],
    }, relay.run, relay.user)
    chunks = [chunk async for chunk in response.body_iterator]
    assert len(chunks) == 1
    event = json.loads(chunks[0].removeprefix("data: "))
    assert event["error"]["code"] == 400
    assert "Unsupported image size" in event["error"]["message"]


@pytest.mark.asyncio
async def test_responses_image_output_is_kept_without_duplicate_text(monkeypatch):
    output = [
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Here is the image."}]},
        {"type": "image_generation_call", "result": "aW1hZ2U="},
    ]
    source = _chunks([_event({
        "id": "provider-a", "model": "actual-model",
        "output": output,
        "choices": [{"delta": {"content": "Here is the image."}, "finish_reason": "stop"}],
    }), "data: [DONE]\n\n"])
    result = await agents._collect_image_completion(StreamingResponse(source), {})
    assert result["output"] == output
    monkeypatch.setattr(middleware, "get_image_url_from_base64", Mock(return_value="/api/v1/files/image-a/content"))
    content = agents._image_completion_content(_request(), result, {}, SimpleNamespace(id="user-a"))
    assert content.count("Here is the image.") == 1
    assert "/api/v1/files/image-a/content?attachment=true" in content
