import io
import os
from types import SimpleNamespace

os.environ.setdefault("ENABLE_DB_MIGRATIONS", "False")

from fastapi import UploadFile

from open_webui.routers.chats import _normalize_chat_payload
from open_webui.routers.files import _is_image_upload
from open_webui.utils.harness_runtime import (
    _harness_prompt_rpc_id,
    extract_harness_prompt,
)


def test_chat_payload_keeps_harness_files_and_drawing_images_only():
    workspace = {
        "type": "workspace_file",
        "path": "uploads/report.pdf",
        "name": "report.pdf",
    }
    image = {
        "type": "file",
        "id": "image-id",
        "content_type": "image/png",
    }
    legacy = [
        {"type": "doc", "id": "doc-id"},
        {"type": "collection", "id": "collection-id"},
        {"type": "file", "id": "pdf-id", "content_type": "application/pdf"},
    ]
    payload = {
        "files": [workspace, image, *legacy],
        "history": {
            "messages": {
                "user": {"role": "user", "files": [workspace, *legacy]},
                "assistant": {"role": "assistant", "files": legacy},
            }
        },
        "messages": [{"role": "user", "files": [image, *legacy]}],
    }

    normalized = _normalize_chat_payload(payload)

    assert normalized["files"] == [workspace, image]
    assert normalized["history"]["messages"]["user"]["files"] == [workspace]
    assert "files" not in normalized["history"]["messages"]["assistant"]
    assert normalized["messages"][0]["files"] == [image]
    assert normalized is not payload


def test_legacy_file_endpoint_is_reserved_for_images():
    image = UploadFile(
        io.BytesIO(b"image"),
        filename="image.png",
        headers={"content-type": "image/png"},
    )
    document = SimpleNamespace(content_type="application/pdf")

    assert _is_image_upload(image) is True
    assert _is_image_upload(document) is False


def test_dsh_chat_prompt_keeps_native_image_blocks_for_provider_adapter():
    prompt = extract_harness_prompt(
        {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "what is this?"},
                        {
                            "type": "image",
                            "mediaType": "image/png",
                            "data": "iVBORw0KGgo=",
                        },
                    ],
                }
            ]
        },
        {
            "api_request": False,
            "parent_message": {
                "role": "user",
                "content": [
                    {"type": "text", "text": "what is this?"},
                    {
                        "type": "image",
                        "mediaType": "image/png",
                        "data": "iVBORw0KGgo=",
                    },
                ],
            },
        },
    )

    assert prompt.text == "what is this?"
    assert len(prompt.images) == 1
    assert prompt.images[0].media_type == "image/png"
    assert prompt.content()[-1]["type"] == "image"


def test_native_dsh_prompt_keeps_block_order_mode_and_time_zone():
    content = [
        {
            "type": "image",
            "mediaType": "image/png",
            "data": "iVBORw0KGgo=",
            "name": "pixel.png",
        },
        {"type": "text", "text": "first"},
        {"type": "text", "text": " second"},
    ]

    prompt = extract_harness_prompt(
        {"dsh_prompt": {"mode": "steer", "content": content, "clientTimeZone": "UTC"}},
        {"api_request": False, "dsh_native": True},
    )

    assert prompt.text == "first second"
    assert prompt.content() == content
    assert prompt.rpc_payload("session-a", "request-a") == {
        "requestId": "request-a",
        "sessionId": "session-a",
        "mode": "steer",
        "content": content,
        "clientTimeZone": "UTC",
    }


def test_native_dsh_prompt_keeps_browser_rpc_identity_for_worker_retries():
    form_data = {
        "dsh_prompt": {
            "rpcId": "browser-rpc-42",
            "mode": "queue",
            "content": [{"type": "text", "text": "hello"}],
        }
    }

    assert (
        _harness_prompt_rpc_id("run-a", form_data, {"dsh_native": True})
        == "browser-rpc-42"
    )
    assert (
        _harness_prompt_rpc_id("run-a", form_data, {"dsh_native": False})
        == "agent-run:run-a:prompt"
    )
