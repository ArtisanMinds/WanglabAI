import base64
from email.parser import BytesParser
from email.policy import default
from io import BytesIO
import json
import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from PIL import Image

from open_webui.routers import agents, gemini, openai
from open_webui.utils import agent_runtime
from open_webui.utils.image_generation import (
    IMAGE_ASPECT_RATIOS,
    image_api_url,
    image_generation_protocol,
    image_generation_catalog,
    normalize_image_options,
    openai_image_size,
    resolve_image_aspect_ratio,
)


def _image(width=16, height=16):
    output = BytesIO()
    Image.new("RGB", (width, height), "white").save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()


@pytest.fixture
def transport(monkeypatch):
    image = _image(1254, 1254)
    response = SimpleNamespace(
        status=200,
        headers={"X-Oneapi-Request-Id": "receipt-image"},
        json=AsyncMock(return_value={"data": [{"b64_json": image.split(",", 1)[1]}]}),
        text=AsyncMock(return_value=""),
        close=MagicMock(),
    )
    session = SimpleNamespace(post=AsyncMock(return_value=response), close=AsyncMock())
    session_factory = MagicMock(return_value=session)
    monkeypatch.setattr(openai.aiohttp, "ClientSession", session_factory)
    monkeypatch.setattr(openai, "get_headers_and_cookies", AsyncMock(return_value=(
        {"Authorization": "Bearer fixture-key", "Content-Type": "application/json"}, {},
    )))
    cleanup = AsyncMock()
    monkeypatch.setattr(openai, "cleanup_response", cleanup)
    monkeypatch.setattr(openai, "resolve_new_api_usage", AsyncMock(return_value=(
        {"total_cost": 0.5, "new_api_request_id": "receipt-image"}, None,
    )))
    billing = MagicMock()
    billing.__enter__.return_value = billing
    billing.add_usage_to_resp.side_effect = lambda result: result
    monkeypatch.setattr(openai, "CreditDeduct", lambda **_kwargs: billing)
    return SimpleNamespace(
        request=SimpleNamespace(state=SimpleNamespace()),
        user=SimpleNamespace(id="user-image", role="user"),
        response=response, session=session, session_factory=session_factory, billing=billing, cleanup=cleanup,
    )


async def _generate(transport, family, *, options=None, references=(), config=None, messages=None, upstream_model=None):
    return await openai._generate_native_image(
        transport.request,
        {
            "messages": messages if messages is not None else [{"role": "user", "content": [
                {"type": "text", "text": "Draw a square"},
                *[{"type": "image_url", "image_url": {"url": url}} for url in references],
            ]}],
            "image_generation": options, "n": 8, "reasoning_effort": "high",
        },
        transport.user,
        url="https://new-api.test/v1", key="fixture-key", api_config=config or {},
        model_id="managed-image", upstream_model=upstream_model or ("grok-image" if family == "xai" else "gpt-image-2.5"),
        image_api=family,
    )


@pytest.mark.parametrize("model,family", [
    ("gpt-image-2.5-flare", "openai"), ("nano-banana-pro", "gemini"),
    ("nano-banana-2", "gemini"), ("grok-image", "xai"),
    ("Seedream-5-Pro", "openai"), ("gemini-3.1-flash-image", "gemini"),
    ("doubao-seedream-5.0-pro", "openai"),
    ("nano-banana-2.1", "gemini"), ("Nano Banana 2.1", "gemini"),
    ("google/nano-banana-2.1", "gemini"), ("nano-banana-3", "gemini"),
    ("doubao-seedream-5.5", "openai"),
    ("gpt-image-2.6-flare", "openai"), ("gpt-image-2.6-sunburst", "openai"),
])
def test_model_id_selects_native_image_api(model, family):
    assert image_generation_protocol({"info": {"meta": {"catalogModelId": model}}}) == family


def test_image_protocol_override_preserves_direct_provider_routes():
    model = {"info": {"meta": {"catalogModelId": "nano-banana-2.1", "image_api": "openai"}}}
    assert image_generation_protocol(model, "nano-banana-2.1") == "openai"


