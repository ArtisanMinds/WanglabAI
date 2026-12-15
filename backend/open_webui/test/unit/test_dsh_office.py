import asyncio
import hashlib
import hmac
import io
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit

import httpx
import jwt
import pytest
import aiohttp
from aiohttp import web
from fastapi import FastAPI, HTTPException

from open_webui.routers import dsh_office


class Redis:
    def __init__(self):
        self.values = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, **kwargs):
        self.values[key] = value
        return True


@pytest.fixture
def office(monkeypatch):
    for key, value in {
        "DOCUMENT_SERVER_URL": "http://docs", "PUBLIC_URL": "/onlyoffice",
        "CALLBACK_BASE_URL": "http://webui:8080", "JWT_SECRET": "office-test-secret-for-integration-at-least-32-bytes/",
    }.items():
        monkeypatch.setenv("ONLYOFFICE_" + key, value)
    app = FastAPI()
    app.include_router(dsh_office.router, prefix="/api/v1/wanglab/dsh")
    app.state.redis = Redis()
    user = SimpleNamespace(id="owner", name="Fixture owner", role="user")
    app.dependency_overrides[dsh_office.get_verified_user] = lambda: user
    context = SimpleNamespace(harness_session_id="native", chat_id="chat", workspace_root="/workspace")
    scope = SimpleNamespace(root="/workspace", project_id=None)
    state = SimpleNamespace(content=b"original docx bytes", version='"v1"', history=False,
                            permission="workspace-write", uploads=[], outputs={}, locks={}, context=context)

    async def resolve(request, context, user, scope, path):
        if not path.startswith("/workspace/") or ".." in path.split("/"):
            return None
        return SimpleNamespace(path=path, relative=path.removeprefix("/workspace/"),
                               scope=SimpleNamespace(root="/workspace", project_id=None), history=state.history)

    async def download(*args, **kwargs):
        return SimpleNamespace(status=200, headers={"etag": state.version, "content-length": str(len(state.content))},
                               release=Mock(), data=state.content)

    async def upload(request, user, context):
        async with request.form(max_files=1, max_fields=0) as data:
            file = data["file"]
            content = await file.read()
            state.uploads.append({"name": file.filename, "directory": request.query_params["directory"],
                                  "etag": request.headers["if-match"], "content": content,
                                  "authorization": request.headers.get("authorization")})
            state.upload_content_disposition = file.headers["content-disposition"]
        if request.headers["if-match"] != state.version:
            raise HTTPException(412, "File changed")
        state.content = content
        state.version = '"' + hashlib.sha256(content).hexdigest() + '"'
        return {"etag": state.version}

    @asynccontextmanager
    async def lock(redis, key):
        async with state.locks.setdefault(key, asyncio.Lock()):
            yield

    dsh = SimpleNamespace(
        _resolve_scoped_surface_context=AsyncMock(side_effect=lambda *a: state.context),
        _current_draft_workspace_context=AsyncMock(side_effect=lambda user, context: context),
        _current_folder_file_scope=AsyncMock(return_value=scope),
        _resolved_folder_resource_path=AsyncMock(side_effect=resolve),
        _scoped_session_allowed=lambda ctx, sid: sid in {"native", "child"},
        _terminal_sandbox_mode=AsyncMock(side_effect=lambda *a: state.permission),
        _open_scoped_workspace_download=AsyncMock(side_effect=download),
        _upload_dsh_workspace_file=AsyncMock(side_effect=upload),
        _terminal_distributed_lock=lock,
        _WorkspaceDownloadResponse=lambda upstream, name: dsh_office.Response(upstream.data),
        PRIVATE_WORKSPACE_DIRECTORIES={".wangh", ".cache"},
    )
    monkeypatch.setattr(dsh_office, "_dsh", lambda: dsh)
    monkeypatch.setattr(dsh_office.Users, "get_user_by_id", lambda uid: user if uid == "owner" else None)

    async def saved_file(url):
        data = state.outputs[url]
        return io.BytesIO(data), len(data)

    fetch = AsyncMock(side_effect=saved_file)
    monkeypatch.setattr(dsh_office, "_download_save", fetch)
    return SimpleNamespace(app=app, user=user, state=state, dsh=dsh, fetch=fetch,
                           base="/api/v1/wanglab/dsh/chats/chat/_wangh/workspace/office")


