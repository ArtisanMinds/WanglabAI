import stat
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import pytest

from open_webui.models.library_writing import WritingFile, WritingProject, WritingRevision
from open_webui.routers import library_writing
from open_webui.test.unit.test_library_api import setup  # noqa: F401
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.test.unit.test_library_writing import WORKSPACE_QUOTA, compile_broker, writing  # noqa: F401
from open_webui.utils.library import groups

PROJECTS = "/library/tex/projects"
TEX = b"\\documentclass{article}\r\n\\begin{document}\r\nDraft\r\n\\end{document}\r\n"
FIGURE = b"%PDF-1.4\x00\xfe\xff"


def archive(entries, compression=ZIP_DEFLATED):
    output = BytesIO()
    with ZipFile(output, "w", compression=compression) as zipped:
        for path, content in entries:
            zipped.writestr(path, content)
    return output.getvalue()


async def upload(http, filename, data, **form):
    return await http.post(PROJECTS + "/import", data=form, files={"file": (filename, data, "application/octet-stream")})


def assert_empty(writing):
    with writing.db() as db:
        assert db.query(WritingProject).count() == 0
        assert db.query(WritingFile).count() == 0


@pytest.mark.asyncio
async def test_main_file_over_editor_limit_remains_compilable(writing, compile_broker, monkeypatch):
    monkeypatch.setattr(library_writing, "MAX_WORKSPACE_EDIT_BYTES", len(TEX) - 1)
    async with client(writing) as http:
        response = await upload(http, "main.tex", TEX)
        assert response.status_code == 200, response.text
        project = response.json()
        assert project["entry"] == "main.tex"
        assert project["figures"][0]["download_only"]
        result = await http.post(f"{PROJECTS}/{project['id']}/tools/compile", json={"entry": "main.tex", "revisions": {}})
        assert result.status_code == 200, result.text
        assert compile_broker.staged[-1] == ("main.tex", {"main.tex": TEX})


@pytest.mark.asyncio
async def test_import_single_tex_preserves_filename_and_selects_it_as_entry(writing):
    async with client(writing) as http:
        filename = "研究稿.TeX"
        source = TEX.replace(b"Draft", "初稿".encode())
        imported = await upload(http, filename, source)
        assert imported.status_code == 200, imported.text
        project = imported.json()
        assert project["title"] == "研究稿"
        assert project["entry"] == filename
        assert project["files"] == [{"path": filename, "revision": 1, "content": source.decode(), "size_bytes": len(source)}]
        assert project["size_bytes"] == len(source)
        assert (await http.get(f"{PROJECTS}/{project['id']}")).json() == project


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapper", ["", "submission/"])
async def test_project_dictionary_import_discards_legacy_words_and_preserves_current_words(writing, compile_broker, wrapper):
    visible = {"main.tex": TEX, "writing-dictionary.txt": b"ordinary project source\n",
               "harper-dictionary.txt": b"another ordinary source\n"}
    sources = {**visible, library_writing.DICTIONARY_PATH: b"Gyroscope\n",
               library_writing.LEGACY_DICTIONARY_PATH: b"Gimbal\n",
               "appendix/archived/" + library_writing.LEGACY_DICTIONARY_PATH: b"LegacyTerm\n"}
    async with client(writing) as http:
        imported = await upload(http, "old.zip", archive((wrapper + path, data) for path, data in sources.items()))
        assert imported.status_code == 200, imported.text
        project = imported.json()
        assert {file["path"] for file in project["files"]} == visible.keys()
        assert project["size_bytes"] == sum(map(len, visible.values())) + len(b"Gyroscope\n")
        with writing.db() as db:
            for model in (WritingFile, WritingRevision):
                assert db.query(model).filter_by(project_id=project["id"], path=library_writing.LEGACY_DICTIONARY_PATH).count() == 0
        url = f"{PROJECTS}/{project['id']}"
        dictionary = url + "/tools/dictionaries/project"
        assert (await http.get(dictionary)).json() == {"words": ["Gyroscope"], "editable": True}
        for path in library_writing.DICTIONARY_PATHS:
            assert (await http.get(url + "/files", params={"path": path})).status_code == 404
            assert (await http.get(url + "/history", params={"path": path})).status_code == 404
            assert (await http.put(url + "/files", json={"path": path, "revision": 1, "content": "replaced"})).status_code == 422
        compiled = await http.post(url + "/tools/compile", json={"entry": "main.tex", "revisions": {}})
        assert compiled.status_code == 200 and compile_broker.staged[0][1] == visible

        assert (await http.delete(url)).is_success
        assert (await http.get(dictionary)).status_code == 404
        assert (await http.post(url + "/restore")).is_success
        assert (await http.get(dictionary)).json()["words"] == ["Gyroscope"]
        assert (await http.post(dictionary, json={"word": "Actuator"})).json()["words"] == ["Gyroscope", "Actuator"]
        with writing.db() as db:
            active = db.query(WritingFile).filter_by(project_id=project["id"]).filter(WritingFile.revision > 0).all()
            assert {file.path for file in active} == {*visible, library_writing.DICTIONARY_PATH}
        exported = await http.get(url + "/source.zip")
        with ZipFile(BytesIO(exported.content)) as bundle:
            assert set(bundle.namelist()) == {*visible, library_writing.DICTIONARY_PATH}
            assert bundle.read(library_writing.DICTIONARY_PATH) == b"Gyroscope\nActuator\n"
            assert {path: bundle.read(path) for path in visible} == visible
        repeated = await upload(http, "new.zip", exported.content)
        assert repeated.is_success, repeated.text
        restored = f"{PROJECTS}/{repeated.json()['id']}"
        assert {file["path"] for file in repeated.json()["files"]} == visible.keys()
        assert (await http.get(restored + "/tools/dictionaries/project")).json()["words"] == ["Gyroscope", "Actuator"]