@pytest.mark.asyncio
async def test_image_request_waits_for_a_complete_image_and_retains_connect_deadline(transport):
    from open_webui.utils.image_generation import IMAGE_GENERATION_TIMEOUT_SECONDS, IMAGE_RELAY_TIMEOUT_MS

    await _generate(transport, "openai")
    timeout = transport.session_factory.call_args.kwargs["timeout"]
    assert timeout.total == IMAGE_GENERATION_TIMEOUT_SECONDS
    assert timeout.connect == 15
    assert timeout.total * 1000 < IMAGE_RELAY_TIMEOUT_MS
    transport.session.post.assert_awaited_once()
    transport.cleanup.assert_awaited_once()


def test_native_google_url_replaces_gateway_version_and_retains_prefix():
    assert image_api_url("https://relay.test/provider/v1?tenant=one", "models/nano-banana-2:generateContent", "v1beta") == (
        "https://relay.test/provider/v1beta/models/nano-banana-2:generateContent?tenant=one"
    )


def test_automatic_gpt_aspect_uses_reference_and_valid_pixel_dimensions():
    options = normalize_image_options({"resolution": "2K", "aspectRatio": "auto"})
    ratio = resolve_image_aspect_ratio(options, [_image(32, 48)])
    assert ratio == "2:3"
    width, height = map(int, openai_image_size(options, ratio).split("x"))
    assert width % 16 == height % 16 == 0
    assert width < height <= 3840


def test_image_route_migration_preserves_other_models_and_access(monkeypatch):
    import sqlalchemy as sa

    migration = importlib.import_module("open_webui.migrations.versions.a6b7c8d9e0f1_native_image_routes")
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    configs = sa.Table("config", metadata, sa.Column("id", sa.Integer, primary_key=True),
                       sa.Column("data", sa.JSON), sa.Column("version", sa.Integer), sa.Column("updated_at", sa.DateTime))
    models = sa.Table("model", metadata, sa.Column("id", sa.String, primary_key=True),
                      sa.Column("meta", sa.Text), sa.Column("params", sa.Text), sa.Column("base_model_id", sa.Text),
                      sa.Column("updated_at", sa.BigInteger), sa.Column("access_control", sa.Text))
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(configs.insert(), {"id": 1, "version": 1, "data": {"openai": {"api_configs": {
            "1": {"enable": True, "api_type": "openai", "models": [
                {"id": "grok-imagine-image", "name": "Image alias"},
                {"id": "text-model", "name": "Text alias"},
            ]},
        }}, "unrelated": True}})
        connection.execute(models.insert(), [{
            "id": "Image alias", "meta": json.dumps({"description": "Retained"}),
            "params": json.dumps({"reasoning_effort": "high", "seed": 123}),
            "base_model_id": None, "access_control": "original-grants",
        }, {
            "id": "text-model", "meta": "{}", "params": '{"temperature":0.2}',
            "base_model_id": None, "access_control": "text-grants",
        }])
        monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
        migration.upgrade()
        config = connection.execute(sa.select(configs.c.data)).scalar_one()
        assert config["unrelated"] is True
        entry = config["openai"]["api_configs"]["1"]
        assert entry["image_options_transport"] == "new_api"
        assert entry["models"][0]["id"] == "grok-image"
        assert entry["models"][1] == {"id": "text-model", "name": "Text alias"}
        rows = {row["id"]: row for row in connection.execute(sa.select(models)).mappings()}
        image_meta = json.loads(rows["Image alias"]["meta"])
        assert image_meta["catalogModelId"] == "grok-image"
        assert image_meta["image_api"] == "xai"
        assert image_meta["description"] == "Retained"
        assert image_meta["capabilities"] == {"text": True, "vision": True, "is_image_model": True, "output_text": False}
        assert json.loads(rows["Image alias"]["params"]) == {"seed": 123}
        assert rows["Image alias"]["access_control"] == "original-grants"
        assert rows["text-model"]["meta"] == "{}"
        assert json.loads(rows["text-model"]["params"]) == {"temperature": 0.2}