async def config(client, office, **patch):
    response = await client.post(office.base + "/config", json={"path": "/workspace/演示.docx", **patch})
    assert response.status_code == 200, response.text
    return response.json()


def callback(config, status, url="http://docs/cache/files/document/output.docx", **extra):
    body = {"key": config["config"]["document"]["key"], "status": status, **extra}
    if status in {2, 6}:
        body["url"] = url
    token = jwt.encode({"payload": body}, "office-test-secret-for-integration-at-least-32-bytes/", algorithm="HS256")
    return body, {"authorization": "Bearer " + token}


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["zh", "en"])
async def test_config_uses_existing_scope_version_and_service_specific_capabilities(office, language):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office, sessionId="child", language=language)
        value = result["config"]
        assert result["documentServerUrl"] == "/onlyoffice"
        assert result["version"] == '"v1"'
        signed = jwt.decode(value["token"], "office-test-secret-for-integration-at-least-32-bytes/", algorithms=["HS256"])
        assert signed["document"] == value["document"]
        assert signed["editorConfig"]["lang"] == value["editorConfig"]["lang"] == language
        assert value["documentType"] == "word"
        assert value["editorConfig"]["customization"]["forcesave"] is True
        assert value["document"]["url"].startswith("http://webui:8080" + office.base + "/file/")
        assert "office-test-secret" not in json.dumps(result)
        file_url = urlsplit(value["document"]["url"])
        opened = await client.get(file_url.path + "?" + file_url.query)
        assert opened.content == b"original docx bytes"
        cap = file_url.query
        denied = await client.post(office.base + "/callback/" + value["document"]["key"] + "?" + cap,
                                   json={"status": 2})
        assert denied.status_code == 403
        office.state.version = '"external"'
        assert (await client.get(file_url.path + "?" + file_url.query)).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix,zoom", [("doc", -2), ("docx", -2), ("ppt", -1), ("pptx", -1)])
async def test_config_uses_native_single_user_controls_and_fit_modes(office, suffix, zoom):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        value = (await config(client, office, path=f"/workspace/document.{suffix}"))["config"]
        editor = value["editorConfig"]
        assert value["document"]["fileType"] == suffix
        assert value["documentType"] == ("word" if zoom == -2 else "slide")
        assert editor["customization"]["zoom"] == zoom
        assert editor["customization"]["layout"]["toolbar"]["collaboration"] is False
        for option in ("plugins", "macros", "comments", "help", "feedback"):
            assert editor["customization"][option] is False
        assert editor["customization"]["autosave"] is True
        assert editor["customization"]["forcesave"] is True
        assert editor["coEditing"] == {"mode": "fast", "change": False}
        assert value["document"]["permissions"] == {
            "edit": True, "download": True, "print": False,
            "comment": False, "review": False, "chat": False,
        }
        signed = jwt.decode(value["token"], "office-test-secret-for-integration-at-least-32-bytes/", algorithms=["HS256"])
        assert signed["editorConfig"] == editor


@pytest.mark.asyncio
@pytest.mark.parametrize("patch,history,permission", [({"mode": "view"}, False, "workspace-write"),
    ({}, True, "workspace-write"), ({}, False, "read-only")])
async def test_view_history_and_read_only_permissions_never_allow_callback_save(office, patch, history, permission):
    office.state.history, office.state.permission = history, permission
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office, **patch)
        assert result["config"]["editorConfig"]["mode"] == "view"
        body, headers = callback(result, 6)
        response = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
        assert response.status_code == 403
        assert office.state.uploads == []