@pytest.mark.asyncio
async def test_zip_import_export_roundtrip_keeps_nested_sources_and_raw_figures(writing, compile_broker):
    entries = {
        "paper/main.tex": b"% \\documentclass{article}\nA chapter",
        "paper/manuscript.tex": TEX,
        "paper/references.bib": b"@book{x, title={Title}}\n",
        "paper/images/配图.pdf": FIGURE,
    }
    packed = archive([
        ("submission/", b""),
        ("submission/paper/", b""),
        *(("submission/" + path, content) for path, content in entries.items()),
        (".DS_Store", b"ignored"),
        ("__MACOSX/submission/._manuscript.tex", b"ignored"),
        ("submission/paper/Thumbs.db", b"ignored"),
        ("submission/paper/manuscript.aux", b"ignored"),
    ])
    async with client(writing) as http:
        imported = await upload(http, "archive.zip", packed, title="Manuscript 研究")
        assert imported.status_code == 200, imported.text
        project = imported.json()
        url = f"{PROJECTS}/{project['id']}"
        assert project["title"] == "Manuscript 研究"
        assert project["entry"] == "paper/manuscript.tex"
        assert project["size_bytes"] == sum(map(len, entries.values()))
        assert project["figures"] == [{"path": "paper/images/配图.pdf", "revision": 1, "size_bytes": len(FIGURE)}]
        assert (await http.get(url)).json() == project
        compiled = await http.post(url + "/tools/compile", json={"entry": project["entry"], "revisions": dict.fromkeys(entries, 1)})
        assert compiled.content == b"%PDF-test"
        assert compile_broker.staged == [("paper/manuscript.tex", entries)]

        exported = await http.get(url + "/source.zip")
        assert exported.status_code == 200
        assert exported.headers["content-type"] == "application/zip"
        assert exported.headers["content-disposition"] == "attachment; filename*=UTF-8''Manuscript%20%E7%A0%94%E7%A9%B6.zip"
        with ZipFile(BytesIO(exported.content)) as sources:
            assert {path: sources.read(path) for path in sources.namelist()} == entries

        repeated = await upload(http, "roundtrip.zip", exported.content)
        assert repeated.status_code == 200, repeated.text
        copied = repeated.json()
        assert copied["id"] != project["id"]
        assert copied["title"] == "roundtrip"
        for key in ("entry", "files", "figures", "size_bytes"):
            assert copied[key] == project[key]