@pytest.mark.parametrize("quality,size", [("2K", "2048x2048"), ("4K", "4096x4096")])
@pytest.mark.asyncio
async def test_smaller_successful_image_is_accepted_once_and_billed_once(transport, quality, size):
    result = await _generate(transport, "openai", options={"resolution": quality, "aspectRatio": "1:1"})
    call = transport.session.post.call_args
    assert call.args[0] == "https://new-api.test/v1/images/generations"
    payload = json.loads(call.kwargs["data"])
    assert payload == {"model": "gpt-image-2.5", "prompt": "Draw a square", "n": 1, "size": size, "response_format": "b64_json"}
    assert "data:image/png;base64," in result["choices"][0]["message"]["content"]
    assert result["usage"]["total_cost"] == 0.5
    transport.session.post.assert_awaited_once()
    transport.billing.run.assert_called_once()
    transport.cleanup.assert_awaited_once_with(transport.response, transport.session)


@pytest.mark.parametrize("model", ["gpt-image-2.5-flare", "gpt-image-2.6-flare", "provider/gpt-image-2.6-sunburst"])
@pytest.mark.asyncio
async def test_gpt_image_receives_bytes_without_a_temporary_image_download(transport, model):
    transport.response.json.return_value["data"][0]["url"] = "https://temporary.provider.test/expired"
    result = await _generate(transport, "openai", upstream_model=model)
    payload = json.loads(transport.session.post.call_args.kwargs["data"])
    assert payload["response_format"] == "b64_json"
    content = result["choices"][0]["message"]["content"]
    assert "data:image/png;base64," in content
    assert "temporary.provider.test" not in content
    transport.session.post.assert_awaited_once()
    transport.billing.run.assert_called_once()


@pytest.mark.parametrize("model", ["nano-banana-2.1", "Seedream-5-Pro"])
@pytest.mark.asyncio
async def test_other_image_providers_keep_their_existing_request_format(transport, model):
    await _generate(transport, "openai", upstream_model=model)
    payload = json.loads(transport.session.post.call_args.kwargs["data"])
    assert "response_format" not in payload


@pytest.mark.parametrize("qualities,remembered,selected", [
    (["1K", "4K"], "4K", "4K"),
    (["1K", "4K"], "2K", "1K"),
    (["4K"], "1K", "4K"),
    (["1K", "2K"], "4K", "2K"),
])
def test_model_quality_checkboxes_control_catalog_and_selection(qualities, remembered, selected):
    model = {"info": {"meta": {"capabilities": {"is_image_model": True, "image_quality_selection": True, "image_resolutions": qualities}}}}
    assert image_generation_catalog(model)["resolutions"] == qualities
    assert normalize_image_options({"resolution": remembered, "aspectRatio": "auto"}, model=model) == {
        "resolution": selected, "aspectRatio": "auto",
    }


@pytest.mark.parametrize("image_model,quality_enabled,aspect_enabled", [
    (True, False, False), (True, True, False), (True, False, True), (True, True, True),
    (False, True, True),
])
def test_image_controls_require_their_capability_and_image_output(image_model, quality_enabled, aspect_enabled):
    model = {"info": {"meta": {"capabilities": {
        "is_image_model": image_model,
        "image_quality_selection": quality_enabled,
        "image_aspect_ratio_selection": aspect_enabled,
        "image_resolutions": ["2K", "4K"],
    }}}}
    catalog = image_generation_catalog(model)
    assert catalog["resolutions"] == (["2K", "4K"] if image_model and quality_enabled else [])
    assert bool(catalog["aspectRatios"]) is (image_model and aspect_enabled)
    assert normalize_image_options({"resolution": "4K", "aspectRatio": "16:9"}, model=model) == {
        "resolution": "4K" if image_model and quality_enabled else "1K",
        "aspectRatio": "16:9" if image_model and aspect_enabled else "auto",
    }


def test_unconfigured_image_controls_use_safe_defaults():
    model = {"capabilities": {"is_image_model": True}}
    assert image_generation_catalog(model) == {"resolutions": ["1K"], "aspectRatios": list(IMAGE_ASPECT_RATIOS)}
    assert normalize_image_options({"resolution": "4K", "aspectRatio": "16:9"}, model=model) == {
        "resolution": "1K", "aspectRatio": "16:9",
    }