@pytest.mark.asyncio
async def test_force_saves_and_final_close_reuse_latest_etag_and_duplicate_callback_is_idempotent(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        expected = '"v1"'
        for index, status in enumerate([6, 6, 2]):
            url = f"http://docs/cache/files/{index}/output.docx"
            output = f"saved docx {index}".encode()
            office.state.outputs[url] = output
            body, headers = callback(result, status, url)
            response = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
            assert response.json() == {"error": 0}
            assert office.state.uploads[-1] == {"name": "演示.docx", "directory": "/workspace", "etag": expected,
                                               "content": output, "authorization": None}
            assert office.state.upload_content_disposition == 'form-data; name="file"; filename="演示.docx"'.encode().decode("latin-1")
            expected = office.state.version
            replay = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
            assert replay.json() == {"error": 0}
            assert len(office.state.uploads) == index + 1
            observed = (await client.get(result["statusUrl"])).json()
            assert observed["version"] == observed["currentVersion"] == expected
            assert observed["status"] == ("saved" if status == 6 else "closed")


@pytest.mark.asyncio
async def test_callback_preserves_quotes_and_rejects_multipart_header_breaks(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        for filename, saved in [('方案 "摘要".pptx', True), ("notes\r\ninvalid.pptx", False)]:
            result = await config(client, office, path=f"/workspace/{filename}")
            url = "http://docs/cache/files/document/output.pptx"
            office.state.outputs[url] = b"saved presentation"
            body, headers = callback(result, 6, url)
            response = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
            assert response.json() == {"error": 0 if saved else 1}
        assert [upload["name"] for upload in office.state.uploads] == ['方案 "摘要".pptx']


@pytest.mark.asyncio
@pytest.mark.parametrize("poll_first", [True, False])
async def test_ai_modification_is_preserved_and_conflict_is_visible_without_advancing_editor_version(office, poll_first):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        office.state.content, office.state.version = b"AI writes newer original", '"ai-version"'
        if poll_first:
            assert (await client.get(result["statusUrl"])).json()["status"] == "conflict"
        url = "http://docs/cache/files/editor/output.docx"
        office.state.outputs[url] = b"stale editor bytes"
        body, headers = callback(result, 6, url)
        assert (await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)).json() == {"error": 1}
        assert office.state.content == b"AI writes newer original"
        observed = (await client.get(result["statusUrl"])).json()
        assert observed["status"] == "conflict"
        assert observed["version"] == '"v1"'
        assert observed["currentVersion"] == '"ai-version"'
        assert "did not overwrite" in observed["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://evil/cache/files/doc", "http://docs@evil/cache/files/doc",
    "http://docs:999/cache/files/doc", "http://docs/internal", "file:///etc/passwd", "http://docs/cache/files/doc#fragment"])
async def test_callback_output_url_cannot_escape_configured_document_service(office, url):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        body, headers = callback(result, 6, url)
        response = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
        assert response.status_code == 400
        office.fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_signed_callback_cannot_be_tampered_rebound_or_used_by_another_user(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        body, headers = callback(result, 6)
        url = result["config"]["editorConfig"]["callbackUrl"]
        assert (await client.post(url, json=body)).status_code == 403
        assert (await client.post(url, json={**body, "url": "http://docs/cache/files/other"}, headers=headers)).status_code == 403
        assert (await client.post(url.replace("/chats/chat/", "/chats/other/"), json=body, headers=headers)).status_code == 403
        office.user.id = "another-user"
        assert (await client.get(result["statusUrl"])).status_code == 404
        office.user.id = "owner"
        office.state.context = SimpleNamespace(harness_session_id="replacement", chat_id="chat", workspace_root="/workspace")
        assert (await client.get(result["statusUrl"])).status_code == 409


@pytest.mark.asyncio
async def test_invalid_session_path_type_and_unconfigured_editor_do_not_open_any_file(office, monkeypatch):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        for patch, code in [({"sessionId": "other-session"}, 403), ({"path": "/outside/file.docx"}, 404),
                            ({"path": "/workspace/.cache/file.docx"}, 404), ({"path": "/workspace/file.pdf"}, 415),
                            ({"language": "invalid-locale"}, 422)]:
            response = await client.post(office.base + "/config", json={"path": "/workspace/file.docx", **patch})
            assert response.status_code == code
        office.dsh._open_scoped_workspace_download.assert_not_awaited()
        monkeypatch.delenv("ONLYOFFICE_JWT_SECRET")
        assert (await client.post(office.base + "/config", json={"path": "/workspace/file.docx"})).status_code == 503


@pytest.mark.asyncio
async def test_expired_capability_and_document_service_save_error_are_explicit(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office, path="/workspace/slides.pptx")
        assert result["config"]["documentType"] == "slide"
        key = result["config"]["document"]["key"]
        secret = hmac.new(b"office-test-secret-for-integration-at-least-32-bytes/", b"wangh-onlyoffice-file-capability", hashlib.sha256).digest()
        token = jwt.encode({"key": key, "chat": "chat", "aud": "onlyoffice-file", "exp": int(time.time()) - 1}, secret, algorithm="HS256")
        assert (await client.get(office.base + f"/file/{key}?token={token}")).status_code == 403
        body, headers = callback(result, 7)
        assert (await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)).json() == {"error": 0}
        assert (await client.get(result["statusUrl"])).json()["status"] == "error"


