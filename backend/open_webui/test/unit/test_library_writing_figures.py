from io import BytesIO

from PIL import Image
import pytest

from open_webui.routers import library_writing
from open_webui.test.unit.test_library_api import setup  # noqa: F401
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.test.unit.test_library_writing import accept_writing_invitation, compile_broker, writing  # noqa: F401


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
