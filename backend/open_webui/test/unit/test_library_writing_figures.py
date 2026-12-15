from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

from PIL import Image
import pytest

from open_webui.routers import dsh_web, library_writing
from open_webui.test.unit.test_library_api import setup  # noqa: F401
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.test.unit.test_library_writing import accept_writing_invitation, compile_broker, writing  # noqa: F401


@pytest.mark.asyncio
async def test_dsh_writing_hover_reads_only_figures_of_the_linked_project(writing, monkeypatch):
    data = BytesIO()
    Image.new("RGB", (8, 8), "navy").save(data, format="JPEG")
    figure = data.getvalue()
    workspace_root = "/workspace/owned-chat"
    dsh_path = "/dsh/chats/chat/api/file"
    workspace_download = AsyncMock()
    monkeypatch.setattr(dsh_web, "ENABLE_LIBRARY", True)
    monkeypatch.setattr(dsh_web, "_open_scoped_workspace_download", workspace_download)
    writing.app.include_router(dsh_web.router, prefix="/dsh")

    async with client(writing) as http:
        root = "/library/tex/projects"
        project = (await http.post(root, json={"title": "Linked writing project"})).json()
        project_id = project["id"]
        figure_path = "figures/实验 fig.1.jpg"
        upload = await http.put(f"{root}/{project_id}/figures", data={"revision": "0", "path": figure_path},
                                files={"file": ("figure.jpg", figure, "image/jpeg")})
        assert upload.is_success, upload.text
        monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=SimpleNamespace(
            chat_id="chat", workspace_root=workspace_root, chat={"meta": {"library": {"project_id": project_id}}},
        )))
        for path in ("./" + figure_path, f"{workspace_root}/{figure_path}"):
            response = await http.get(dsh_path, params={"path": path, "load": 1}, follow_redirects=True)
            assert response.history[0].status_code == 307
            assert response.status_code == 200 and response.content == figure
            assert response.headers["content-type"] == "image/jpeg"
            assert response.url.path == f"{root}/{project_id}/figures"
            assert response.url.params["revision"] == "1"

        for invalid in ("../" + figure_path, f"{workspace_root}-other/{figure_path}", "missing.jpg"):
            assert (await http.get(dsh_path, params={"path": invalid})).status_code == 404
        act(writing, "carol")
        assert (await http.get(dsh_path, params={"path": figure_path})).status_code == 404
    workspace_download.assert_not_awaited()


@pytest.mark.asyncio
async def test_template_figure_roundtrip(writing, compile_broker):
    template = "mdpi-robotics"
    logo = "Definitions/logo-mdpi.pdf"
    originals = library_writing.TEMPLATES[template]["files"]
    async with client(writing) as http:
        root = "/library/tex/projects"
        response = await http.post(root, json={"title": "Robotics", "template_id": template})
        assert response.status_code == 200
        project = response.json()
        assert project["size_bytes"] == sum(path.stat().st_size for path in originals.values())
        assert project["figures"] == [{"path": logo, "revision": 1, "size_bytes": originals[logo].stat().st_size}]
        request = {"entry": "main.tex", "revisions": {path: 1 for path in originals}}
        result = await http.post(f"{root}/{project['id']}/tools/compile", json=request)
        assert result.status_code == 200
        assert compile_broker.staged[0][1][logo] == originals[logo].read_bytes()


