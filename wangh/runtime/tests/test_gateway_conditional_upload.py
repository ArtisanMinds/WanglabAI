import asyncio
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient

from wangh.runtime import gateway


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2] / "open-terminal"))
    monkeypatch.delenv("OPEN_TERMINAL_API_KEY", raising=False)
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setenv("AGENT_WORKSPACE", str(root))
    return root


def test_real_gateway_two_conditional_updates_and_ai_conflict_preserve_same_file(workspace):
    from open_terminal.utils.fs import file_etag

    target = workspace / "report.xlsx"
    target.write_bytes(b"original")
    version = file_etag(target.stat())
    with TestClient(gateway.app) as client:
        for content in [b"first human edit\x00\xff", b"second human edit\xff\x00"]:
            response = client.post("/files/upload", params={"directory": str(workspace), "root": str(workspace)},
                headers={"If-Match": version}, files={"file": (target.name, content)})
            assert response.status_code == 200, response.text
            assert response.json()["path"] == str(target)
            assert response.headers["etag"] == response.json()["etag"] != version
            version = response.headers["etag"]
            assert target.read_bytes() == content
            assert version == file_etag(target.stat())
        target.write_bytes(b"AI changed original bytes")
        conflict = client.post("/files/upload", params={"directory": str(workspace), "root": str(workspace)},
            headers={"If-Match": version}, files={"file": (target.name, b"stale editor")})
        assert conflict.status_code == 412
        assert target.read_bytes() == b"AI changed original bytes"
        # An ordinary upload still creates a unique filename, as before.
        normal = client.post("/files/upload", params={"directory": str(workspace)},
            files={"file": (target.name, b"regular new upload")})
        assert normal.status_code == 200
        assert Path(normal.json()["path"]).name == "report (1).xlsx"
        assert target.read_bytes() == b"AI changed original bytes"


def test_gateway_rechecks_after_read_and_confines_selected_scope(workspace, tmp_path):
    from open_terminal.utils.fs import file_etag

    target = workspace / "report.docx"
    target.write_bytes(b"original")
    version = file_etag(target.stat())

    class ChangedUpload(UploadFile):
        async def read(self, size=-1):
            result = await super().read(size)
            target.write_bytes(b"AI during upload")
            return result

    with pytest.raises(HTTPException) as raised:
        asyncio.run(gateway._store_upload(str(workspace), ChangedUpload(filename=target.name, file=BytesIO(b"human")),
            if_match=version, root=str(workspace)))
    assert raised.value.status_code == 412
    assert target.read_bytes() == b"AI during upload"
    other = workspace / "other"
    other.mkdir()
    with TestClient(gateway.app) as client:
        refused = client.post("/files/upload", params={"directory": str(workspace), "root": str(other)},
            headers={"If-Match": "*"}, files={"file": (target.name, b"forbidden")})
        assert refused.status_code == 403
    assert target.read_bytes() == b"AI during upload"
    assert list(workspace.glob(".upload-*")) == []
