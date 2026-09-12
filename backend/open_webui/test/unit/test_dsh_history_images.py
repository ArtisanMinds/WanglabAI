import asyncio
import base64
import copy
import io
import struct
import zlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from PIL import Image

from open_webui.models.chats import ChatModel
from open_webui.models.files import FileModel
from open_webui.routers import agent_runtime, dsh_history as history


@pytest.fixture
def oversized_png():
    buffer = io.BytesIO()
    Image.new("RGB", (1, 1)).save(buffer, format="PNG")
    encoded = bytearray(buffer.getvalue())
    # Keep the fixture small; only the image header is read during migration.
    encoded[16:24] = struct.pack(">II", 20_000, 14_000)
    encoded[29:33] = struct.pack(">I", zlib.crc32(encoded[12:29]))
    content = bytes(encoded)
    with pytest.raises(Image.DecompressionBombError):
        Image.open(io.BytesIO(content))
    return content


def chat_with_image(url):
    return ChatModel(
        id="historical-chat", user_id="owner", title="Retained conversation",
        created_at=100, updated_at=200,
        chat={"messages": [
            {"id": "prompt", "role": "user", "content": "Read this image", "files": [
                {"type": "image", "url": url, "name": "scan.png"},
            ]},
            {"id": "answer", "role": "assistant", "content": "Retained answer", "done": True},
        ]},
    )


def file_record(path):
    return FileModel(
        id="scan", user_id="owner", filename="scan.png", path=str(path),
        meta={"content_type": "image/jpeg", "size": path.stat().st_size},
        created_at=100, updated_at=100,
    )


def test_oversized_original_keeps_file_preview_and_complete_chat(monkeypatch, tmp_path, oversized_png):
    path = tmp_path / "scan.png"
    path.write_bytes(oversized_png)
    file = file_record(path)
    source = chat_with_image("/api/v1/files/scan/content")
    original = copy.deepcopy(source.chat)
    limit = Image.MAX_IMAGE_PIXELS
    monkeypatch.setattr(history.Files, "get_files_by_ids", lambda _ids: [file])
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)
    monkeypatch.setattr(Image.Image, "load", Mock(side_effect=AssertionError("Must not decode pixels")))

    files, images = history._historical_assets(source, SimpleNamespace(id="owner", role="user"))
    events = history.history_events(source, "old-model", files=files, images=images)

    assert files == {"scan": file}
    assert images == {}
    assert events[1]["data"]["content"][0]["text"] == '@"/api/v1/files/scan/content/scan.png"\n'
    assert events[3]["data"]["message"]["content"] == [{"type": "text", "text": "Retained answer"}]
    assert events[-1]["data"]["reason"] == {"kind": "completed"}
    assert source.chat == original
    assert path.read_bytes() == oversized_png
    assert Image.MAX_IMAGE_PIXELS == limit


def test_oversized_inline_image_is_stored_with_detected_format(monkeypatch, tmp_path, oversized_png):
    source = chat_with_image("data:image/jpeg;base64," + base64.b64encode(oversized_png).decode())
    original = copy.deepcopy(source.chat)
    saved = {}
    uploads = []
    limit = Image.MAX_IMAGE_PIXELS

    def upload(stream, name, _headers):
        path = tmp_path / name
        content = stream.read()
        path.write_bytes(content)
        uploads.append(content)
        return content, str(path)

    def insert(user_id, form):
        file = FileModel(**form.model_dump(), user_id=user_id, created_at=100, updated_at=100)
        saved[file.id] = file
        return file

    monkeypatch.setattr(history.Files, "get_file_by_id_and_user_id", lambda file_id, _user: saved.get(file_id))
    monkeypatch.setattr(history.Files, "insert_new_file", insert)
    monkeypatch.setattr(history.Storage, "upload_file", upload)
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)
    monkeypatch.setattr(Image.Image, "load", Mock(side_effect=AssertionError("Must not decode pixels")))
    user = SimpleNamespace(id="owner", role="user")

    files, images = history._historical_assets(source, user)
    again, _ = history._historical_assets(source, user)
    events = history.history_events(source, "old-model", files=files, images=images)

    assert len(files) == 1
    file = next(iter(files.values()))
    assert file.meta["content_type"] == "image/png"
    assert file.path.endswith(".png")
    assert file.meta["data"]["chat_id"] == source.id
    assert uploads == [oversized_png]
    assert again == files
    assert images == {}
    assert source.chat == original
    assert "data:image/jpeg;base64," in events[1]["data"]["content"][1]["text"]
    assert Image.MAX_IMAGE_PIXELS == limit


def test_inline_mime_cannot_make_non_image_bytes_an_image(monkeypatch):
    upload = Mock()
    monkeypatch.setattr(history.Files, "get_file_by_id_and_user_id", lambda *_args: None)
    monkeypatch.setattr(history.Storage, "upload_file", upload)
    url = "data:image/png;base64," + base64.b64encode(b"<html>Not an image</html>").decode()

    with pytest.raises(HTTPException) as caught:
        history._persist_inline_image(chat_with_image(url), SimpleNamespace(id="owner"), "prompt", 0, url, "")

    assert caught.value.status_code == 415
    upload.assert_not_called()


@pytest.mark.parametrize("valid", [True, False])
def test_original_image_route_validates_bytes_without_pixel_decode(monkeypatch, tmp_path, oversized_png, valid):
    path = tmp_path / "scan.png"
    path.write_bytes(oversized_png if valid else b"<html>Not an image</html>")
    file = file_record(path)
    limit = Image.MAX_IMAGE_PIXELS
    monkeypatch.setattr(agent_runtime, "_runtime_auth", lambda **_kwargs: None)
    monkeypatch.setattr(history.Users, "get_user_by_id", lambda _id: SimpleNamespace(id="owner", role="user"))
    monkeypatch.setattr(history.Files, "get_file_by_id", lambda _id: file)
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)
    monkeypatch.setattr(Image.Image, "load", Mock(side_effect=AssertionError("Must not decode pixels")))

    if valid:
        response = asyncio.run(history.read_history_image("owner", "scan", authorization="runtime"))
        assert response.path == path
        assert response.media_type == "image/png"
        assert path.read_bytes() == oversized_png
    else:
        with pytest.raises(HTTPException) as caught:
            asyncio.run(history.read_history_image("owner", "scan", authorization="runtime"))
        assert caught.value.status_code == 415
    assert Image.MAX_IMAGE_PIXELS == limit


@pytest.mark.parametrize("image_format,media_type", [("PNG", "image/png"), ("MPO", "image/jpeg")])
def test_normal_original_still_becomes_a_native_image(monkeypatch, tmp_path, image_format, media_type):
    path = tmp_path / ("scan.jpg" if image_format == "MPO" else "scan.png")
    options = {"save_all": True, "append_images": [Image.new("RGB", (3, 2))]} if image_format == "MPO" else {}
    Image.new("RGB", (3, 2)).save(path, format=image_format, **options)
    original = path.read_bytes()
    file = file_record(path)
    monkeypatch.setattr(history.Files, "get_files_by_ids", lambda _ids: [file])
    monkeypatch.setattr(history.Storage, "get_file", lambda value: value)

    files, images = history._historical_assets(
        chat_with_image("/api/v1/files/scan/content"), SimpleNamespace(id="owner", role="user"),
    )

    assert files == {"scan": file}
    assert images["scan"]["width"] == 3
    assert images["scan"]["height"] == 2
    assert images["scan"]["mediaType"] == media_type
    assert path.read_bytes() == original