@pytest.mark.asyncio
async def test_group_import_and_export_follow_project_membership(writing):
    async with client(writing) as http:
        act(writing, "carol")
        assert (await upload(http, "manuscript.tex", TEX, group_id="lab")).status_code == 404
        assert_empty(writing)

        act(writing, "alice")
        imported = await upload(http, "manuscript.tex", TEX, group_id="lab")
        assert imported.status_code == 200, imported.text
        project = imported.json()
        assert project["group_id"] == "lab"
        assert project["owner_id"] == "alice"
        url = f"{PROJECTS}/{project['id']}"
        deleted_path = "figures/deleted.pdf"
        saved = await http.put(url + "/figures", data={"path": deleted_path, "revision": "0"}, files={"file": ("deleted.pdf", FIGURE)})
        assert saved.status_code == 200, saved.text
        assert (await http.delete(url + "/figures", params={"path": deleted_path, "revision": 1})).status_code == 200

        act(writing, "root", "admin")
        assert (await http.get(url)).json()["editable"] is False
        assert (await http.get(url + "/source.zip")).status_code == 200
        act(writing, "bob")
        assert (await http.get(url)).json()["editable"] is False
        assert (await http.get(url + "/source.zip")).status_code == 200
        assert (await http.get(PROJECTS, params={"group_id": "lab"})).json()["storage"]["used_bytes"] == len(TEX) + len(FIGURE)
        act(writing, "alice")
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).status_code == 200
        act(writing, "bob")
        exported = await http.get(url + "/source.zip")
        assert exported.status_code == 200
        with ZipFile(BytesIO(exported.content)) as sources:
            assert sources.namelist() == ["manuscript.tex"]
            assert sources.read("manuscript.tex") == TEX


@pytest.mark.asyncio
async def test_import_rejects_bad_archives_and_files_without_creating_project(writing):
    symlink = ZipInfo("images/linked.pdf")
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    invalid_paths = ["../other.tex", "/absolute.tex", "chapter/../../other.tex", "C:/drive.tex", "images\\other.tex", "nested//other.tex"]
    invalid_members = [
        [("chapter.tex/part.tex", TEX), ("chapter.tex", TEX)],
        [("chapter.tex", b"\xff")],
        [("chapter.tex", b"\0")],
        [("images/figure.png", b"not a figure")],
        [(symlink, b"figure.pdf")],
    ]
    invalid_members += [[(path, TEX)] for path in invalid_paths]
    async with client(writing) as http:
        assert (await upload(http, "corrupt.zip", b"invalid zip")).status_code == 422
        damaged_member = archive([("main.tex", TEX)], compression=ZIP_STORED).replace(TEX, TEX.replace(b"Draft", b"wrong"))
        assert (await upload(http, "damaged-member.zip", damaged_member)).status_code == 422
        assert (await upload(http, "empty.zip", archive([("references.bib", b"")]))).status_code == 422
        assert (await upload(http, "not-tex.pdf", TEX)).status_code == 422
        assert (await upload(http, "chapter.tex", b"\xff")).status_code == 422
        assert (await upload(http, "chapter.tex", TEX, title="  ")).status_code == 422
        for members in invalid_members:
            response = await upload(http, "project.zip", archive([("main.tex", TEX), *members]))
            assert response.status_code == 422, (members, response.text)
        with pytest.warns(UserWarning, match="Duplicate name"):
            duplicates = archive([("main.tex", TEX), ("main.tex", TEX)])
        assert (await upload(http, "duplicates.zip", duplicates)).status_code == 422
        assert_empty(writing)


@pytest.mark.asyncio
@pytest.mark.parametrize("upload_folder", [False, True], ids=["zip", "folder"])
async def test_journal_template_import_preserves_package_sources_and_assets(writing, compile_broker, upload_folder):
    text = {
        "elsarticle-template.tex": TEX,
        "elsarticle.dtx": b"% Class source\r\n",
        "elsarticle.ins": b"\\input docstrip\n",
        "doc/makefile": b"manual:\n\tlatex elsdoc.tex\n",
        "doc/README": b"Package documentation\n",
    }
    attachments = {"doc/figure.eps": b"%!PS-Adobe-3.0\n\x00\xff",
                   "doc/figure.svg": b"<svg/>", "fonts/sample.otf": b"OTTO\0\xff"}
    entries = text | attachments
    wrapped = [(f"elsarticle/{path}", content) for path, content in entries.items()]
    async with client(writing) as http:
        if upload_folder:
            imported = await http.post(PROJECTS + "/import", files=[("folder_files", item) for item in wrapped])
        else:
            imported = await upload(http, "elsarticle.zip", archive(wrapped))
        assert imported.is_success, imported.text
        project = imported.json()
        url = f"{PROJECTS}/{project['id']}"
        assert project["entry"] == "elsarticle-template.tex"
        assert {file["path"]: file["content"].encode() for file in project["files"]} == text
        assert {file["path"]: file for file in project["figures"]} == {
            path: {"path": path, "revision": 1, "size_bytes": len(content), "download_only": True}
            for path, content in attachments.items()
        }
        downloaded = await http.get(url + "/figures", params={"path": "doc/figure.svg", "revision": 1})
        assert downloaded.content == attachments["doc/figure.svg"]
        assert downloaded.headers["content-type"] == "application/octet-stream"
        assert downloaded.headers["content-disposition"] == "attachment; filename*=UTF-8''figure.svg"
        assert (await http.get(url + "/files", params={"path": "fonts/sample.otf"})).status_code == 404

        compiled = await http.post(url + "/tools/compile", json={"entry": project["entry"], "revisions": dict.fromkeys(entries, 1)})
        assert compiled.is_success, compiled.text
        assert compile_broker.staged == [(project["entry"], entries)]
        exported = await http.get(url + "/source.zip")
        with ZipFile(BytesIO(exported.content)) as bundle:
            assert {path: bundle.read(path) for path in bundle.namelist()} == entries


