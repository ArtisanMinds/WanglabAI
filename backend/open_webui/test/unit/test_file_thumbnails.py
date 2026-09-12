from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from PIL import Image

from open_webui.routers import files


def test_thumbnail_is_small_authorized_and_requires_an_existing_original(monkeypatch, tmp_path):
    original = tmp_path / "image.png"
    Image.new("RGB", (400, 200), "red").save(original)
    record = SimpleNamespace(id="image", user_id="alice", path=str(original))
    monkeypatch.setattr(files.Files, "get_file_by_id", lambda *args, **kwargs: record)
    monkeypatch.setattr(files, "Storage", SimpleNamespace(get_file=lambda path: path))
    monkeypatch.setattr(files, "has_access_to_file", lambda *args, **kwargs: False)
    alice = SimpleNamespace(id="alice", role="user")
    response = files.get_file_thumbnail_by_id("image", alice, None)
    with Image.open(BytesIO(response.body)) as preview:
        assert preview.size == (64, 32)
        assert preview.format == "WEBP"
    assert response.headers["cache-control"] == "private, max-age=3600"
    enlarged = files.get_file_thumbnail_by_id("image", alice, None, size=320)
    with Image.open(BytesIO(enlarged.body)) as preview:
        assert preview.size == (320, 160)
    with pytest.raises(HTTPException) as refused:
        files.get_file_thumbnail_by_id("image", SimpleNamespace(id="bob", role="user"), None)
    assert refused.value.status_code == 404
    with pytest.raises(HTTPException) as refused_preview:
        files.get_file_thumbnail_by_id("image", SimpleNamespace(id="bob", role="user"), None, size=320)
    assert refused_preview.value.status_code == 404
    Image.new("RGB", (200, 400), "blue").save(original)
    changed = files.get_file_thumbnail_by_id("image", alice, None)
    assert changed.body != response.body
    original.unlink()
    with pytest.raises(HTTPException) as missing:
        files.get_file_thumbnail_by_id("image", alice, None)
    assert missing.value.status_code == 404


def test_thumbnail_rejects_non_images(monkeypatch, tmp_path):
    original = tmp_path / "document.txt"
    original.write_text("not an image")
    monkeypatch.setattr(files.Files, "get_file_by_id", lambda *args, **kwargs: SimpleNamespace(user_id="alice", path=str(original)))
    monkeypatch.setattr(files, "Storage", SimpleNamespace(get_file=lambda path: path))
    with pytest.raises(HTTPException) as error:
        files.get_file_thumbnail_by_id("document", SimpleNamespace(id="alice", role="user"), None)
    assert error.value.status_code == 415