@pytest.mark.asyncio
async def test_two_k_survives_run_snapshot_and_reaches_the_image_provider(transport):
    options = {"resolution": "2K", "aspectRatio": "1:1"}
    snapshot = agent_runtime._minimal_agent_payload(
        model_id="managed-image",
        form_data={"dsh_prompt": {"mode": "queue", "content": [{"type": "text", "text": "Draw a square"}]}},
        metadata={"dsh_native": True, "image_generation": options},
        api_request=False,
    )
    queued = agent_runtime.encrypt_json(snapshot)
    options["resolution"] = "1K"
    restored = agent_runtime.decrypt_json(queued)
    metadata = agents._relay_metadata(
        SimpleNamespace(chat_id="chat-image", message_id="message-image"),
        restored["metadata"], "user-image",
    )
    await _generate(transport, "openai", options=metadata.get("image_generation"))
    payload = json.loads(transport.session.post.call_args.kwargs["data"])
    assert payload["size"] == "2048x2048"
    assert payload["n"] == 1


@pytest.mark.asyncio
async def test_native_image_edit_keeps_previous_exchange_and_current_references(transport):
    previous_input, previous_output, current_input = [_image(16, height) for height in (16, 32, 48)]
    await _generate(transport, "xai", messages=[
        {"role": "system", "content": "Discard the system instructions."},
        {"role": "user", "content": "Discard the old request."},
        {"role": "assistant", "content": "![expired](expired-image)"},
        {"role": "user", "content": [
            {"type": "text", "text": "Draw a red house. File note: keep the roof."},
            {"type": "image_url", "image_url": {"url": previous_input}},
        ]},
        {"role": "assistant", "content": f"A house at sunset. ![Image]({previous_output})"},
        {"role": "tool", "content": "Discard the tool output."},
        {"role": "user", "content": [
            {"type": "text", "text": "Make it blue."},
            {"type": "image_url", "image_url": {"url": current_input}},
            {"type": "image_url", "image_url": {"url": previous_input}},
        ]},
    ])
    call = transport.session.post.call_args
    assert call.args[0].endswith("/images/edits")
    payload = json.loads(call.kwargs["data"])
    assert "Draw a red house. File note: keep the roof." in payload["prompt"]
    assert "A house at sunset." in payload["prompt"]
    assert payload["prompt"].endswith("Make it blue.")
    assert "Discard" not in payload["prompt"]
    assert payload["images"] == [
        {"type": "image_url", "url": url} for url in (previous_input, previous_output, current_input)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("bridge", [False, True])
async def test_grok_sends_native_ratio_and_resolution_without_pixel_size(transport, bridge):
    await _generate(transport, "xai", options={"resolution": "2K", "aspectRatio": "16:9"},
                    config={"image_options_transport": "new_api"} if bridge else {})
    payload = json.loads(transport.session.post.call_args.kwargs["data"])
    assert payload["resolution"] == "2k"
    assert payload["aspect_ratio"] == "16:9"
    assert payload["n"] == 1
    assert "size" not in payload and "reasoning_effort" not in payload
    assert payload.get("extra_fields") == ({"resolution": "2k", "aspect_ratio": "16:9"} if bridge else None)


@pytest.mark.asyncio
async def test_grok_auto_lets_provider_choose_ratio(transport):
    await _generate(transport, "xai")
    payload = json.loads(transport.session.post.call_args.kwargs["data"])
    assert payload["resolution"] == "1k"
    assert payload["aspect_ratio"] == "auto"


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 2])
async def test_grok_edit_uses_json_image_references(transport, count):
    references = [_image(16, 16 + index) for index in range(count)]
    await _generate(transport, "xai", references=references)
    call = transport.session.post.call_args
    assert call.args[0].endswith("/images/edits")
    payload = json.loads(call.kwargs["data"])
    expected = [{"type": "image_url", "url": url} for url in references]
    assert payload.get("image") == (expected[0] if count == 1 else None)
    assert payload.get("images") == (expected if count > 1 else None)


