import errno
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import unquote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.internal import db as database
from open_webui.models.files import File
from open_webui.routers import files
from open_webui.storage import provider


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'files.db'}")
    File.__table__.create(engine)
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(database, "DATABASE_ENABLE_SESSION_SHARING", True)
    monkeypatch.setattr(provider, "UPLOAD_DIR", str(upload_dir))
    monkeypatch.setattr(files, "Storage", provider.LocalStorageProvider())
    user = SimpleNamespace(id="alice", name="Alice", email="alice@example.org", role="user")

    def session():
        with Session(engine) as db:
            yield db

    app = FastAPI()
    app.include_router(files.router, prefix="/files")
    app.dependency_overrides[files.get_session] = session
    app.dependency_overrides[files.get_verified_user] = lambda: user
    with TestClient(app) as client:
        yield client, upload_dir
    engine.dispose()


@pytest.mark.parametrize(
    ("filename", "storage_suffix"),
    [("病理.png", "_病理.png"), ("病" * 83 + ".png", ".png"), ("scan." + "病" * 90, "")],
)
def test_image_upload_keeps_display_name_and_download_bytes(uploads, filename, storage_suffix):
    client, upload_dir = uploads
    image = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(image, format="PNG")
    contents = image.getvalue()

    response = client.post(
        "/files/", files={"file": (filename, contents, "image/png")},
        data={"metadata": '{"source":"composer"}'},
    )
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["filename"] == filename
    assert record["meta"] == {
        "name": filename, "content_type": "image/png", "size": len(contents),
        "data": {"source": "composer"},
    }
    assert list(upload_dir.iterdir()) == [upload_dir / (record["id"] + storage_suffix)]

    original = client.get(f"/files/{record['id']}/content?attachment=true")
    assert original.status_code == 200
    assert original.content == contents
    assert original.headers["content-type"] == "image/png"
    assert unquote(original.headers["content-disposition"]) == f"attachment; filename*=UTF-8''{filename}"
    assert client.get(f"/files/{record['id']}/thumbnail").status_code == 200


def test_image_upload_does_not_retry_other_storage_errors(uploads, monkeypatch):
    client, upload_dir = uploads
    upload = Mock(side_effect=OSError(errno.ENOSPC, "No space left on device"))
    monkeypatch.setattr(files.Storage, "upload_file", upload)

    response = client.post("/files/", files={"file": ("scan.png", b"image", "image/png")})

    assert response.status_code == 400
    upload.assert_called_once()
    assert list(upload_dir.iterdir()) == []