@pytest.mark.asyncio
async def test_public_proxy_save_url_is_mapped_to_the_fixed_internal_service(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        office.state.outputs["http://docs/cache/files/version/output.docx?md5=opaque"] = b"saved through public proxy"
        body, headers = callback(result, 6, "http://web/onlyoffice/cache/files/version/output.docx?md5=opaque")
        assert (await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)).json() == {"error": 0}
        office.fetch.assert_awaited_once_with("http://docs/cache/files/version/output.docx?md5=opaque")


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["docx", "pptx"])
async def test_https_nonstandard_port_config_and_repeated_public_cache_saves(office, suffix):
    # nginx passes Host without :8443; browsers still send their real Origin.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="https://web") as client:
        response = await client.post(office.base + "/config", headers={"Origin": "https://web:8443"},
            json={"path": f"/workspace/document.{suffix}"})
        assert response.status_code == 200
        result = response.json()
        key = result["config"]["document"]["key"]
        state = await dsh_office._load(type("Request", (), {"app": office.app})(), key, "chat")
        assert state["public_base"] == "https://web:8443/onlyoffice"
        assert result["config"]["editorConfig"]["callbackUrl"].startswith("http://webui:8080/")
        for number in [1, 2]:
            internal = f"http://docs/cache/files/version/output{number}.{suffix}?md5=opaque"
            public = f"https://web:8443/onlyoffice/cache/files/version/output{number}.{suffix}?md5=opaque"
            office.state.outputs[internal] = f"saved edit {number}".encode()
            body, headers = callback(result, 6, public)
            saved = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
            assert saved.json() == {"error": 0}
            assert office.state.content == f"saved edit {number}".encode()
            assert office.fetch.await_args.args == (internal,)


@pytest.mark.asyncio
async def test_status_waits_for_inflight_save_instead_of_marking_its_new_version_as_external(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        office.state.outputs["http://docs/cache/files/document/output.docx"] = b"new original"
        started, release = asyncio.Event(), asyncio.Event()
        original = office.dsh._upload_dsh_workspace_file.side_effect

        async def upload(*args):
            started.set()
            await release.wait()
            return await original(*args)

        office.dsh._upload_dsh_workspace_file.side_effect = upload
        body, headers = callback(result, 6)
        saving = asyncio.create_task(client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers))
        await started.wait()
        polling = asyncio.create_task(client.get(result["statusUrl"]))
        await asyncio.sleep(0)
        assert not polling.done()
        release.set()
        assert (await saving).json() == {"error": 0}
        observed = (await polling).json()
        assert observed["status"] == "saved"
        assert observed["version"] == observed["currentVersion"] == office.state.version


@pytest.mark.asyncio
async def test_download_failure_reports_an_unsaved_error_without_replacing_the_original(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        office.fetch.side_effect = HTTPException(502, "Document server failed")
        body, headers = callback(result, 6)
        assert (await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)).json() == {"error": 1}
        assert office.state.content == b"original docx bytes"
        assert (await client.get(result["statusUrl"])).json()["status"] == "error"