@pytest.mark.asyncio
async def test_multipart_project_file_upload_reuses_revision_path_and_quota_rules(writing, monkeypatch):
    async with client(writing) as http:
        project = (await upload(http, "main.tex", TEX, group_id="lab")).json()
        url = f"{PROJECTS}/{project['id']}"

        async def add(path, content, revision=0):
            return await http.put(url + "/files/upload", data={"path": path, "revision": str(revision)},
                                  files={"file": (path.rpartition("/")[2], content)})

        makefile = "manual:\r\n\tlatex elsdoc.tex\r\n"
        path = "doc/makefile"
        saved = await add(path, makefile.encode())
        assert saved.is_success, saved.text
        assert saved.json()["file"] == {"path": path, "revision": 1, "size_bytes": len(makefile), "content": makefile}
        assert (await add(path, b"stale request")).status_code == 409
        assert (await add("../makefile", b"invalid path")).status_code == 422
        assert (await add("main.tex/elsarticle.dtx", b"path conflict")).status_code == 409
        assert (await add("elsarticle.dtx", b"\xff")).json()["detail"] == {
            "code": "writing_file_error", "kind": "source_encoding", "path": "elsarticle.dtx",
        }
        updated = await http.put(url + "/files", json={"path": path, "revision": 1, "content": makefile + "# update\n"})
        assert updated.is_success, updated.text
        assert (await http.get(url + "/files", params={"path": path})).json()["revision"] == 2

        attachment = await add("fonts/sample.woff2", b"")
        assert attachment.is_success, attachment.text
        assert attachment.json()["file"] == {"path": "fonts/sample.woff2", "revision": 1, "size_bytes": 0, "download_only": True}
        downloaded = await http.get(url + "/figures", params={"path": "fonts/sample.woff2", "revision": 1})
        assert (downloaded.status_code, downloaded.content) == (200, b"")

        with monkeypatch.context() as limits:
            limits.setattr(library_writing, "MAX_WORKSPACE_EDIT_BYTES", len(TEX))
            original = b"Text data\r\n" * len(TEX)
            saved = await add("tables/large.csv", original)
            assert saved.is_success, saved.text
            assert saved.json()["file"]["download_only"] is True
            downloaded = await http.get(url + "/figures", params={"path": "tables/large.csv", "revision": 1})
            assert downloaded.content == original
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", saved.json()["size_bytes"])
        assert (await add("extra-font.otf", b"new blob")).status_code == 413
        act(writing, "bob")
        assert (await add("elsarticle.dtx", b"class source")).status_code == 403


@pytest.mark.asyncio
async def test_import_applies_workspace_upload_and_remaining_space_limits(writing, monkeypatch):
    async with client(writing) as http:
        limits = (await http.get(PROJECTS, params={"include_storage": "false"})).json()["limits"]
        def assert_limit(response, kind, limit, actual, path=None):
            assert response.status_code == 413, response.text
            assert response.json() == {"detail": {"code": "writing_limit", "kind": kind, "limit": limit,
                                                   "actual": actual, **({"path": path} if path else {})}}

        assert limits["upload_bytes"] == library_writing.MAX_WORKSPACE_UPLOAD_BYTES
        tiny = archive([("main.tex", TEX)])
        with monkeypatch.context() as overrides:
            overrides.setattr(library_writing, "MAX_WORKSPACE_UPLOAD_BYTES", len(tiny) - 1)
            advertised = (await http.get(PROJECTS, params={"include_storage": "false"})).json()["limits"]
            assert_limit(await upload(http, "oversized.zip", tiny), "upload_bytes", advertised["upload_bytes"], len(tiny), "oversized.zip")
        with monkeypatch.context() as overrides:
            overrides.setattr(library_writing, "MAX_WORKSPACE_ARCHIVE_ENTRIES", 1)
            assert_limit(await upload(http, "many-entries.zip", archive([("main.tex", TEX), (".DS_Store", b"")])),
                         "zip_entries", 1, 2)

        writing.files[("alice", "workspace")] = {"other": b"a" * (WORKSPACE_QUOTA - len(TEX) + 1)}
        assert_limit(await upload(http, "personal.tex", TEX), "personal_space", len(TEX) - 1, len(TEX))
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", len(TEX) - 1)
        assert_limit(await upload(http, "group.zip", archive([("main.tex", TEX)]), group_id="lab"),
                     "group_space", len(TEX) - 1, len(TEX))
        assert_empty(writing)


