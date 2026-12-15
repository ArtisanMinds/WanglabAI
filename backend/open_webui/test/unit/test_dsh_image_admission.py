"""Native HEIC/AVIF compatibility leaves reading policy and originals intact."""

import base64
import copy
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pillow_heif
import pytest
from PIL import Image

from open_webui.utils import dsh_image_admission as admission


def image_part(raw, mime="image/jpeg"):
    return {"type": "image", "mediaType": mime, "data": base64.b64encode(raw).decode(), "name": "original.jpg"}


def encoded(image, format):
    output = io.BytesIO()
    options = {"max_threads": 1, "speed": 10} if format == "AVIF" else {}
    if image.getexif():
        options["exif"] = image.getexif().tobytes()
    image.save(output, format=format, **options)
    return output.getvalue()


def heic_fixture():
    return (Path(__file__).parent / "fixtures" / "heic-input.heic").read_bytes()


@pytest.mark.parametrize("format,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp"), ("GIF", "image/gif")])
def test_supported_images_skip_raster_decoder_and_preserve_original_bytes(monkeypatch, format, mime):
    raw = encoded(Image.new("RGB", (80, 48), "navy"), format)
    content = [{"type": "text", "text": "fixture"}, image_part(raw, mime), {"type": "file", "receiptId": "owned-ref"}]
    decoder = Mock(side_effect=AssertionError("supported image must not be decoded"))
    monkeypatch.setattr(admission, "_compatible_png", decoder)
    assert admission.native_prompt_images_need_conversion(content) is False
    result = admission.normalize_native_prompt_images(content)
    assert all(after is before for after, before in zip(result, content))
    assert base64.b64decode(result[1]["data"]) == raw
    decoder.assert_not_called()


@pytest.mark.parametrize("mime", ["image/jpeg", "image/heic", "image/heif"])
def test_actual_heic_even_when_declared_jpeg_preserves_full_raster(mime):
    raw = heic_fixture()
    content = [image_part(raw, mime), {"type": "file", "receiptId": "original-file-receipt"}]
    original = copy.deepcopy(content)
    assert admission.native_prompt_images_need_conversion(content)
    result = admission.normalize_native_prompt_images(content)
    assert content == original
    assert result[1] is content[1]
    assert result[0]["mediaType"] == "image/png"
    assert result[0]["name"] == "original.jpg"
    converted = Image.open(io.BytesIO(base64.b64decode(result[0]["data"])))
    converted.load()
    assert converted.size == (1440, 960)
    assert converted.mode == "RGB"


def test_unsupported_container_copy_preserves_perceived_exif_orientation():
    image = Image.new("RGB", (80, 48), "navy")
    image.getexif()[274] = 6
    raw = encoded(image, "AVIF")
    assert Image.open(io.BytesIO(raw)).getexif()[274] == 6
    result = admission.normalize_native_prompt_images([image_part(raw)])
    converted = Image.open(io.BytesIO(base64.b64decode(result[0]["data"])))
    assert converted.size == (48, 80)
    assert converted.getexif().get(274, 1) == 1


def test_avif_with_wrong_jpeg_mime_uses_png_without_losing_transparency():
    image = Image.new("RGBA", (80, 48), (51, 85, 119, 31))
    raw = encoded(image, "AVIF")
    content = [image_part(raw)]
    assert admission.native_prompt_images_need_conversion(content)
    result = admission.normalize_native_prompt_images(content)
    converted = Image.open(io.BytesIO(base64.b64decode(result[0]["data"])))
    assert converted.size == image.size
    assert converted.mode == "RGBA"
    assert converted.getpixel((10, 10))[3] == 31
    assert base64.b64decode(content[0]["data"]) == raw


def test_corrupt_heic_returns_existing_invalid_reason_without_mutating_draft():
    # A real recognized HEIC header with a truncated body must fail locally.
    raw = heic_fixture()[:64]
    content = [image_part(raw)]
    original = copy.deepcopy(content)
    with pytest.raises(admission.NativeImageNormalizationError) as error:
        admission.normalize_native_prompt_images(content)
    assert error.value.reason == "INVALID_IMAGE"
    assert content == original


def test_expanded_png_obeys_existing_per_image_and_aggregate_byte_limits():
    raw = heic_fixture()
    part = image_part(raw)
    with pytest.raises(admission.NativeImageNormalizationError) as error:
        admission.normalize_native_prompt_images([part], max_image_bytes=1)
    assert error.value.reason == "IMAGE_TOO_LARGE"
    with pytest.raises(admission.NativeImageNormalizationError) as error:
        admission.normalize_native_prompt_images([part], max_prompt_image_bytes=1)
    assert error.value.reason == "IMAGES_TOO_LARGE"