@pytest.mark.asyncio
async def test_missing_workspace_version_is_a_visible_save_error_not_a_server_crash(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        office.state.outputs["http://docs/cache/files/document/output.docx"] = b"saved bytes"
        office.dsh._upload_dsh_workspace_file.side_effect = None
        office.dsh._upload_dsh_workspace_file.return_value = {"path": "演示.docx"}
        body, headers = callback(result, 6)
        response = await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)
        assert response.json() == {"error": 1}
        observed = (await client.get(result["statusUrl"])).json()
        assert observed["status"] == "error"
        assert observed["version"] == '"v1"'
        assert "confirm" in observed["message"]


@pytest.mark.asyncio
async def test_expired_edit_permission_and_changed_file_type_never_upload(office):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office)
        body, headers = callback(result, 6, filetype="pptx")
        assert (await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)).status_code == 400
        body, headers = callback(result, 6)
        office.state.outputs[body["url"]] = b"editor save"
        office.state.permission = "read-only"
        assert (await client.post(result["config"]["editorConfig"]["callbackUrl"], json=body, headers=headers)).status_code == 403
        assert office.state.uploads == []


@pytest.mark.asyncio
@pytest.mark.parametrize("case,expected", [("valid", None), ("empty", 502), ("oversized", 413), ("redirect", 502)])
async def test_service_download_stream_is_bounded_and_does_not_follow_redirects(monkeypatch, case, expected):
    redirected = []

    async def download(request):
        if case == "redirect":
            return web.Response(status=302, headers={"Location": "/outside"})
        response = web.StreamResponse()
        await response.prepare(request)
        chunks = [] if case == "empty" else [b"doc", b"x" if case == "valid" else b"xxl"]
        for chunk in chunks:
            await response.write(chunk)
        await response.write_eof()
        return response

    async def outside(request):
        redirected.append(request.path)
        return web.Response(body=b"unexpected redirect")

    app = web.Application()
    app.router.add_get("/cache/files/output.docx", download)
    app.router.add_get("/outside", outside)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(dsh_office, "MAX_UPLOAD_BYTES", 5)
    try:
        async with aiohttp.ClientSession() as session:
            monkeypatch.setattr(dsh_office, "_dsh", lambda: SimpleNamespace(_get_proxy_session=AsyncMock(return_value=session)))
            url = f"http://127.0.0.1:{port}/cache/files/output.docx"
            if expected is not None:
                with pytest.raises(HTTPException) as error:
                    await dsh_office._download_save(url)
                assert error.value.status_code == expected
            else:
                output, size = await dsh_office._download_save(url)
                try:
                    assert size == 4
                    assert output.read() == b"docx"
                finally:
                    output.close()
        assert redirected == []
    finally:
        await runner.cleanup()

@pytest.mark.asyncio
@pytest.mark.parametrize("ext", ["doc", "ppt"])
async def test_legacy_office_save_uses_conditional_conversion_for_matching_family_only(office, ext):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=office.app), base_url="http://web") as client:
        result = await config(client, office, path="/workspace/file." + ext)
        callback_url = result["config"]["editorConfig"]["callbackUrl"]
        body, headers = callback(result, 6, filetype="pptx" if ext == "doc" else "docx")
        assert (await client.post(callback_url, json=body, headers=headers)).status_code == 400
        office.fetch.assert_not_awaited()
        url = "http://docs/cache/files/document/output." + ext + "x"
        office.state.outputs[url] = b"edited office file"
        body, headers = callback(result, 6, url, filetype=ext + "x")
        assert (await client.post(callback_url, json=body, headers=headers)).json() == {"error": 0}
        request = office.dsh._upload_dsh_workspace_file.await_args.args[0]
        assert request.url.path == office.base + "/upload"
        assert office.state.uploads[0]["name"] == "file." + ext
        assert office.state.uploads[0]["etag"] == '"v1"'