@pytest.mark.asyncio
async def test_figure_upload_compile_and_remove(writing, compile_broker):
    data = BytesIO()
    Image.new("RGB", (8, 8), "navy").save(data, format="PNG")
    png = data.getvalue()
    path = "figures/实验结果.png"
    async with client(writing) as http:
        root = "/library/tex/projects"
        project = (await http.post(root, json={"title": "Illustrated paper", "group_id": "lab"})).json()
        url = f"{root}/{project['id']}"
        await http.put(url + "/members", json={"user_ids": ["bob"]})

        async def upload(target=path, revision=0, data=png):
            return await http.put(url + "/figures", data={"revision": str(revision), "path": target},
                                  files={"file": ("figure.png", data, "application/octet-stream")})

        act(writing, "root", "admin")
        assert (await upload()).status_code == 403
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        assert (await upload(target="figures/page.pdf")).status_code == 422
        assert (await upload(target="main.tex")).status_code == 422
        result = (await upload()).json()
        assert result["size_bytes"] == project["size_bytes"] + len(png)
        rev = result["revision"]
        assert (await upload()).status_code == 409
        act(writing, "alice")
        snapshot = (await http.get(url)).json()
        assert snapshot["figures"] == [{"path": path, "revision": rev, "size_bytes": len(png)}]
        assert snapshot["files"] == project["files"]
        figure_url = url + "/figures"
        params = {"path": path, "revision": rev}
        act(writing, "carol")
        assert (await http.get(figure_url, params=params)).status_code == 404
        act(writing, "root", "admin")
        assert (await http.get(figure_url, params=params)).content == png
        act(writing, "bob")
        preview = await http.get(figure_url, params=params)
        assert preview.content == png
        assert preview.headers["content-type"] == "image/png"
        assert preview.headers["content-length"] == str(len(png))
        assert (await http.get(figure_url, params={**params, "revision": rev + 1})).status_code == 409
        assert (await http.get(figure_url, params={**params, "path": "main.tex"})).status_code == 404
        act(writing, "alice")
        main = project["files"][0]
        request = {"entry": main["path"], "revisions": {main["path"]: main["revision"]}}
        first = await http.post(url + "/tools/compile", json=request)
        assert first.status_code == 200
        assert compile_broker.staged[0][1][path] == png

        updated = BytesIO()
        Image.new("RGB", (8, 8), "teal").save(updated, format="PNG")
        replaced = await upload(revision=rev, data=updated.getvalue())
        assert replaced.status_code == 200
        request["revisions"][path] = rev
        second = await http.post(url + "/tools/compile", json={**request, "preview_key": first.headers["X-Preview-Key"]})
        assert second.status_code == 200 and second.headers["X-Preview-Key"] != first.headers["X-Preview-Key"]
        assert compile_broker.staged[1][1][path] == updated.getvalue()

        rev = replaced.json()["revision"]
        assert (await http.delete(url + "/figures", params={"path": path, "revision": rev})).json()["size_bytes"] == project["size_bytes"]
        assert (await http.get(figure_url, params={"path": path, "revision": rev})).status_code == 404
        assert (await http.get(url)).json()["figures"] == []
        assert (await upload()).json()["revision"] > rev
        assert (await http.delete(url + "/figures", params={"path": path, "revision": rev})).status_code == 409
        assert (await upload(revision=rev)).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(("format", "original", "renamed", "media_type"), [
    ("PNG", "figure.jpg", "figure.jpeg", "image/png"),
    ("JPEG", "figure.jpeg", "figure.png", "image/jpeg"),
])
async def test_raster_suffix_changes_preserve_preview_and_archive(writing, compile_broker, format, original, renamed, media_type):
    image = BytesIO()
    Image.new("RGB", (12, 16), "navy").save(image, format=format)
    data = image.getvalue()
    original = "figures/" + original
    renamed = "figures/" + renamed
    root = "/library/tex/projects"
    async with client(writing) as http:
        created = await http.post(root, json={"title": "Raster figure"})
        assert created.is_success, created.text
        url = f"{root}/{created.json()['id']}"

        async def assert_preview(project_url, path, revision):
            preview = await http.get(project_url + "/figures", params={"path": path, "revision": revision})
            assert preview.is_success, preview.text
            assert preview.headers["content-type"] == media_type
            assert preview.content == data
            with Image.open(BytesIO(preview.content)) as rendered:
                rendered.load()
                assert (rendered.format, rendered.size) == (format, (12, 16))

        saved = await http.put(url + "/figures", data={"revision": "0", "path": original},
                               files={"file": (original, data, "application/octet-stream")})
        assert saved.is_success, saved.text
        revision = saved.json()["revision"]
        await assert_preview(url, original, revision)

        changed = await http.patch(url + "/files", json={"path": original, "new_path": renamed,
                                                        "revisions": {original: revision}})
        assert changed.is_success, changed.text
        figure, = changed.json()["figures"]
        assert figure["path"] == renamed
        await assert_preview(url, renamed, figure["revision"])
        assert (await http.get(url + "/figures", params={"path": original, "revision": revision})).status_code == 404
        compiled = await http.post(url + "/tools/compile", json={"entry": "main.tex", "revisions": {}})
        assert compiled.is_success, compiled.text
        assert compile_broker.staged[0][1][renamed] == data

        exported = await http.get(url + "/source.zip")
        assert exported.is_success, exported.text
        with ZipFile(BytesIO(exported.content)) as bundle:
            assert original not in bundle.namelist()
            assert bundle.read(renamed) == data
        imported = await http.post(root + "/import", files={"file": ("figures.zip", exported.content, "application/zip")})
        assert imported.is_success, imported.text
        copy = imported.json()
        copied_figure, = copy["figures"]
        assert copied_figure["path"] == renamed
        await assert_preview(f"{root}/{copy['id']}", renamed, copied_figure["revision"])