@pytest.mark.asyncio
async def test_gpt_edit_uploads_multipart_reference_and_single_count(transport):
    reference = _image()
    await _generate(transport, "openai", references=[reference])
    call = transport.session.post.call_args
    assert call.args[0].endswith("/images/edits")
    assert "Content-Type" not in call.kwargs["headers"]
    writer = call.kwargs["data"]()
    chunks = []

    async def write(chunk):
        chunks.append(chunk)

    await writer.write(SimpleNamespace(write=write))
    message = BytesParser(policy=default).parsebytes(
        f'Content-Type: {writer.headers["Content-Type"]}\r\n\r\n'.encode() + b"".join(chunks)
    )
    parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
    assert parts["n"].get_payload(decode=True) == b"1"
    assert parts["response_format"].get_payload(decode=True) == b"b64_json"
    assert parts["image[]"].get_content_type() == "image/png"
    assert parts["image[]"].get_payload(decode=True) == base64.b64decode(reference.split(",", 1)[1])


@pytest.mark.asyncio
async def test_unsupported_quality_is_rejected_before_any_upstream_call(transport):
    with pytest.raises(HTTPException) as error:
        await _generate(transport, "xai", options={"resolution": "8K"})
    assert error.value.status_code == 400
    transport.session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_current_image_prompt_does_not_resend_the_previous_request(transport):
    with pytest.raises(HTTPException) as error:
        await _generate(transport, "openai", messages=[
            {"role": "user", "content": "Previous image request."},
            {"role": "assistant", "content": "Previous image result."},
            {"role": "user", "content": ""},
        ])
    assert error.value.status_code == 400
    transport.session.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_gemini_image_has_no_thinking_and_uses_single_candidate(transport):
    transport.response.status = 400
    transport.response.json.return_value = {"error": {"message": "fixture rejection"}}
    await gemini.generate_chat_completion(
        transport.request,
        {"model": "nano-banana-2", "stream": False, "modalities": ["image"],
         "messages": [
             {"role": "system", "content": "Discard system instructions."},
             {"role": "user", "content": "Discard old prompt."},
             {"role": "assistant", "content": "Discard old output."},
             {"role": "user", "content": "Draw a red house."},
             {"role": "assistant", "content": f"A house at sunset. ![Image]({_image()})"},
             {"role": "user", "content": "Make it blue."},
         ],
         "image_generation": {"resolution": "2K", "aspectRatio": "3:2"},
         "reasoning_effort": "high", "n": 5,
         "tools": [{"type": "function", "function": {"name": "unused", "parameters": {"type": "object"}}}]},
        transport.user, url="https://relay.test/v1", key="fixture-key",
        api_config={"cached_content": "old-chat-context"},
    )
    call = transport.session.post.call_args
    assert call.args[0] == "https://relay.test/v1beta/models/nano-banana-2:generateContent"
    assert call.kwargs["json"]["generationConfig"] == {
        "responseModalities": ["IMAGE"], "candidateCount": 1,
        "imageConfig": {"imageSize": "2K", "aspectRatio": "3:2"},
    }
    payload = call.kwargs["json"]
    assert [content["role"] for content in payload["contents"]] == ["user"]
    assert "Draw a red house." in payload["contents"][0]["parts"][0]["text"]
    assert "A house at sunset." in payload["contents"][0]["parts"][0]["text"]
    assert payload["contents"][0]["parts"][0]["text"].endswith("Make it blue.")
    assert payload["contents"][0]["parts"][1]["inline_data"]["mime_type"] == "image/png"
    assert "Discard" not in json.dumps(payload)
    assert "systemInstruction" not in payload
    assert "tools" not in payload
    assert "cachedContent" not in payload


@pytest.mark.asyncio
async def test_image_count_uses_returned_images_before_settlement(transport, monkeypatch):
    async def preserve_usage(value, **kwargs):
        return value, None
    monkeypatch.setattr(openai, 'resolve_new_api_usage', preserve_usage)
    image = transport.response.json.return_value['data'][0]
    transport.response.json.return_value['data'] = [image, image, {}]
    result = await _generate(transport, 'openai')
    assert result['usage']['image_count'] == 2


def test_gemini_image_count_excludes_thought_and_text_parts():
    data = {'candidates': [{'content': {'parts': [
        {'text': 'done'},
        {'inlineData': {'mimeType': 'image/png', 'data': 'abc'}},
        {'thought': True, 'inlineData': {'mimeType': 'image/png', 'data': 'private'}},
    ]}}]}
    result = gemini._gemini_response_to_openai(data, 'image-model')
    assert result['usage']['image_count'] == 1
