import base64
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from open_webui.routers import models, users
from open_webui.utils.auth import get_verified_user


@pytest.fixture
def image_client(monkeypatch, tmp_path):
    for name in ("user.png", "favicon.png"):
        (tmp_path / name).write_bytes(b"default-image")
    monkeypatch.setattr(users, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(models, "STATIC_DIR", tmp_path)
    app = FastAPI()
    app.include_router(users.router, prefix="/users")
    app.include_router(models.router, prefix="/models")
    app.state.config = SimpleNamespace(MODEL_GROUPS=[])
    with TestClient(app) as client:
        yield app, client


def _set_image(monkeypatch, app, image_url):
    monkeypatch.setattr(users.Users, "get_user_by_id", Mock(return_value=SimpleNamespace(profile_image_url=image_url)))
    monkeypatch.setattr(models.Models, "get_model_by_id", Mock(return_value=SimpleNamespace(
        meta=SimpleNamespace(profile_image_url=image_url), updated_at=123,
    )))
    app.state.config.MODEL_GROUPS = [{"name": "Custom", "icon_url": image_url}]


@pytest.mark.parametrize("path", [
    "/users/person/profile/image", "/models/model/profile/image?id=model", "/models/group/profile/image?name=Custom",
])
def test_large_profile_image_keeps_bytes_headers_and_authentication(image_client, monkeypatch, path):
    app, client = image_client
    # Newlines made BytesIO iterate these already-decoded bytes in tiny chunks.
    original = b"\x89PNG\r\n\x1a\n" + b"image-bytes\n" * 100_000
    _set_image(monkeypatch, app, "data:image/png;base64," + base64.b64encode(original).decode())
    assert client.get(path).status_code == 401
    app.dependency_overrides[get_verified_user] = lambda: SimpleNamespace(id="viewer", role="user")

    response = client.get(path)

    assert response.status_code == 200
    assert response.content == original
    assert response.headers["content-length"] == str(len(original))
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"] == "inline"
    assert response.headers["x-content-type-options"] == "nosniff"
    if "/model/profile" in path:
        assert response.headers["etag"] == '"123"'
        assert response.headers["cache-control"] == models._PROFILE_IMAGE_CACHE_CONTROL
    elif "/group/" in path:
        assert response.headers["cache-control"] == "private, no-cache"


@pytest.mark.parametrize("image_url", [
    "data:image/svg+xml;base64," + base64.b64encode(b"<svg><script/></svg>").decode(),
    "data:image/png;base64,malformed",
])
@pytest.mark.parametrize("path", ["/users/person/profile/image", "/models/model/profile/image?id=model"])
def test_profile_image_keeps_safe_fallback_for_unsupported_or_invalid_data(image_client, monkeypatch, image_url, path):
    app, client = image_client
    _set_image(monkeypatch, app, image_url)
    app.dependency_overrides[get_verified_user] = lambda: SimpleNamespace(id="viewer", role="user")

    response = client.get(path)

    assert response.status_code == 200
    assert response.content == b"default-image"
