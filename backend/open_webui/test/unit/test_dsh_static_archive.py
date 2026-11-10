import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from open_webui.utils import dsh_static_archive as archive


URL = "/plugins/@deepseek-ai/example/client.lazy.js?rev=old"
BODY = b"define('old-factory', () => 'old bytes');\n"


def request(url=URL, method="GET", raw_path=None):
    path, _, query = url.partition("?")
    scope = {"type": "http", "method": method, "path": "/bff" + path,
             "headers": [], "scheme": "http", "server": ("test", 80),
             "query_string": query.encode("ascii")}
    scope["raw_path"] = raw_path if raw_path is not None else scope["path"].encode()
    return Request(scope)


@pytest.fixture
def retained(tmp_path, monkeypatch):
    digest = hashlib.sha256(BODY).hexdigest()
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / digest).write_bytes(BODY)
    (tmp_path / "manifest.json").write_text(json.dumps({"version": 1, "resources": {
        URL: {"sha256": digest, "size": len(BODY), "content_type": "text/javascript"},
        "/plugins/??example/client.js&rev=old": {
            "sha256": digest, "size": len(BODY), "content_type": "text/javascript"},
    }}))
    monkeypatch.setenv("DSH_STATIC_ARCHIVE_DIR", str(tmp_path))
    archive._manifests.clear()
    archive._load_manifest.cache_clear()
    archive._verified_body.cache_clear()
    reader = archive._verified_body
    yield tmp_path
    archive._manifests.clear()
    archive._load_manifest.cache_clear()
    reader.cache_clear()


@pytest.mark.asyncio
async def test_retained_get_head_and_startup_combo_keep_verified_bytes(retained):
    for url in (URL, "/plugins/??example/client.js&rev=old"):
        wire_path = url.split("?", 1)[0].lstrip("/")
        response = await archive.archived_static_response(request(url), wire_path)
        head = await archive.archived_static_response(request(url, "HEAD"), wire_path)
        assert response.body == BODY
        assert head.body == b""
        assert head.headers == response.headers
        assert response.headers["content-length"] == str(len(BODY))
        assert response.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert hashlib.sha256(response.body).hexdigest() in response.headers["etag"]


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    URL.replace("rev=old", "rev=new"), URL + "&unused=true",
    URL.replace("rev=old", "%72ev=old"), URL.replace("rev=old", "rev=%6Fld"),
    URL.replace("?rev=old", ""), URL.replace("?rev=old", "?unused=true&rev=old"),
])
async def test_retention_does_not_normalize_or_drop_raw_query(retained, url):
    assert await archive.archived_static_response(request(url), url.split("?", 1)[0]) is None


@pytest.mark.asyncio
async def test_retention_does_not_normalize_escaped_path_or_serve_other_methods(retained):
    wire = URL.split("?", 1)[0]
    escaped = request(raw_path=b"/bff/plugins/%40deepseek-ai/example/client.lazy.js")
    assert await archive.archived_static_response(escaped, wire) is None
    assert await archive.archived_static_response(request(method="POST"), wire) is None


@pytest.mark.asyncio
async def test_corrupted_retained_bytes_never_fall_back_to_a_new_factory(retained):
    blob = next((retained / "blobs").iterdir())
    blob.write_bytes(b"different bytes")
    with pytest.raises(HTTPException) as error:
        await archive.archived_static_response(request(), URL.split("?", 1)[0])
    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_new_revision_miss_does_not_read_any_blob(retained, monkeypatch):
    read = AsyncMock(side_effect=AssertionError("A new page must not read old blobs"))
    monkeypatch.setattr(archive, "_verified_body", read)
    assert await archive.archived_static_response(request(URL.replace("rev=old", "rev=new")), URL.split("?", 1)[0]) is None
    read.assert_not_called()


def test_existing_route_authentication_precedes_archive(retained, monkeypatch):
    from open_webui.routers import dsh_web

    app = FastAPI()
    app.include_router(dsh_web.router, prefix=dsh_web.DSH_WEB_BASE_PATH)
    owner = SimpleNamespace(id="owner")
    proxy = AsyncMock(side_effect=AssertionError("A retained hit must not use the new worker"))
    monkeypatch.setattr(dsh_web, "_resolve_target", proxy)

    def unauthorized():
        raise HTTPException(401, "Authentication required")

    app.dependency_overrides[dsh_web.get_verified_user] = unauthorized
    with TestClient(app) as client:
        path = dsh_web.DSH_STATIC_BASE_PATH + URL
        assert client.get(path).status_code == 401
        app.dependency_overrides[dsh_web.get_verified_user] = lambda: owner
        response = client.get(path)
        assert response.status_code == 200 and response.content == BODY
        proxy.assert_not_called()



@pytest.mark.asyncio
async def test_new_revision_miss_reaches_existing_upstream_with_query_intact(retained, monkeypatch):
    from open_webui.routers import dsh_web

    async def current(request):
        assert request.query_string == "rev=new&extra=1"
        return web.Response(body=b"current factory", content_type="text/javascript")

    app = web.Application()
    app.router.add_get(URL.split("?", 1)[0], current)
    async with TestServer(app) as server, dsh_web._new_proxy_session() as session:
        monkeypatch.setattr(dsh_web, "_get_proxy_session", AsyncMock(return_value=session))
        target = dsh_web.DshProxyTarget(base_url=str(server.make_url("/")).rstrip("/"),
            headers={}, connection={}, policy_id="test", context_id="test", direct=False)
        resolve = AsyncMock(return_value=target)
        monkeypatch.setattr(dsh_web, "_resolve_target", resolve)
        url = URL.replace("rev=old", "rev=new&extra=1")
        response = await dsh_web._proxy_http(request(url), url.split("?", 1)[0], SimpleNamespace(id="owner"))
        assert response.status_code == 200
        assert b"".join([chunk async for chunk in response.body_iterator]) == b"current factory"
        await response.background()
        resolve.assert_awaited_once()