@pytest.mark.asyncio
async def test_large_archive_and_directory_import_export_share_workspace_rules(writing, compile_broker):
    figure = FIGURE.ljust(18 * 1024**2, b"x")
    entries = {"main.tex": TEX, "images/large.pdf": figure,
               **{f"tables/{index}.csv": b"x,y\n1,2\n" for index in range(130)}}
    compile_broker.pdf = b"%PDF-1.4\n".ljust(19 * 1024**2, b"x")
    packed = archive(entries.items(), compression=ZIP_STORED)
    assert len(packed) > 17 * 1024**2
    async with client(writing) as http:
        uploaded = await upload(http, "large.zip", packed, group_id="lab")
        assert uploaded.status_code == 200, uploaded.text[:1000]
        project = uploaded.json()
        assert project["size_bytes"] == sum(map(len, entries.values()))
        endpoint = f"{PROJECTS}/{project['id']}"
        exported = await http.get(endpoint + "/source.zip")
        assert exported.status_code == 200, exported.text[:1000]
        assert len(exported.content) > 17 * 1024**2
        with ZipFile(BytesIO(exported.content)) as bundle:
            assert bundle.read("images/large.pdf") == figure
            assert bundle.read("main.tex") == TEX
        tool = await http.post(endpoint + "/tools/compile", json={"entry": "main.tex", "revisions": dict.fromkeys(entries, 1)})
        assert tool.status_code == 200, tool.text[:1000]
        assert tool.headers["content-length"] == str(len(compile_broker.pdf))
        assert tool.content == compile_broker.pdf
        assert compile_broker.staged == [("main.tex", entries)]

        folder = await http.post(PROJECTS + "/import", data={"group_id": "lab"}, files=[
            ("folder_files", ("Draft/main.tex", TEX)),
            ("folder_files", ("Draft/references/refs.bib", b"@book{x, title={Title}}")),
            ("folder_files", ("Draft/main.log", b"ignore")),
            ("folder_files", ("Draft/archived/" + library_writing.LEGACY_DICTIONARY_PATH, b"LegacyTerm\n")),
        ])
        assert folder.status_code == 200, folder.text[:1000]
        assert folder.json()["title"] == "Draft"
        assert [source["path"] for source in folder.json()["files"]] == ["main.tex", "references/refs.bib"]
        assert folder.json()["size_bytes"] == len(TEX) + len(b"@book{x, title={Title}}")


@pytest.mark.asyncio
async def test_directory_applies_per_file_limit_and_discards_failed_and_interrupted_uploads(writing, monkeypatch, tmp_path):
    monkeypatch.setattr(library_writing, "MAX_WORKSPACE_UPLOAD_BYTES", len(TEX))
    monkeypatch.setattr(library_writing, "DATA_DIR", tmp_path)
    async with client(writing) as http:
        two_files = [("folder_files", ("Draft/main.tex", TEX)), ("folder_files", ("Draft/section.tex", TEX))]
        failed = await http.post(PROJECTS + "/import", files=[*two_files, ("folder_files", ("Draft/large.tex", TEX + b"x"))])
        assert failed.status_code == 413
        assert failed.json()["detail"]["path"] == "Draft/large.tex"
        assert_empty(writing)
        assert not list(tmp_path.glob("writing-upload-*"))

        accepted = await http.post(PROJECTS + "/import", files=two_files)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["size_bytes"] == 2 * len(TEX)
        assert not list(tmp_path.glob("writing-upload-*"))

        body = (b'--partial\r\nContent-Disposition: form-data; name="folder_files"; filename="Draft/main.tex"\r\n\r\n' + TEX)
        messages = iter([{"type": "http.request", "body": body, "more_body": True}, {"type": "http.disconnect"}])

        async def receive():
            assert len(list(tmp_path.glob("writing-upload-*"))) == 1
            return next(messages)

        request = library_writing.Request({"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=partial")]}, receive)
        with pytest.raises(library_writing.HTTPException, match="Upload cancelled"):
            async with library_writing._writing_upload(request, max_files=3, max_fields=2):
                pytest.fail("An interrupted request should not be returned")
        assert not list(tmp_path.glob("writing-upload-*"))