@pytest.mark.parametrize("size,reason", [((8001, 8001), "IMAGE_TOO_MANY_PIXELS"), ((8193, 1), "IMAGE_DIMENSION_TOO_LARGE")])
def test_existing_native_intrinsic_limits_are_checked_before_decode(monkeypatch, size, reason):
    decoded = Mock(size=size)
    monkeypatch.setattr(pillow_heif, "open_heif", Mock(return_value=decoded))
    with pytest.raises(admission.NativeImageNormalizationError) as error:
        admission._compatible_png(b"fixture", "heic", 50 * 1024 * 1024)
    assert error.value.reason == reason
    decoded.to_pillow.assert_not_called()


def test_ftyp_brand_names_in_ordinary_bytes_do_not_invoke_converter():
    part = image_part(b"fixture contains heic avif but no BMFF header")
    assert admission.native_prompt_images_need_conversion([part]) is False


def test_convertible_mime_does_not_make_unrecognized_bytes_authoritative():
    part = image_part(b"not an HEIC file", "image/heic")
    with pytest.raises(admission.NativeImageNormalizationError) as error:
        admission.normalize_native_prompt_images([part])
    assert error.value.reason == "UNSUPPORTED_IMAGE_TYPE"


@pytest.mark.asyncio
@pytest.mark.parametrize("mime", ["image/jpeg", "image/heic"])
async def test_real_handoff_normalizes_only_wire_copy_before_active_forward(monkeypatch, mime):
    from open_webui.routers import dsh_web

    context = SimpleNamespace(chat_id="saved-chat", chat={}, session={"model_id": "nano"},
                              harness_session_id="session-a", workspace_root="/fixture/workspace")
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *_: True)
    monkeypatch.setattr(dsh_web, "ensure_sufficient_credit", Mock())
    monkeypatch.setattr(dsh_web, "_active_dsh_run_for_context", lambda *_: SimpleNamespace(id="run-a", model_id="nano", status="running"))
    monkeypatch.setattr(dsh_web.Agents, "current_turn_has_ended", Mock(return_value=False))
    forward = AsyncMock(return_value=dsh_web._rpc_ok("prompt-a", {"accepted": True}))
    monkeypatch.setattr(dsh_web, "_forward_active_dsh_prompt", forward)
    monkeypatch.setattr(dsh_web, "_commit_native_prompt_images", AsyncMock(side_effect=lambda _r, _u, _c, _s, content, **_kwargs: content))
    content = [image_part(heic_fixture(), mime)]
    original = copy.deepcopy(content)
    envelope = {"type": "client-request", "rpcId": "prompt-a", "method": "session.prompt", "payload": {
        "requestId": "prompt-a", "sessionId": "session-a", "mode": "queue", "content": content,
    }}
    response = await dsh_web._handoff_scoped_prompt(SimpleNamespace(), SimpleNamespace(id="user-a"), context, envelope)
    assert b'"accepted":true' in response.body
    forwarded = forward.call_args.args[3]["payload"]["content"][0]
    assert forwarded["mediaType"] == "image/png"
    assert Image.open(io.BytesIO(base64.b64decode(forwarded["data"]))).size == (1440, 960)
    assert content == original
    forward.assert_awaited_once()


@pytest.mark.asyncio
async def test_real_handoff_decode_failure_is_localizable_and_sends_no_bad_bytes(monkeypatch):
    from open_webui.routers import dsh_web

    context = SimpleNamespace(harness_session_id="session-a")
    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", True)
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *_: True)
    forward, prepare = AsyncMock(), Mock()
    monkeypatch.setattr(dsh_web, "_forward_active_dsh_prompt", forward)
    monkeypatch.setattr(dsh_web, "prepare_agent_run", prepare)
    content = [image_part(heic_fixture()[:64])]
    original = copy.deepcopy(content)
    response = await dsh_web._handoff_scoped_prompt(SimpleNamespace(), SimpleNamespace(id="user-a"), context, {
        "type": "client-request", "rpcId": "prompt-a", "method": "session.prompt", "payload": {
            "requestId": "prompt-a", "sessionId": "session-a", "mode": "queue", "content": content,
        },
    })
    assert b'"reason":"INVALID_IMAGE"' in response.body
    assert b'"code":"attachment-error"' in response.body
    assert content == original
    forward.assert_not_awaited()
    prepare.assert_not_called()


@pytest.mark.asyncio
async def test_runtime_disabled_never_decodes_heic(monkeypatch):
    from open_webui.routers import dsh_web

    monkeypatch.setattr(dsh_web, "ENABLE_AGENT_RUNTIME", False)
    monkeypatch.setattr(dsh_web, "_scoped_session_allowed", lambda *_: True)
    normalize = Mock(side_effect=AssertionError("disabled runtime must return before decoding"))
    monkeypatch.setattr(dsh_web, "normalize_native_prompt_images", normalize)
    response = await dsh_web._handoff_scoped_prompt(SimpleNamespace(), SimpleNamespace(id="user-a"), SimpleNamespace(), {
        "type": "client-request", "rpcId": "prompt-a", "method": "session.prompt", "payload": {
            "requestId": "prompt-a", "sessionId": "session-a", "mode": "queue", "content": [image_part(heic_fixture())],
        },
    })
    assert b"Agent runtime is unavailable" in response.body
    normalize.assert_not_called()
