import asyncio
import json
import os
import shutil
import tempfile
import time
import uuid
from datetime import date
from importlib import import_module
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

import pytest
from aiohttp import web
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, select

from open_webui.models.access_grants import AccessGrant
from open_webui.models.groups import Group, GroupMember
from open_webui.models.library import LibraryGroupMember
from open_webui.models.library_writing import (
    WritingAnnotation, WritingBlob, WritingBlobChunk, WritingChange, WritingFile, WritingMember, WritingProject,
    WritingRevision, personal_writing_bytes,
)
from open_webui.models.users import User
from open_webui.routers import agent_files, library_tex_tools, library_writing
from open_webui.test.unit.test_library_api import PDF, setup, upload  # noqa: F401
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.utils.library import groups, writing_sharing

WORKSPACE_QUOTA = 1024**2
INVITATIONS = "/library/tex/projects/invitations"


async def accept_writing_invitation(http, project_url):
    pending = (await http.get(INVITATIONS)).json()["items"]
    invitation = next(item for item in pending if item["project_id"] == project_url.rsplit("/", 1)[1])
    response = await http.post(f"{INVITATIONS}/{invitation['id']}/accept")
    assert response.json() == {"project_id": invitation["project_id"], "status": "accepted"}


@pytest.fixture
def writing(lab, monkeypatch):
    monkeypatch.setattr(library_writing, "get_db", lab.db)
    monkeypatch.setattr(library_tex_tools, "get_db", lab.db)

    def writing_bytes(user_id):
        with lab.db() as db:
            return personal_writing_bytes(db, user_id)

    async def workspace_storage(_request, user, roots, *, service_auth=False):
        sizes = {root: sum(map(len, files.values())) for (owner, root), files in lab.files.items() if owner == str(user.id)}
        scopes = {root: {"used_bytes": sizes.get(root, 0), "quota_used_bytes": sizes.get(root, 0),
                         "active_bytes": sizes.get(root, 0), "deleted_bytes": 0} for root in roots}
        return {"quota_bytes": WORKSPACE_QUOTA, "quota_used_bytes": sum(sizes.values()), "scopes": scopes, "exempt_roots": []}
    monkeypatch.setattr(agent_files, "workspace_storage_batch", workspace_storage)
    monkeypatch.setattr(agent_files, "workspace_writing_bytes", writing_bytes)
    return lab


@pytest.fixture
def compile_broker(monkeypatch, tmp_path):
    staging = tmp_path / "tex"
    (staging / "previews").mkdir(parents=True)
    broker = SimpleNamespace(image_id="tex-image", pdf=b"%PDF-test", staged=[], lint=AsyncMock(return_value={"items": []}))

    async def compile_job(job, entry):
        sources = job / "sources"
        broker.staged.append((entry, {str(path.relative_to(sources)): path.read_bytes()
                                     for path in sources.rglob("*") if path.is_file()}))
        (job / "output" / "result.json").write_text('{"pdf": true}')
        (job / "output" / "result.pdf").write_bytes(broker.pdf)
        (job / "output" / "result.synctex.gz").write_bytes(b"\x1f\x8b")
        return {"image_id": broker.image_id}

    broker.compile = AsyncMock(side_effect=compile_job)

    async def request(method, endpoint, payload=None):
        if (method, endpoint) == ("POST", "/jobs"):
            job_id = uuid.uuid4().hex
            (staging / job_id / "sources").mkdir(parents=True)
            (staging / job_id / "output").mkdir()
            return {"job_id": job_id}
        if (method, endpoint) == ("POST", "/compile"):
            return await broker.compile(staging / payload["job_id"], payload["entry"])
        if (method, endpoint) == ("POST", "/sync"):
            assert (staging / "previews" / f"{payload['key']}.synctex.gz").read_bytes() == b"\x1f\x8b"
            matches = [{"page": 1, "x": 135.5, "y": 165.2}] if payload["direction"] == "view" else [
                {"path": "unavailable.tex", "line": 7}, {"path": "main.tex", "line": 3},
            ]
            return {"matches": matches}
        if (method, endpoint) == ("GET", "/image"):
            return {"image_id": broker.image_id}
        assert method == "DELETE" and endpoint.startswith("/jobs/")
        shutil.rmtree(staging / endpoint.removeprefix("/jobs/"))

    broker.request = AsyncMock(side_effect=request)
    monkeypatch.setattr(library_tex_tools, "TEX_STAGING_DIR", staging)
    monkeypatch.setattr(library_tex_tools, "broker_request", broker.request)
    monkeypatch.setattr(library_tex_tools, "run_lint", broker.lint)
    yield broker
    assert list(staging.iterdir()) == [staging / "previews"]
    assert all(item.name.endswith((".synctex.gz", ".log")) or item.name.startswith("compiled-")
               for item in (staging / "previews").iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_executor", [False, True])
async def test_personal_and_group_storage_share_totals_without_double_counting(writing, monkeypatch, legacy_executor):
    if legacy_executor:
        batch = agent_files.workspace_storage_batch

        async def legacy_batch(*args):
            physical = await batch(*args)
            for scope in physical["scopes"].values():
                del scope["quota_used_bytes"]
            return physical

        monkeypatch.setattr(agent_files, "workspace_storage_batch", legacy_batch)

    writing.app.include_router(agent_files.router, prefix="/workspace")
    monkeypatch.setattr(agent_files, "_overview_sources", lambda _: ([], [], {"stored_bytes": 0}))
    monkeypatch.setattr(agent_files, "_existing_chat_roots", AsyncMock(return_value=set()))
    base = "/library/tex/projects"
    async with client(writing) as http:
        paper = await upload(http)
        personal = (await http.post(base, json={"title": "Personal"})).json()
        project = (await http.post(base, json={"title": "Group", "group_id": "lab"})).json()
        writing.files[("alice", "workspace")] = {"other.txt": b"other files"}
        other_bytes = len(b"other files")
        total = len(PDF) + personal["size_bytes"] + other_bytes
        personal_usage = (await http.get("/library/storage")).json()
        assert personal_usage == {
            "library_bytes": len(PDF), "library_counted": True, "other_bytes": None if legacy_executor else other_bytes,
            "writing_bytes": personal["size_bytes"], "quota_used_bytes": total,
            "quota_bytes": WORKSPACE_QUOTA, "available_bytes": WORKSPACE_QUOTA - total,
        }
        overview = (await http.get("/workspace/overview")).json()
        for key in ("quota_used_bytes", "quota_bytes", "available_bytes"):
            assert overview[key] == personal_usage[key]
        assert (await http.get(base)).json()["storage"]["used_bytes"] == total
        share = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})
        assert share.status_code == 200, share.text
        act(writing, "bob")
        quota = (await http.get("/library/storage?group_id=lab")).json()
        group = (await http.get("/library/groups")).json()["items"][0]
        assert [item["id"] for item in (await http.get(base + "?group_id=lab")).json()["items"]] == [project["id"]]
        assert quota["writing_bytes"] == project["size_bytes"]
        assert quota["quota_used_bytes"] == group["storage_used"] == len(PDF) + project["size_bytes"]
        assert (await http.get("/library/storage")).json()["quota_used_bytes"] == 0
        act(writing, "carol")
        assert (await http.get("/library/storage?group_id=lab")).status_code == 404


@pytest.mark.asyncio
async def test_personal_storage_signals_executor_failure_without_affecting_group(writing, monkeypatch):
    failure = HTTPException(503, "Workspace unavailable")
    monkeypatch.setattr(agent_files, "workspace_storage_batch", AsyncMock(side_effect=failure))
    async with client(writing) as http:
        personal = await http.get("/library/storage")
        assert personal.status_code == 503 and personal.json() == {"detail": failure.detail}
        group = await http.get("/library/storage", params={"group_id": "lab"})
        assert group.status_code == 200 and group.json()["quota_used_bytes"] == 0


@pytest.mark.asyncio
async def test_writing_growth_uses_workspace_remaining_bytes(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Personal"})).json()
        writing.files[("alice", "workspace")] = {"other": b"a" * (WORKSPACE_QUOTA - project["size_bytes"])}
        url = base + "/" + project["id"] + "/files"
        source = project["files"][0]
        assert (await http.put(url, json={**source, "content": source["content"] + "x"})).status_code == 413
        assert (await http.put(url, json={**source, "content": ""})).status_code == 200
        assert (await http.get("/library/storage")).json()["available_bytes"] == 0


@pytest.mark.asyncio
async def test_invitation_file_edit_and_membership_revocation(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        personal = (await http.post(base, json={"title": "Personal"})).json()
        project = (await http.post(base, json={"title": "Group", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        personal_listing = (await http.get(base)).json()
        assert [p["id"] for p in personal_listing["items"]] == [personal["id"]]
        assert personal_listing["storage"]["source_bytes"] == personal["size_bytes"]
        assert (await http.put(url + "/members", json={"user_ids": ["carol"]})).status_code == 422
        act(writing, "root", "admin")
        assert (await http.get(url)).json()["editable"] is False
        assert (await http.get(url + "/source.zip")).status_code == 200
        assert [item["id"] for item in (await http.get(base + "?group_id=lab")).json()["items"]] == [project["id"]]
        act(writing, "alice")
        invited = await http.put(url + "/members", json={"user_ids": ["bob", "alice", "bob"]})
        assert invited.json()["members"] == ["bob"]
        assert (await http.get(url + "/members")).json() == {"members": ["bob"], "candidates": [
            {"user_id": "bob", "name": "Bob"}, {"user_id": "root", "name": "Root"},
        ]}
        act(writing, "bob")
        assert (await http.get(url)).json()["editable"] is False
        await accept_writing_invitation(http, url)
        assert (await http.delete(url)).status_code == 403
        assert (await http.get(f"{base}/{personal['id']}")).status_code == 404
        assert (await http.get(f"{base}/{personal['id']}/source.zip")).status_code == 404
        response = await http.get(base, params={"group_id": "lab", "include_storage": "false"})
        listing = response.json()
        assert "storage" not in listing
        assert listing["items"] == [{
            "id": project["id"], "title": "Group", "owner_id": "alice", "owner_name": "Alice",
            "group_id": "lab", "size_bytes": project["size_bytes"], "updated_at": project["updated_at"],
            "shared": True, "shared_with": [{"user_id": "bob", "name": "Bob"}], "deleted_at": None,
        }]
        archive = await http.get(url + "/source.zip")
        assert archive.status_code == 200
        with ZipFile(BytesIO(archive.content)) as bundle:
            assert bundle.read("main.tex") == project["files"][0]["content"].encode()
        assert (await http.patch(url, json={"title": "Unauthorized"})).status_code == 403
        assert (await http.get(url + "/members")).status_code == 403
        assert (await http.put(url + "/members", json={"user_ids": []})).status_code == 403
        chapter = {"path": "sections/引言.tex", "content": "研究", "revision": 0}
        saved = await http.put(url + "/files", json=chapter)
        assert saved.json()["revision"] == 1 and saved.json()["size_bytes"] == project["size_bytes"] + 6
        assert (await http.get(base + "?group_id=lab")).json()["storage"]["source_bytes"] == saved.json()["size_bytes"]
        with writing.db() as db:
            assert groups.storage_used(db, "lab") == saved.json()["size_bytes"]
            db.query(GroupMember).filter_by(group_id="lab", user_id="bob").delete()
            db.commit()
        assert (await http.get(url)).status_code == 404
        assert (await http.get(url + "/source.zip")).status_code == 404
        with writing.db() as db:
            db.add(GroupMember(id="bob-new-membership", user_id="bob", group_id="lab", created_at=10, updated_at=10))
            db.commit()
        assert (await http.get(url)).json()["editable"] is False
        assert (await http.put(url + "/files", json={**chapter, "revision": 1})).status_code == 403
        act(writing, "alice")
        assert (await http.get(base, params={"group_id": "lab"})).json()["items"][0]["shared_with"] == []
        assert (await http.get(url)).json()["shared_with"] == []
        assert (await http.delete(url)).json()["deleted"]
        with writing.db() as db:
            assert groups.storage_used(db, "lab") == saved.json()["size_bytes"]
        assert (await http.delete(url + "/trash")).json()["deleted"]
        with writing.db() as db:
            assert groups.storage_used(db, "lab") == 0


@pytest.mark.asyncio
async def test_group_project_requires_current_account_and_membership_for_every_writer(writing):
    base = "/library/tex/projects"
    with writing.db() as db:
        groups.set_main_manager(db, "lab", "root", "root")
        db.commit()
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url, source = f"{base}/{project['id']}", project["files"][0]
        edit = {**source, "content": "updated"}
        assert project["editable"] is True
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"], "viewer_ids": ["bob"]})).is_success
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        assert (await http.get(url)).json()["editable"] is False
        assert (await http.put(url + "/files", json=edit)).status_code == 403
        assert (await http.post(url + "/annotations", json={**source, "start": 0, "end": 1, "content": "note"})).status_code == 403
        assert (await http.put(url + "/history/1/tag", json={"path": source["path"], "tag": "label"})).status_code == 403
        with writing.db() as db:
            row = db.get(WritingProject, project["id"])
            assert library_writing._project_permissions(db, row, ["alice", "bob", "carol", "root"]) == {
                "alice": True, "bob": False, "root": True,
            }
            db.get(User, "root").role = "pending"
            db.query(GroupMember).filter_by(user_id="alice", group_id="lab").delete()
            db.commit()
        for uid in ("alice", "root"):
            act(writing, uid)
            assert (await http.get(url)).status_code == 404
            assert (await http.put(url + "/files", json=edit)).status_code == 404
        with writing.db() as db:
            file = db.get(WritingFile, (project["id"], source["path"]))
            assert (file.revision, library_writing.writing_content(db, file.blob_hash)) == (source["revision"], source["content"])
            assert db.query(WritingAnnotation).filter_by(project_id=project["id"]).count() == 0
            assert db.query(WritingChange).filter_by(project_id=project["id"]).count() == 1


@pytest.mark.asyncio
async def test_writing_annotations_follow_project_permissions_and_saved_source(writing):
    base = "/library/tex/projects"
    with writing.db() as db:
        groups.set_main_manager(db, "lab", "root", "root")
        db.commit()

    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Lab draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        annotations = url + "/annotations"
        source = (await http.put(url + "/files", json={"path": "chapter.tex", "revision": 0,
                                                       "content": "A\r\n\U0001f642\u4e2d\u6587"})).json()
        form = {"path": "chapter.tex", "revision": source["revision"], "start": 1, "end": 6, "content": "Clarify this"}
        for invalid in ({"start": 4}, {"end": 99}, {"start": 6}, {"content": "  "}):
            assert (await http.post(annotations, json={**form, **invalid})).status_code == 422
        owner_note = (await http.post(annotations, json=form)).json()
        assert (await http.get(url)).json()["annotation_counts"] == {"chapter.tex": 1}
        assert owner_note == {**form, "id": owner_note["id"], "quote": "\r\n\U0001f642\u4e2d", "user_id": "alice",
                              "user_name": "Alice", "created_at": owner_note["created_at"]}

        act(writing, "bob")
        assert (await http.get(annotations, params={"path": "chapter.tex"})).json() == {"items": [owner_note]}
        assert (await http.get(annotations, params={"path": "main.tex"})).json() == {"items": []}
        assert (await http.post(annotations, json=form)).status_code == 403
        owner_note_url = f"{annotations}/{owner_note['id']}"
        assert (await http.delete(owner_note_url)).status_code == 403

        act(writing, "carol")
        assert (await http.get(annotations)).status_code == 404
        assert (await http.post(annotations, json=form)).status_code == 404
        assert (await http.delete(owner_note_url)).status_code == 404

        act(writing, "root", "admin")
        pi_note = (await http.post(annotations, json=form)).json()
        assert pi_note["user_id"] == "root"
        assert (await http.get(url)).json()["annotation_counts"] == {"chapter.tex": 2}
        assert (await http.delete(owner_note_url)).status_code == 403
        assert (await http.delete(f"{annotations}/{pi_note['id']}")).json() == {"deleted": True}
        assert (await http.get(url)).json()["annotation_counts"] == {"chapter.tex": 1}

        act(writing, "alice")
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        member_note = (await http.post(annotations, json=form)).json()
        assert member_note["user_id"] == "bob"
        member_note_url = f"{annotations}/{member_note['id']}"
        assert (await http.put(url + "/files", json={"path": form["path"], "revision": source["revision"],
                                                       "content": "Edited source"})).is_success
        assert (await http.post(annotations, json=form)).status_code == 409
        assert {item["id"]: item for item in (await http.get(annotations)).json()["items"]} == {
            owner_note["id"]: owner_note, member_note["id"]: member_note,
        }

        act(writing, "alice")
        assert (await http.delete(member_note_url)).status_code == 403
        assert (await http.put(url + "/members", json={"user_ids": []})).is_success
        act(writing, "bob")
        assert (await http.delete(member_note_url)).status_code == 403
        assert (await http.get(annotations)).is_success

        act(writing, "alice")
        assert (await http.delete(url)).is_success
        assert (await http.get(annotations)).status_code == 404
        assert (await http.post(url + "/restore")).is_success
        assert len((await http.get(annotations)).json()["items"]) == 2
        assert (await http.delete(url)).is_success
        assert (await http.delete(url + "/trash")).is_success
        with writing.db() as db:
            assert db.query(WritingAnnotation).filter_by(project_id=project["id"]).count() == 0


@pytest.mark.asyncio
async def test_personal_writing_annotations_require_current_account_grant(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Personal draft"})).json()
        url = f"{base}/{project['id']}"
        annotations = url + "/annotations"
        form = {"path": "main.tex", "revision": project["files"][0]["revision"], "start": 0, "end": 1,
                "content": "Personal annotation"}
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        annotation = (await http.post(annotations, json=form)).json()
        assert annotation["user_id"] == "bob"
        assert (await http.get(annotations)).json() == {"items": [annotation]}
        assert (await http.delete(f"{annotations}/{annotation['id']}")).json() == {"deleted": True}
        act(writing, "alice")
        assert (await http.put(url + "/sharing", json={"user_ids": []})).is_success
        act(writing, "bob")
        assert (await http.get(annotations)).status_code == 404
        assert (await http.post(annotations, json=form)).status_code == 404


@pytest.mark.asyncio
async def test_owner_renames_without_loading_sources_and_legacy_project_uses_current_nickname(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft"})).json()
        url = f"{base}/{project['id']}"
        with writing.db() as db:
            db.get(WritingProject, project["id"]).updated_at = 1
            db.get(User, "alice").name = "New nickname"
            db.commit()
        listed = (await http.get(base, params={"include_storage": "false"})).json()["items"]
        assert listed[0]["owner_name"] == "New nickname"
        assert listed[0]["updated_at"] == 1
        assert (await http.patch(url, json={"title": "  "})).status_code == 422
        renamed = await http.patch(url, json={"title": "  New title  "})
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "New title" and renamed.json()["updated_at"] > 1
        assert (await http.get(base, params={"include_storage": "false"})).json()["items"] == [
            {**listed[0], **renamed.json()}
        ]
        assert (await http.get(url)).json()["files"] == project["files"]


@pytest.mark.asyncio
async def test_clone_writing_projects_reuses_current_blobs_and_scope_permissions(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        original = (await http.post(base, json={"title": "Report", "group_id": "lab"})).json()
        url = f"{base}/{original['id']}"
        source = original["files"][0]
        current = {**source, "content": source["content"] + "\n% current"}
        assert (await http.put(url + "/files", json=current)).status_code == 200
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).status_code == 200
        with writing.db() as db:
            blobs = db.query(WritingBlob).count()
            used = groups.storage_used(db, "lab")
        act(writing, "root", "admin")
        assert (await http.post(url + "/clone")).status_code == 403
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        response = await http.post(url + "/clone")
        assert response.status_code == 200, response.text
        clone = response.json()
        assert (clone["title"], clone["group_id"], clone["owner_id"], clone["shared"]) == ("Report - (1)", "lab", "bob", False)
        copied_url = f"{base}/{clone['id']}"
        copied = (await http.get(copied_url)).json()
        assert copied["files"] == [{**current, "revision": 1, "size_bytes": len(current["content"].encode())}]
        assert copied["members"] == []
        assert (await http.post(copied_url + "/clone")).json()["title"] == "Report - (2)"
        with writing.db() as db:
            assert db.query(WritingBlob).count() == blobs
            assert groups.storage_used(db, "lab") == used
        assert (await http.put(copied_url + "/files", json={**current, "content": "new copy text"})).status_code == 200
        assert (await http.get(url)).json()["files"][0]["content"] == current["content"]
        act(writing, "alice")
        assert (await http.get(copied_url)).json()["editable"] is False
        personal = (await http.post(base, json={"title": "New Chat"})).json()
        personal_url = f"{base}/{personal['id']}"
        personal_copy = (await http.post(personal_url + "/clone")).json()
        assert (personal_copy["title"], personal_copy["group_id"]) == ("New Chat - (1)", None)
        assert (await http.get(base)).json()["storage"]["source_bytes"] == personal["size_bytes"]
        assert (await http.delete(personal_url)).status_code == 200
        assert (await http.post(personal_url + "/clone")).status_code == 404


@pytest.mark.asyncio
async def test_revision_conflicts_quota_and_paths(writing, monkeypatch):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}/files"
        main = project["files"][0]
        responses = await asyncio.gather(*[http.put(url, json={**main, "content": text}) for text in ("first", "second")])
        assert sorted(response.status_code for response in responses) == [200, 409]
        winning = next(response.json() for response in responses if response.status_code == 200)
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", winning["size_bytes"] + 5)
        extra = {"revision": 0, "path": "data.csv", "content": "论文"}
        assert (await http.put(url, json=extra)).status_code == 413
        assert (await http.put(url, json={**extra, "content": "\0"})).status_code == 422
        for path in ("../main.tex", "/abs.tex", ".latexmkrc", "chapter//part.tex", "tex"):
            assert (await http.put(url, json={**extra, "path": path})).status_code == 422
        assert (await http.put(url, json={**extra, "path": "main.tex/part.tex"})).status_code == 409
        snapshot = (await http.get(f"{base}/{project['id']}")).json()
        assert snapshot["files"] == [{k: winning[k] for k in main}]
        assert snapshot["size_bytes"] == winning["size_bytes"]


@pytest.mark.asyncio
async def test_editor_renames_and_deletes_nested_writing_paths_atomically(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        edit = url + "/files"
        sources = {"draft_one/chapters/results.tex": "Results", "draftXone/keep.tex": "Other",
                   "Draft_One/keep.tex": "Title case"}
        for path, content in sources.items():
            assert (await http.put(edit, json={"path": path, "revision": 0, "content": content})).is_success
        figure_path = "draft_one/figures/plot.pdf"
        assert (await http.put(url + "/figures", data={"path": figure_path, "revision": "0"},
                               files={"file": ("plot.pdf", PDF)})).is_success
        assert (await http.post(url + "/folders", json={"path": "draft_one/empty"})).is_success
        rename = {"path": "draft_one", "new_path": "archive", "revisions": {next(iter(sources)): 1, figure_path: 1}}
        delete = {"path": "archive", "revisions": {"archive/chapters/results.tex": 1, "archive/figures/plot.pdf": 1}}
        act(writing, "bob")
        assert (await http.patch(edit, json=rename)).status_code == 403
        assert (await http.request("DELETE", edit, json=delete)).status_code == 403
        assert (await http.post(url + "/folders", json={"path": "another"})).status_code == 403
        act(writing, "alice")
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        before = (await http.get(url)).json()
        for payload in ({**rename, "revisions": {figure_path: 1}}, {**rename, "new_path": "draftXone"},
                        {**rename, "new_path": "main.tex/archive"}, {**rename, "new_path": "draft_one/inside"}):
            response = await http.patch(edit, json=payload)
            assert response.status_code == 409, response.text
            assert (await http.get(url)).json() == before
        renamed = await http.patch(edit, json=rename)
        assert renamed.is_success, renamed.text
        snapshot = renamed.json()
        assert snapshot["size_bytes"] == before["size_bytes"]
        assert snapshot["folders"] == ["archive/empty"]
        assert {source["path"] for source in snapshot["files"]} == {
            "main.tex", "archive/chapters/results.tex", "draftXone/keep.tex", "Draft_One/keep.tex",
        }
        figure, = snapshot["figures"]
        assert (await http.get(url + "/figures", params={"path": figure["path"], "revision": figure["revision"]})).content == PDF
        stale = await http.request("DELETE", edit, json={**delete, "revisions": {"archive/chapters/results.tex": 2}})
        assert stale.status_code == 409
        assert (await http.get(url)).json() == snapshot
        removed = await http.request("DELETE", edit, json=delete)
        assert removed.is_success, removed.text
        remaining = removed.json()
        assert remaining["folders"] == remaining["figures"] == []
        assert {source["path"] for source in remaining["files"]} == {"main.tex", "draftXone/keep.tex", "Draft_One/keep.tex"}
        assert remaining["size_bytes"] == before["size_bytes"] - len(PDF) - len("Results")


@pytest.mark.asyncio
async def test_rename_preserves_history_and_annotations_when_reusing_a_path(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft"})).json()
        url = f"{base}/{project['id']}"
        edit = url + "/files"
        assert (await http.put(edit, json={"path": "draft/chapter.tex", "revision": 0, "content": "first"})).is_success
        note = await http.post(url + "/annotations", json={"path": "draft/chapter.tex", "revision": 1,
                                                          "start": 0, "end": 5, "content": "Review"})
        assert note.is_success, note.text
        assert (await http.put(edit, json={"path": "draft/chapter.tex", "revision": 1, "content": "second"})).is_success
        assert (await http.put(edit, json={"path": "target.tex", "revision": 0, "content": "previous"})).is_success
        assert (await http.request("DELETE", edit, json={"path": "target.tex", "revisions": {"target.tex": 1}})).is_success
        path = {"path": "target.tex"}
        renamed = await http.patch(edit, json={"path": "draft/chapter.tex", "new_path": "target.tex",
                                              "revisions": {"draft/chapter.tex": 2}})
        assert renamed.is_success, renamed.text
        assert renamed.json()["folders"] == ["draft"]
        assert (await http.get(edit, params=path)).json() == {
            **path, "revision": 3, "content": "second", "size_bytes": len("second".encode())
        }
        assert (await http.get(url + "/history/1", params=path)).json()["content"] == "previous"
        assert (await http.get(url + "/history/2", params=path)).json()["content"] == "first"
        assert (await http.get(url + "/annotations", params=path)).json()["items"] == [{**note.json(), **path, "revision": 2}]
        assert (await http.get(url + "/history", params={"path": "draft/chapter.tex"})).json()["items"] == []
        assert (await http.put(edit, json={**path, "revision": 1, "content": "stale target"})).status_code == 409
        original = {"path": "draft/chapter.tex", "revision": 2, "content": "stale source"}
        assert (await http.put(edit, json=original)).status_code == 409
        recreation = await http.put(edit, json={**original, "revision": 0, "content": "new file"})
        assert recreation.is_success, recreation.text
        assert recreation.json()["revision"] == 3


@pytest.mark.asyncio
async def test_folder_download_preserves_subtree_and_reader_access(writing, monkeypatch, tmp_path):
    monkeypatch.setattr(library_writing, "DATA_DIR", str(tmp_path))
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Group", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        sources = {"draft/draft_one/chapters/results.tex": "Results 最新",
                   "draft/draftXone/keep.tex": "Sibling", "draft/Draft_one/keep.tex": "Other case",
                   "draft/draft_one/deleted.tex": "Deleted"}
        for path, content in sources.items():
            assert (await http.put(url + "/files", json={"path": path, "revision": 0, "content": content})).is_success
        figure_path = "draft/draft_one/figures/plot.pdf"
        assert (await http.put(url + "/figures", data={"path": figure_path, "revision": "0"},
                               files={"file": ("plot.pdf", PDF)})).is_success
        assert (await http.post(url + "/folders", json={"path": "draft/draft_one/空目录"})).is_success
        assert (await http.request("DELETE", url + "/files", json={"path": "draft/draft_one/deleted.tex",
                                   "revisions": {"draft/draft_one/deleted.tex": 1}})).is_success

        act(writing, "bob")
        assert (await http.get(url)).json()["editable"] is False
        response = await http.get(url + "/source.zip", params={"path": "draft/draft_one"})
        assert response.status_code == 200, response.text
        assert response.headers["content-disposition"].endswith("draft_one.zip")
        with ZipFile(BytesIO(response.content)) as archive:
            assert set(archive.namelist()) == {
                "draft_one/", "draft_one/chapters/results.tex", "draft_one/figures/plot.pdf", "draft_one/空目录/",
            }
            assert archive.read("draft_one/chapters/results.tex").decode() == "Results 最新"
            assert archive.read("draft_one/figures/plot.pdf") == PDF
        empty = await http.get(url + "/source.zip", params={"path": "draft/draft_one/空目录"})
        assert empty.status_code == 200
        with ZipFile(BytesIO(empty.content)) as archive:
            assert archive.namelist() == ["空目录/"]
        for path in ("missing", "main.tex", "draft/draft_one/deleted.tex"):
            assert (await http.get(url + "/source.zip", params={"path": path})).status_code == 404
        assert (await http.get(url + "/source.zip", params={"path": "../draft"})).status_code == 422
        whole = await http.get(url + "/source.zip")
        with ZipFile(BytesIO(whole.content)) as archive:
            assert "main.tex" in archive.namelist()
            assert archive.read("draft/draftXone/keep.tex") == b"Sibling"
        act(writing, "carol")
        assert (await http.get(url + "/source.zip", params={"path": "draft/draft_one"})).status_code == 404
        assert not list(tmp_path.glob("writing-*.zip"))


@pytest.mark.asyncio
async def test_empty_writing_folders_survive_clone_and_zip_roundtrip(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft"})).json()
        url = f"{base}/{project['id']}"
        created = await http.post(url + "/folders", json={"path": "draft/empty.tex"})
        assert created.is_success, created.text
        assert created.json()["folders"] == ["draft/empty.tex"]
        assert (await http.put(url + "/files", json={"path": "draft/empty.tex", "revision": 0, "content": ""})).status_code == 409
        moved = await http.patch(url + "/files", json={"path": "draft", "new_path": "appendix", "revisions": {}})
        assert moved.is_success, moved.text
        assert moved.json()["folders"] == ["appendix/empty.tex"]
        removed = await http.request("DELETE", url + "/files", json={"path": "main.tex", "revisions": {"main.tex": 1}})
        assert removed.is_success, removed.text
        assert removed.json()["size_bytes"] == 0 and removed.json()["entry"] is None
        clone = await http.post(url + "/clone")
        assert clone.is_success, clone.text
        assert (await http.get(f"{base}/{clone.json()['id']}")).json()["folders"] == ["appendix/empty.tex"]
        archive = await http.get(url + "/source.zip")
        with ZipFile(BytesIO(archive.content)) as sources:
            assert sources.namelist() == ["appendix/empty.tex/"]
        imported = await http.post(base + "/import", files={"file": ("Draft.zip", archive.content)})
        assert imported.is_success, imported.text
        assert imported.json()["folders"] == ["appendix/empty.tex"]
        assert imported.json()["size_bytes"] == 0 and imported.json()["entry"] is None


@pytest.mark.asyncio
async def test_create_from_catalog_in_each_scope(writing, monkeypatch):
    base = "/library/tex/projects"
    async with client(writing) as http:
        templates = (await http.get(base + "/templates")).json()["items"]
        ids = [item["id"] for item in templates]
        assert ids[:3] == ["blank", "ieee-journal", "ieee-conference"] and len(ids) == len(set(ids))
        for item in templates:
            assert "files" not in item
            if item["id"] != "blank":
                assert date.fromisoformat(item["updated_at"]) <= date.today()
        for mode, scope in (("journal", {}), ("conference", {"group_id": "lab"})):
            form = {"title": "Paper", "template_id": f"ieee-{mode}", **scope}
            response = await http.post(base, json=form)
            assert response.status_code == 200
            project = response.json()
            files = {file["path"]: file["content"] for file in project["files"]}
            assert set(files) == {"main.tex", "references.bib"}
            assert rf"\documentclass[{mode}]{{IEEEtran}}" in files["main.tex"]
            assert r"\bibliography{references}" in files["main.tex"]
            assert project["size_bytes"] == sum(len(content.encode()) for content in files.values())
            listed = (await http.get(base, params=scope)).json()
            assert listed["storage"]["source_bytes"] == project["size_bytes"]
        reserved = listed["storage"]["source_bytes"]
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", reserved + 1)
        assert (await http.post(base, json={**form, "template_id": "blank"})).status_code == 413
        assert (await http.post(base, json=form)).status_code == 200
        assert (await http.get(base, params=scope)).json()["storage"]["source_bytes"] == reserved
        assert (await http.post(base, json={"title": "Paper", "template_id": "../foo"})).status_code == 422
        assert len((await http.get(base, params=scope)).json()["items"]) == 2


@pytest.mark.asyncio
async def test_move_personal_project_requires_owner_and_group_membership(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        personal = (await http.post(base, json={"title": "Move to lab"})).json()
        url = f"{base}/{personal['id']}"
        request = {"group_id": "lab"}
        act(writing, "bob")
        assert (await http.patch(url + "/group", json=request)).status_code == 404

        act(writing, "carol")
        outside = (await http.post(base, json={"title": "Outside the lab"})).json()
        denied = await http.patch(f"{base}/{outside['id']}/group", json=request)
        assert denied.status_code == 404

        act(writing, "alice")
        assert (await http.patch(url + "/group", json=request)).json() == {"id": personal["id"], "group_id": "lab"}
        assert (await http.get(base)).json()["items"] == []
        group_listing = (await http.get(base, params=request)).json()
        assert [item["id"] for item in group_listing["items"]] == [personal["id"]]
        assert (await http.get(url)).json()["files"] == personal["files"]
        assert (await http.get("/library/storage")).json()["writing_bytes"] == 0
        assert (await http.get("/library/storage", params={"group_id": "lab"})).json()["writing_bytes"] == personal["size_bytes"]

        act(writing, "bob")
        assert (await http.get(url)).json()["editable"] is False


@pytest.mark.asyncio
async def test_account_share_loses_access_after_move_outside_common_group(writing, compile_broker):
    base = "/library/tex/projects"
    with writing.db() as db:
        db.add(Group(id="other-lab", user_id="root", name="Other lab", data={"library": {"enabled": True}}))
        for uid in ("alice", "carol", "root"):
            db.add(GroupMember(id=f"other-{uid}", user_id=uid, group_id="other-lab", created_at=10, updated_at=10))
        db.add(LibraryGroupMember(id="other-manager", user_id="root", group_id="other-lab", role="manager",
                                  profile={}, created_at=10, updated_at=10))
        db.commit()
    async with client(writing) as http:
        personal = (await http.post(base, json={"title": "Joint draft"})).json()
        project_id = personal["id"]
        url = f"{base}/{project_id}"
        assert (await http.put(url + "/sharing", json={"user_ids": ["*"]})).status_code == 422
        assert (await http.put(url + "/sharing", json={"user_ids": ["carol"]})).json() == {"members": ["carol"]}
        assert (await http.get(url + "/sharing")).json()["members"] == ["carol"]
        act(writing, "carol")
        assert (await http.get(base)).json()["items"] == []
        assert (await http.get(url)).status_code == 404
        await accept_writing_invitation(http, url)
        assert [row["id"] for row in (await http.get(base)).json()["items"]] == [project_id]
        snapshot = (await http.get(url)).json()
        assert snapshot["editable"] and snapshot["group_id"] is None
        assert (await http.put(url + "/sharing", json={"user_ids": []})).status_code == 403
        source = snapshot["files"][0]
        edited = {**source, "content": "Carol's personal project edit"}
        writing.files[("alice", "workspace")] = {"full": b"x" * WORKSPACE_QUOTA}
        assert (await http.put(url + "/files", json=edited)).status_code == 413
        writing.files.clear()
        response = await http.put(url + "/files", json=edited)
        assert response.status_code == 200, response.text
        assert (await http.get(base)).json()["storage"]["source_bytes"] == 0
        act(writing, "alice")
        assert len((await http.get(base)).json()["items"]) == 1
        assert (await http.get(base)).json()["storage"]["source_bytes"] == len(source["content"].encode()) + len(edited["content"].encode())
        assert (await http.get(url)).json()["files"][0]["content"] == edited["content"]
        with writing.db() as db:
            groups.set_main_manager(db, "lab", "root", "root")
            db.commit()
        assert (await http.patch(url + "/group", json={"group_id": "lab"})).status_code == 200
        assert (await http.get(base)).json()["items"] == []
        act(writing, "carol")
        assert (await http.get(base)).json()["items"] == []
        assert (await http.get(base, params={"group_id": "lab"})).status_code == 404
        assert (await http.get(url)).status_code == 404
        assert (await http.put(url + "/files", json={**source, "content": "Carol after move"})).status_code == 404
        act(writing, "root", "admin")
        source = (await http.get(url)).json()["files"][0]
        assert (await http.put(url + "/files", json={**source, "content": "PI edit"})).status_code == 200
        assert (await http.put(url + "/sharing", json={"user_ids": []})).status_code == 403
        act(writing, "bob")
        assert (await http.get(base)).json()["items"] == []
        assert [row["id"] for row in (await http.get(base, params={"group_id": "lab"})).json()["items"]] == [project_id]
        snapshot = (await http.get(url)).json()
        assert snapshot["editable"] is False
        current = snapshot["files"][0]
        assert current["content"] == "PI edit"
        assert (await http.put(url + "/files", json={**current, "content": "denied"})).status_code == 403
        compiled = await http.post(url + "/tools/compile", json={"revisions": {current["path"]: current["revision"]}})
        assert compiled.content == b"%PDF-test"
        act(writing, "alice")
        assert (await http.put(url + "/sharing", json={"user_ids": []})).status_code == 200
        act(writing, "carol")
        assert (await http.get(base)).json()["items"] == []
        assert (await http.get(url)).status_code == 404
        assert (await http.post(url + "/tools/compile", json={"revisions": {current["path"]: current["revision"]}})).status_code == 404


@pytest.mark.asyncio
async def test_writing_invitation_uses_group_roster_and_recipient_consent(writing, monkeypatch):
    emit = AsyncMock()
    monkeypatch.setattr(library_writing, "emit_to_users", emit)
    base = "/library/tex/projects"
    async with client(writing) as http:
        act(writing, "carol")
        unshared = (await http.post(base, json={"title": "No group"})).json()["id"]
        assert (await http.get(f"{base}/{unshared}/sharing")).json() == {
            "members": [], "candidates": [], "selected": [], "total": 0,
        }

        act(writing, "alice")
        pid = (await http.post(base, json={"title": "Shared draft"})).json()["id"]
        url = f"{base}/{pid}"
        sharing = url + "/sharing"
        with writing.db() as db:
            db.add(Group(id="permissions", user_id="root", name="Permissions", data={"kind": "permission"}))
            for uid in ("alice", "carol"):
                db.add(GroupMember(id=f"permission-{uid}", user_id=uid, group_id="permissions"))
            db.commit()
        first = (await http.get(sharing, params={"limit": 1})).json()
        assert first["total"] == 2 and [item["user_id"] for item in first["candidates"]] == ["bob"]
        second = (await http.get(sharing, params={"limit": 1, "offset": 1})).json()
        assert second["total"] == 2 and [item["user_id"] for item in second["candidates"]] == ["root"]
        assert (await http.get(sharing, params={"query": "CAROL"})).json()["total"] == 0
        assert (await http.get(sharing, params={"query": "%"})).json()["total"] == 0
        assert (await http.put(sharing, json={"user_ids": ["bob", "carol"]})).status_code == 422
        emit.assert_not_called()
        for members in (["bob"], ["bob"], []):
            assert (await http.put(sharing, json={"user_ids": members})).json() == {"members": members}
        assert [call.args for call in emit.await_args_list] == [("writing-invitations", {}, ["bob"])] * 2
        emit.reset_mock()
        assert (await http.put(sharing, json={"user_ids": ["bob"]})).json() == {"members": ["bob"]}
        emit.assert_awaited_once_with("writing-invitations", {}, ["bob"])
        assert (await http.get(base)).json()["items"][0]["shared_with"] == []
        selected = (await http.get(sharing, params={"query": "ROOT@LAB"})).json()
        assert selected["total"] == 1 and selected["selected"] == [
            {"user_id": "bob", "name": "Bob", "email": "bob@lab.test", "status": "pending", "permission": "edit"},
        ]
        assert (await http.get(INVITATIONS)).json()["items"] == []

        act(writing, "bob")
        invite, = (await http.get(INVITATIONS)).json()["items"]
        assert invite["project_id"] == pid and invite["project_title"] == "Shared draft"
        old = f"{INVITATIONS}/{invite['id']}"
        assert (await http.get(url)).status_code == 404
        assert (await http.get(base, params={"include_storage": False})).json()["items"] == []
        act(writing, "carol")
        assert (await http.get(INVITATIONS)).json()["items"] == []
        assert (await http.post(old + "/accept")).status_code == 404
        emit.assert_awaited_once()
        emit.reset_mock()
        act(writing, "bob")
        for _ in range(2):
            assert (await http.post(old + "/reject")).json() == {"project_id": pid, "status": "rejected"}
        decision = {"project_id": pid, "status": "rejected", "project_title": "Shared draft", "name": "Bob"}
        calls = [call.args for call in emit.await_args_list]
        assert len(calls) == 4 and all(calls.count(args) == 2 for args in (
            ("writing-invitations", {"invitation_id": invite["id"]}, ["bob"]),
            ("writing-invitations", {"invitation_id": invite["id"], "decision": decision}, ["alice"]),
        ))

        act(writing, "alice")
        assert (await http.get(sharing)).json()["selected"] == []
        assert (await http.put(sharing, json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        new, = (await http.get(INVITATIONS)).json()["items"]
        assert new["id"] != invite["id"]
        assert (await http.post(old + "/reject")).status_code == 404
        accept = f"{INVITATIONS}/{new['id']}/accept"
        emit.reset_mock()
        decisions = await asyncio.gather(http.post(accept), http.post(accept))
        assert [decision.json() for decision in decisions] == [{"project_id": pid, "status": "accepted"}] * 2
        decision = {"project_id": pid, "status": "accepted", "project_title": "Shared draft", "name": "Bob"}
        calls = [call.args for call in emit.await_args_list]
        assert len(calls) == 4 and all(calls.count(args) == 2 for args in (
            ("writing-invitations", {"invitation_id": new["id"]}, ["bob"]),
            ("writing-invitations", {"invitation_id": new["id"], "decision": decision}, ["alice"]),
        ))
        assert (await http.get(INVITATIONS)).json()["items"] == []
        assert (await http.get(url)).json()["editable"] is True
        assert (await http.get(base)).json()["items"][0]["shared_with"] == [{"user_id": "bob", "name": "Bob"}]
        with writing.db() as db:
            db.query(GroupMember).filter_by(group_id="lab", user_id="alice").delete()
            db.flush()
            db.add(GroupMember(id="alice-rejoined", group_id="lab", user_id="alice"))
            db.commit()
        assert (await http.get(url)).status_code == 404
        assert (await http.post(accept)).status_code == 404


@pytest.mark.asyncio
async def test_read_only_collaborator_can_view_but_not_edit(writing, monkeypatch):
    emit = AsyncMock()
    monkeypatch.setattr(library_writing, "emit_to_users", emit)
    base = "/library/tex/projects"
    async with client(writing) as http:
        act(writing, "alice")
        project = (await http.post(base, json={"title": "Review"})).json()
        url, main = f"{base}/{project['id']}", project["files"][0]
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"], "viewer_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        assert (await http.get(url)).json()["editable"] is False
        save = {**main, "content": "edit", "revision": main["revision"]}
        assert (await http.put(url + "/files", json=save)).status_code == 403
        assert (await http.put(url + "/history/1/tag", json={"path": main["path"], "tag": "v1"})).status_code == 403

        act(writing, "alice")
        assert (await http.get(url + "/sharing")).json()["selected"][0]["permission"] == "read"
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"]})).is_success
        assert (await http.get(url + "/sharing")).json()["selected"][0]["permission"] == "read"
        emit.reset_mock()
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"], "viewer_ids": []})).is_success
        emit.assert_awaited_once_with("writing-invitations", {}, ["bob"])
        assert (await http.get(url + "/sharing")).json()["selected"][0]["permission"] == "edit"
        act(writing, "bob")
        assert (await http.get(url)).json()["editable"] is True
        assert (await http.put(url + "/files", json=save)).is_success


@pytest.mark.asyncio
async def test_writing_invitations_expire_and_removal_reaches_collaborators(writing, monkeypatch):
    emit = AsyncMock()
    monkeypatch.setattr(library_writing, "emit_to_users", emit)
    base = "/library/tex/projects"
    async with client(writing) as http:
        pid = (await http.post(base, json={"title": "Expiring"})).json()["id"]
        url, sharing = f"{base}/{pid}", f"{base}/{pid}/sharing"
        assert (await http.put(sharing, json={"user_ids": ["bob"]})).is_success
        with writing.db() as db:
            db.query(AccessGrant).filter_by(resource_id=pid, principal_id="bob").update(
                {"created_at": int(time.time()) - writing_sharing.INVITE_TTL - 1})
            db.commit()
        act(writing, "bob")
        assert (await http.get(INVITATIONS)).json()["items"] == []

        act(writing, "alice")
        assert (await http.get(sharing)).json()["selected"] == []
        assert (await http.put(sharing, json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        invite, = (await http.get(INVITATIONS)).json()["items"]
        assert invite["expires_at"] > time.time() + writing_sharing.INVITE_TTL - 60
        await accept_writing_invitation(http, url)

        act(writing, "alice")
        emit.reset_mock()
        assert (await http.put(sharing, json={"user_ids": []})).is_success
        emit.assert_awaited_once_with("writing-invitations", {}, ["bob"])
        act(writing, "bob")
        assert (await http.get(url)).status_code == 404

        act(writing, "alice")
        assert (await http.put(sharing, json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        act(writing, "alice")
        emit.reset_mock()
        assert (await http.delete(url)).is_success
        emit.assert_awaited_once_with("writing-invitations", {}, ["bob"])


@pytest.mark.asyncio
async def test_legacy_writing_members_and_grants_require_consent(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        pid = (await http.post(base, json={"title": "Historical", "group_id": "lab"})).json()["id"]
        legacy_pid = (await http.post(base, json={"title": "Historical membership", "group_id": "lab"})).json()["id"]
        with writing.db() as db:
            for uid in ("bob", "carol"):
                db.add(AccessGrant(id=f"old-{uid}", resource_type="library_writing", resource_id=pid,
                                   principal_type="user", principal_id=uid, permission="write",
                                   created_at=db.get(GroupMember, "m-alice").created_at))
            db.add(WritingMember(project_id=legacy_pid, membership_id="m-bob"))
            db.commit()
        for project in (pid, legacy_pid):
            roster = (await http.get(f"{base}/{project}/sharing")).json()
            assert [(item["user_id"], item["status"]) for item in roster["selected"]] == [("bob", "pending")]
        act(writing, "carol")
        assert (await http.get(INVITATIONS)).json()["items"] == []
        assert (await http.get(f"{base}/{pid}")).status_code == 404
        assert (await http.post(INVITATIONS + "/old-carol/accept")).status_code == 404
        act(writing, "bob")
        for project in (pid, legacy_pid):
            url = f"{base}/{project}"
            assert (await http.get(url)).json()["editable"] is False
            await accept_writing_invitation(http, url)
            assert (await http.get(url)).json()["editable"] is True


@pytest.mark.asyncio
async def test_writing_trash_and_history_share_content_until_permanent_deletion(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        duplicate = (await http.post(base, json={"title": "Other", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        main = project["files"][0]
        changed = {**main, "content": "new content"}
        saved = (await http.put(url + "/files", json=changed)).json()
        assert saved["revision"] == 2
        assert (await http.put(url + "/files", json={**changed, "revision": 2})).json()["revision"] == 2
        params = {"path": main["path"]}
        assert (await http.get(url + "/history/1", params=params)).json() == main
        restore = url + "/history/1/restore"
        assert (await http.post(restore, json={**params, "revision": 1})).status_code == 409
        assert (await http.post(restore, json={**params, "revision": 2})).json()["revision"] == 3
        assert (await http.get(url + "/files", params=params)).json() == {**main, "revision": 3}
        history = (await http.get(url + "/history", params=params)).json()["items"]
        assert [item["revision"] for item in history] == [3, 2, 1]
        with writing.db() as db:
            assert db.query(WritingBlob).count() == 2
            assert db.query(WritingRevision).count() == 4
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).status_code == 200
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        act(writing, "alice")
        assert (await http.delete(url + "/trash")).status_code == 404
        assert (await http.delete(url)).status_code == 200
        assert (await http.get(url)).status_code == 404
        assert (await http.get(url + "/history", params=params)).status_code == 404
        trash = {"group_id": "lab", "trashed": "true"}
        items = (await http.get(base, params=trash)).json()["items"]
        assert [item["id"] for item in items] == [project["id"]] and items[0]["deleted_at"] > 0
        assert (await http.get("/library/storage?group_id=lab")).json()["writing_bytes"] == project["size_bytes"] + len(changed["content"])
        act(writing, "bob")
        assert (await http.get(base, params=trash)).json()["items"] == []
        assert (await http.post(url + "/restore")).status_code == 404
        assert (await http.delete(url + "/trash")).status_code == 404
        act(writing, "alice")
        assert (await http.post(url + "/restore")).json() == {"restored": True}
        act(writing, "bob")
        assert (await http.get(url)).json()["members"] == []
        act(writing, "alice")
        assert (await http.delete(url)).status_code == 200
        assert (await http.delete(url + "/trash")).status_code == 200
        assert (await http.get("/library/storage?group_id=lab")).json()["writing_bytes"] == duplicate["size_bytes"]
        with writing.db() as db:
            assert db.query(WritingBlob).count() == 1
            assert db.query(WritingRevision).count() == 1


@pytest.mark.asyncio
async def test_project_history_merges_autosaves_and_keeps_restore_points(writing, monkeypatch):
    base = "/library/tex/projects"
    clock = [1_800_000_000]
    monkeypatch.setattr(library_writing.time, "time", lambda: clock[0])
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url, main = f"{base}/{project['id']}", project["files"][0]
        params = {"path": main["path"]}

        async def save(content, revision):
            return (await http.put(url + "/files", json={**main, "content": content, "revision": revision})).json()["revision"]

        async def history():
            return [item["revision"] for item in (await http.get(url + "/history", params=params)).json()["items"]]

        assert await save("a", 1) == 2 and await save("ab", 2) == 3 and await save("abc", 3) == 4
        assert await history() == [4, 1]
        assert (await http.get(url + "/history/3", params=params)).status_code == 404
        clock[0] += 600
        assert await save("abcd", 4) == 5
        assert (await http.post(url + "/history/1/restore", json={**params, "revision": 5})).json()["revision"] == 6
        assert await save("restored edit", 6) == 7
        assert await history() == [7, 6, 5, 4, 1]
        with writing.db() as db:
            assert db.query(WritingBlob).count() == 4
        assert (await http.get("/library/storage?group_id=lab")).json()["writing_bytes"] == project["size_bytes"] + len("abcabcdrestored edit")
        first = (await http.get(url + "/changes", params={"limit": 2})).json()
        assert [item["action"] for item in first["items"]] == ["edit", "restore"]
        assert first["items"][0]["actors"] == [{"id": "alice", "name": "Alice"}]
        second = (await http.get(url + "/changes", params={"limit": 2, "cursor": first["next_cursor"]})).json()
        assert [(item["action"], item["files"][0]["revision"]) for item in second["items"]] == [("edit", 5), ("edit", 4)]
        merged = second["items"][1]["id"]
        change = (await http.get(url + "/changes/" + merged, params=params)).json()["selected"]
        assert (change["before"], change["after"], change["restore_path"], change["revision"]) == (main["content"], "abc", main["path"], 4)
        assert change["diff"][-1] == "+abc"
        third = (await http.get(url + "/changes", params={"cursor": second["next_cursor"]})).json()
        assert [item["action"] for item in third["items"]] == ["project_created"]
        assert third["next_cursor"] is None

        assert (await http.post(url + "/history/4/restore", json={**params, "revision": 7})).json()["revision"] == 8
        assert (await http.get(url + "/files", params=params)).json()["content"] == "abc"
        assert (await http.put(url + "/history/4/tag", json={**params, "tag": "checkpoint"})).is_success
        checkpoints = (await http.get(url + "/changes")).json()["items"]
        assert [(item["files"][0]["revision"], item["files"][0]["tag"]) for item in checkpoints if item["action"] == "edit"] == [
            (7, None), (5, None), (4, "checkpoint"),
        ]
        assert (await http.get(url + "/changes/" + merged, params=params)).json()["selected"]["after"] == "abc"


@pytest.mark.asyncio
async def test_project_history_edit_groups_follow_author_file_and_time_boundaries(writing, monkeypatch):
    boundary = 1_800_000_000
    clock = [boundary - 1000]
    monkeypatch.setattr(library_writing.time, "time", lambda: clock[0])
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        act(writing, "alice")
        main, other = project["entry"], "notes.tex"

        async def save(path, revision, at):
            clock[0] = boundary + at
            saved = await http.put(url + "/files", json={"path": path, "revision": revision, "content": str(clock[0])})
            assert saved.is_success

        # Autosaves on either side of a ten-minute boundary stay separate revisions and group in the timeline.
        await save(main, 1, -60)
        await save(main, 2, 30)
        await save(other, 0, 700)
        await save(main, 3, 710)
        act(writing, "bob")
        await save(main, 4, 720)

        items = (await http.get(url + "/changes")).json()["items"]
        edits = [item for item in items if item["action"] == "edit"]
        assert [([actor["id"] for actor in item["actors"]], item["files"][0]["path"], item["files"][0]["revision"])
                for item in edits] == [(["alice", "bob"], main, 5), (["alice"], main, 3)]
        merged, grouped = edits
        assert grouped["id"].startswith("edit-") and not merged["id"].startswith("edit-")
        detail = (await http.get(f"{url}/changes/{grouped['id']}")).json()["selected"]
        assert (detail["after"], detail["before"]) == (str(boundary + 30), next(file for file in project["files"] if file["path"] == main)["content"])
        detail = (await http.get(f"{url}/changes/{merged['id']}")).json()["selected"]
        assert (detail["before"], detail["after"]) == (str(boundary + 30), str(boundary + 720))
        joined_across_events = f"edit-{merged['id']}-{grouped['id'].split('-')[-1]}"
        assert (await http.get(f"{url}/changes/{joined_across_events}")).status_code == 404


@pytest.mark.asyncio
async def test_revision_tags_and_comparison(writing, monkeypatch):
    base = "/library/tex/projects"
    clock = [1_800_000_000]
    monkeypatch.setattr(library_writing.time, "time", lambda: clock[0])
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url, main = f"{base}/{project['id']}", project["files"][0]
        params = {"path": main["path"]}
        for revision, content in ((1, "a"), (2, "ab"), (3, "abc")):
            clock[0] += 600
            assert (await http.put(url + "/files", json={**main, "content": content, "revision": revision})).is_success

        tag = url + "/history/3/tag"
        assert (await http.put(tag, json={**params, "tag": " Draft 1 "})).json() == {**params, "revision": 3, "tag": "Draft 1"}
        assert [item["tag"] for item in (await http.get(url + "/history", params=params)).json()["items"]] == [None, "Draft 1", None, None]
        latest = url + "/history/4/tag"
        assert (await http.put(latest, json={**params, "tag": "Final"})).is_success
        change = (await http.get(url + "/changes", params={"limit": 1})).json()["items"][0]
        assert change["files"][0]["tag"] == "Final"
        assert (await http.put(latest, json={**params, "tag": ""})).json()["tag"] is None

        compare = url + "/history/compare"
        assert (await http.get(compare, params={**params, "base": 2, "target": 4})).json()["diff"][2:] == ["@@ -1 +1 @@", "-a", "+abc"]
        current = (await http.get(compare, params={**params, "base": 3})).json()
        assert (current["before"], current["after"], current["too_large"]) == ("ab", "abc", False)
        assert (await http.get(compare, params={**params, "base": 99})).status_code == 404


@pytest.mark.asyncio
async def test_project_history_tracks_legacy_and_reused_paths_across_rename_delete_restore(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        main = project["entry"]
        with writing.db() as db:
            row = db.get(WritingRevision, (project["id"], main, 1))
            row.recorded, row.history_key, row.created_at = False, f"{main}:1", None
            db.query(WritingChange).filter_by(project_id=project["id"]).delete()
            db.commit()
        old = (await http.get(url + "/changes")).json()["items"][0]
        assert (old["action"], old["actors"], old["created_at"]) == ("legacy", [], None)
        assert (await http.post(url + "/folders", json={"path": "drafts"})).is_success
        destination = "drafts/revised.tex"
        assert (await http.put(url + "/files", json={"path": destination, "revision": 0, "content": "Different draft"})).is_success
        assert (await http.request("DELETE", url + "/files", json={"path": destination, "revisions": {destination: 1}})).is_success
        moved = await http.patch(url + "/files", json={"path": main, "new_path": destination, "revisions": {main: 1}})
        assert moved.is_success
        current = next(file for file in moved.json()["files"] if file["path"] == destination)
        assert current["revision"] == 2
        renamed = (await http.get(url + "/changes")).json()["items"][0]
        detail = (await http.get(url + "/changes/" + renamed["id"], params={"path": destination})).json()["selected"]
        assert detail["previous_path"] == main and detail["before"] == detail["after"] == current["content"]
        assert detail["diff"] == []
        detail = (await http.get(url + "/changes/" + old["id"], params={"path": main})).json()["selected"]
        assert detail["before"] is None and detail["after"] == current["content"]
        assert (detail["restore_path"], detail["revision"]) == (destination, 2)
        delete = await http.request("DELETE", url + "/files", json={"path": "drafts", "revisions": {destination: 2}})
        assert delete.is_success
        latest = (await http.get(url + "/changes", params={"limit": 1})).json()
        assert latest["items"][0]["action"] == "delete"
        deletion = (await http.get(url + "/changes/" + latest["items"][0]["id"], params={"path": destination})).json()["selected"]
        assert (deletion["before"], deletion["after"]) == (current["content"], None)
        assert (deletion["restore_path"], deletion["revision"]) == (destination, 2)
        assert (await http.post(url + "/history/2/restore", json={"path": destination, "revision": 0})).json()["revision"] == 3
        following = (await http.get(url + "/changes", params={"cursor": latest["next_cursor"]})).json()
        assert [item["action"] for item in following["items"]] == ["rename", "delete", "add", "add", "legacy"]
        act(writing, "carol")
        assert (await http.get(url + "/changes")).status_code == 404
        assert (await http.get(url + "/changes/" + old["id"])).status_code == 404
        act(writing, "alice")
        assert (await http.delete(url)).is_success
        assert (await http.post(url + "/restore")).is_success
        assert [item["action"] for item in (await http.get(url + "/changes")).json()["items"][:3]] == [
            "project_restored", "project_trashed", "restore",
        ]
        assert (await http.delete(url)).is_success
        assert (await http.delete(url + "/trash")).is_success
        with writing.db() as db:
            assert db.query(WritingChange).count() == db.query(WritingRevision).count() == db.query(WritingBlob).count() == 0


@pytest.mark.asyncio
async def test_preview_and_download_catalog_sources_without_creating_a_project(writing):
    base = "/library/tex/projects"
    template = "mdpi-robotics"
    originals = library_writing.TEMPLATES[template]["files"]
    async with client(writing) as http:
        preview = await http.get(f"{base}/templates/{template}/preview")
        assert preview.status_code == 200
        assert preview.json() == {"path": "main.tex", "content": originals["main.tex"].read_text(encoding="utf-8")}
        response = await http.get(f"{base}/templates/{template}/source.zip")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert response.headers["content-disposition"] == "attachment; filename*=UTF-8''Robotics%20%28MDPI%29.zip"
        assert response.headers["cache-control"] == "private, no-store"
        with ZipFile(BytesIO(response.content)) as sources:
            assert {name: sources.read(name) for name in sources.namelist()} == {
                name: path.read_bytes() for name, path in originals.items()
            }
        assert (await http.get(f"{base}/templates/missing/preview")).status_code == 404
        assert (await http.get(f"{base}/templates/missing/source.zip")).status_code == 404
        assert (await http.get(base, params={"include_storage": "false"})).json()["items"] == []


@pytest.mark.asyncio
async def test_collaborator_proofreads_one_source_but_compiles_all_revisions(writing, compile_broker):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={
            "title": "Collaboration", "group_id": "lab", "template_id": "ieee-journal",
        })).json()
        url = f"{base}/{project['id']}"
        files = {item["path"]: item for item in project["files"]}
        main, bib = files["main.tex"], files["references.bib"]
        entry = {"entry": main["path"], "revisions": {main["path"]: main["revision"]}}
        original = {path: item["revision"] for path, item in files.items()}
        assert (await http.put(url + "/members", json={"user_ids": ["bob"]})).status_code == 200
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        updated = await http.put(url + "/files", json={**bib, "content": "updated bibliography"})
        assert updated.json()["content"] == "updated bibliography"

        act(writing, "alice")
        assert (await http.post(url + "/tools/lint", json=entry)).status_code == 200
        compile_broker.lint.assert_awaited_once_with(main["content"], "main.tex")
        for versions in ({}, {"main.tex": 0}):
            assert (await http.post(url + "/tools/lint", json={**entry, "revisions": versions})).status_code == 409
        versions = {**original, "references.bib": updated.json()["revision"]}
        compiled = await http.post(url + "/tools/compile", json=entry)
        assert compiled.status_code == 200 and compiled.content == b"%PDF-test"
        assert (await http.post(url + "/tools/compile", json={**entry, "revisions": original})).content == compiled.content
        assert compile_broker.staged == [("main.tex", {"main.tex": main["content"].encode(),
                                                      "references.bib": b"updated bibliography"})]
        preview = {**entry, "revisions": versions, "preview_key": compiled.headers["X-Preview-Key"]}
        assert (await http.post(url + "/tools/compile", json=preview)).status_code == 204
        synctex_pdf = {**preview, "path": "main.tex", "line": 3}
        position = (await http.post(url + "/tools/synctex/pdf", json=synctex_pdf)).json()["position"]
        synctex_source = {**preview, **position}
        located = await http.post(url + "/tools/synctex/source", json=synctex_source)
        assert located.json()["position"] == {"path": "main.tex", "line": 3, "revision": main["revision"]}
        assert (await http.post(url + "/tools/synctex/pdf", json={**synctex_pdf, "path": "missing.tex"})).status_code == 422
        assert (await http.post(url + "/tools/synctex/source", json={**synctex_source, "revisions": original})).status_code == 200
        stale_main = {**versions, "main.tex": main["revision"] - 1}
        assert (await http.post(url + "/tools/synctex/source", json={**synctex_source, "revisions": stale_main})).status_code == 200
        assert (await http.post(url + "/tools/synctex/pdf", json={**synctex_pdf, "revisions": stale_main})).status_code == 409
        assert (await http.post(url + "/tools/compile", json={**preview, "revisions": original})).status_code == 204
        assert compile_broker.compile.await_count == 1
        compile_broker.image_id = "next-tex-image"
        rebuilt = await http.post(url + "/tools/compile", json=preview)
        assert rebuilt.content == b"%PDF-test" and rebuilt.headers["X-Preview-Key"] != preview["preview_key"]
        act(writing, "carol")
        assert (await http.post(url + "/tools/lint", json=entry)).status_code == 404
        assert (await http.post(url + "/tools/compile", json=preview)).status_code == 404
        assert (await http.post(url + "/tools/synctex/pdf", json=synctex_pdf)).status_code == 404
        assert compile_broker.compile.await_count == 2
        caches = [call.args[2]["cache"] for call in compile_broker.request.await_args_list if call.args[1] == "/compile"]
        # Auxiliaries are reused across revisions of one entry, but never across compiler images.
        assert caches == [library_tex_tools.aux_cache_key(project["id"], "main.tex", image)
                          for image in ("tex-image", "next-tex-image")]
        assert caches[0] != caches[1]


@pytest.mark.asyncio
async def test_synctex_rejects_other_previews_and_rebuilds_missing_or_expired_maps(writing, compile_broker):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "First"})).json()
        other = (await http.post(base, json={"title": "Second"})).json()
        tools_url, other_url = (f"{base}/{item['id']}/tools" for item in (project, other))
        request = {"entry": "main.tex", "revisions": {"main.tex": 1}}
        first = await http.post(tools_url + "/compile", json=request)
        preview = {**request, "preview_key": first.headers["X-Preview-Key"]}
        forward = {**preview, "path": "main.tex", "line": 1}
        reverse = {**preview, "page": 1, "x": 135, "y": 165}
        assert (await http.post(other_url + "/synctex/pdf", json=forward)).status_code == 409
        assert (await http.post(other_url + "/synctex/source", json=reverse)).status_code == 409
        assert all(call.args[1] != "/sync" for call in compile_broker.request.await_args_list)

        mapping = library_tex_tools.sync_map(preview["preview_key"])
        mapping.unlink()
        assert (await http.post(tools_url + "/preview", json=request)).content == first.content
        assert (await http.post(tools_url + "/synctex/pdf", json=forward)).status_code == 409
        assert (await http.post(tools_url + "/compile", json=preview)).status_code == 200
        assert (await http.post(tools_url + "/synctex/pdf", json=forward)).status_code == 200

        expired = time.time() - library_tex_tools.SYNCTEX_MAX_AGE - 60
        os.utime(mapping, (expired, expired))
        assert (await http.post(tools_url + "/synctex/source", json=reverse)).status_code == 409
        assert (await http.post(tools_url + "/compile", json=preview)).status_code == 200
        assert (await http.post(tools_url + "/synctex/source", json=reverse)).status_code == 200
        assert compile_broker.compile.await_count == 3

        assert (await http.put(f"{base}/{project['id']}/files", json={"path": "main.tex", "revision": 1, "content": "New text"})).is_success
        assert (await http.post(tools_url + "/synctex/pdf", json=forward)).status_code == 409
        assert (await http.post(tools_url + "/synctex/source", json=reverse)).status_code == 409


@pytest.mark.asyncio
async def test_personal_project_artifacts_follow_reader_consent_and_revocation(writing, compile_broker):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Shared draft"})).json()
        url = f"{base}/{project['id']}"
        source = project["files"][0]
        path = source["path"]
        figure = "figures/data.pdf"
        assert (await http.put(url + "/figures", data={"path": figure, "revision": "0"},
                               files={"file": ("data.pdf", PDF)})).is_success
        assert (await http.post(url + "/annotations", json={"path": path, "revision": 1, "start": 0, "end": 1,
                                                                  "content": "Private note"})).is_success
        form = {"entry": path, "revisions": {path: 1, figure: 1}}
        compiled = await http.post(url + "/tools/compile", json=form)
        assert compiled.content == b"%PDF-test"
        form["preview_key"] = compiled.headers["X-Preview-Key"]
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"], "viewer_ids": ["bob"]})).is_success

        def read_artifacts():
            return asyncio.gather(
                http.get(url + "/files", params={"path": path}),
                http.get(url + "/source.zip"),
                http.get(url + "/history/1", params={"path": path}),
                http.get(url + "/annotations"),
                http.get(url + "/figures", params={"path": figure, "revision": 1}),
                http.post(url + "/tools/preview", json=form),
                http.post(url + "/tools/compile", json=form),
                http.post(url + "/tools/synctex/pdf", json={**form, "path": path, "line": 1}),
                http.post(url + "/tools/synctex/source", json={**form, "page": 1, "x": 135, "y": 165}),
                http.get(url + "/tools/compile"),
                http.get(url, params={"contents": "false"}),
            )

        act(writing, "bob")
        assert all(result.status_code == 404 for result in await read_artifacts())
        await accept_writing_invitation(http, url)
        snapshot = (await http.get(url)).json()
        assert snapshot["editable"] is False
        assert (await http.put(url + "/files", json={**source, "content": "Review edits"})).status_code == 403
        results = await read_artifacts()
        assert [result.status_code for result in results] == [200, 200, 200, 200, 200, 200, 204, 200, 200, 200, 200]
        assert results[4].content == PDF and results[5].content == compiled.content
        files_only = results[10].json()
        assert files_only == {**snapshot, "files": [{**file, "content": None} for file in snapshot["files"]]}
        assert snapshot["files"][0]["content"] and files_only["entry"] == path

        act(writing, "alice")
        assert (await http.put(url + "/sharing", json={"user_ids": []})).is_success
        act(writing, "bob")
        assert all(result.status_code == 404 for result in await read_artifacts())
        compile_broker.compile.assert_awaited_once()


@pytest.mark.asyncio
async def test_compact_save_detects_conflict(writing):
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Manuscript", "template_id": "ieee-conference"})).json()
        url = f"{base}/{project['id']}"
        main = next(file for file in project["files"] if file["path"] == "main.tex")
        draft = "译文 before end"
        saved = (await http.put(url + "/files?brief=true", json={**main, "content": draft})).json()
        assert "content" not in saved
        assert saved["path"] == main["path"] and saved["revision"] == main["revision"] + 1
        assert saved["updated_at"] >= project["updated_at"]
        assert saved["size_bytes"] == project["size_bytes"] - len(main["content"].encode()) + len(draft.encode())
        snapshot = (await http.get(url)).json()
        assert next(file["content"] for file in snapshot["files"] if file["path"] == main["path"]) == draft
        assert (await http.put(url + "/files", json={**main, "revision": saved["revision"], "content": "another edit"})).status_code == 200
        attempted = {**main, "revision": saved["revision"], "content": draft.replace("before", "after")}
        assert (await http.put(url + "/files?brief=true", json=attempted)).status_code == 409
        snapshot = (await http.get(url)).json()
        assert next(file["content"] for file in snapshot["files"] if file["path"] == main["path"]) == "another edit"


@pytest.mark.asyncio
async def test_waiting_compile_loads_sources_only_after_a_slot_opens(monkeypatch, compile_broker):
    both_running, release = asyncio.Event(), asyncio.Event()
    slots = asyncio.Semaphore(2)
    loaded = []
    started = []

    def load(user, project_id, form, directory, stopped):
        loaded.append(project_id)
        (directory / "main.tex").write_text(project_id)
        return form

    compile_job = compile_broker.compile.side_effect

    async def compile_source(job, entry):
        started.append((job / "sources" / entry).read_text())
        if len(started) == 2:
            both_running.set()
        await release.wait()
        return await compile_job(job, entry)

    monkeypatch.setattr(library_tex_tools, "slots", slots)
    monkeypatch.setattr(library_tex_tools, "current_compile_snapshot", lambda user, project_id, form: form)
    monkeypatch.setattr(library_tex_tools, "stage_sources", load)
    compile_broker.compile.side_effect = compile_source
    form = library_tex_tools.ToolInput(revisions={"main.tex": 1})
    tasks = [asyncio.create_task(library_tex_tools.compile_project(None, p, form)) for p in ("a", "b")]
    try:
        await asyncio.wait_for(both_running.wait(), 3)
        tasks.append(asyncio.create_task(library_tex_tools.compile_project(None, "c", form)))
        await asyncio.sleep(0)
        assert sorted(loaded) == ["a", "b"] and not tasks[-1].done()
    finally:
        release.set()
        results = await asyncio.gather(*tasks)
    assert sorted(started) == ["a", "b", "c"]
    for response in results:
        receive, send = AsyncMock(), AsyncMock()
        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        assert send.await_args_list[1].args[0]["body"] == b"%PDF-test"


@pytest.mark.asyncio
async def test_waiting_compile_caches_under_the_staged_snapshot(writing, monkeypatch, compile_broker):
    slots = asyncio.Semaphore(0)
    snapshot_checked = asyncio.Event()
    real_image_id = library_tex_tools.compiler_image_id

    async def image_id():
        snapshot_checked.set()
        return await real_image_id()

    monkeypatch.setattr(library_tex_tools, "slots", slots)
    monkeypatch.setattr(library_tex_tools, "compiler_image_id", image_id)
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Draft changed during compile"})).json()
        project_id = project["id"]
        url = f"{base}/{project_id}"
        original = library_tex_tools.ToolInput(revisions={"main.tex": 1})
        compiling = asyncio.create_task(http.post(url + "/tools/compile", json=original.model_dump()))
        try:
            await asyncio.wait_for(snapshot_checked.wait(), 3)
            saved = await http.put(url + "/files", json={"path": "main.tex", "revision": 1, "content": "New revision"})
            assert saved.status_code == 200
        finally:
            slots.release()
            compiled = await asyncio.wait_for(compiling, 3)

        staged = original.model_copy(update={"revisions": {"main.tex": saved.json()["revision"]}})
        original_key = library_tex_tools.preview_key(project_id, original, compile_broker.image_id)
        staged_key = library_tex_tools.preview_key(project_id, staged, compile_broker.image_id)
        assert compiled.status_code == 200 and compiled.headers["X-Preview-Key"] == staged_key
        assert compile_broker.staged == [("main.tex", {"main.tex": b"New revision"})]
        assert not library_tex_tools.cached_pdf_path(original_key).exists()
        assert library_tex_tools.cached_pdf_path(staged_key).exists()
        reopened = await http.post(url + "/tools/preview", json=original.model_dump())
        assert reopened.content == compiled.content and reopened.headers["X-Preview-Key"] == staged_key
        compile_broker.compile.assert_awaited_once()


@pytest.mark.asyncio
async def test_reopening_project_restores_only_authorized_current_compilation(writing, compile_broker, monkeypatch):
    real_compile = compile_broker.compile.side_effect

    async def compile_with_log(job, entry):
        (job / "output" / "result.log").write_text("XeLaTeX finished")
        return await real_compile(job, entry)

    compile_broker.compile.side_effect = compile_with_log
    slots = asyncio.Semaphore(0)
    monkeypatch.setattr(library_tex_tools, "slots", slots)
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Group draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}"
        compile_url, preview_url = url + "/tools/compile", url + "/tools/preview"
        form = {"revisions": {"main.tex": 1}}
        saved_source = project["files"][0]["content"]

        act(writing, "bob")
        assert (await http.get(url)).json()["editable"] is False
        assert (await http.post(preview_url, json=form)).status_code == 204
        compile_broker.compile.assert_not_awaited()
        compiling = asyncio.create_task(http.post(compile_url, json={"revisions": {"main.tex": 0}}))
        try:
            async with asyncio.timeout(3):
                while not (await http.get(compile_url)).json()["queued"]:
                    await asyncio.sleep(0.01)
            compile_broker.compile.assert_not_awaited()
        finally:
            slots.release()
            cold = await asyncio.wait_for(compiling, 3)
        assert (await http.get(compile_url)).json() == {"queued": False}
        assert cold.content == b"%PDF-test"
        assert compile_broker.staged == [("main.tex", {"main.tex": saved_source.encode()})]
        key = cold.headers["X-Preview-Key"]
        assert cold.headers["X-Compile-Log"] == key

        recovered = await http.post(preview_url, json=form)
        assert recovered.content == cold.content
        assert recovered.headers["X-Preview-Key"] == key
        assert recovered.headers["X-Compile-Log"] == key
        assert recovered.headers["Cache-Control"] == "private, no-store"
        assert (await http.get(url + "/compilation-logs/" + key)).text == "XeLaTeX finished"
        assert (await http.post(compile_url, json=form)).content == cold.content
        assert (await http.post(compile_url, json={**form, "preview_key": key})).status_code == 204
        sync = {**form, "preview_key": key}
        forward = await http.post(url + "/tools/synctex/pdf", json={**sync, "path": "main.tex", "line": 3})
        assert forward.json() == {"position": {"page": 1, "x": 135.5, "y": 165.2}}
        reverse = await http.post(url + "/tools/synctex/source", json={**sync, **forward.json()["position"]})
        assert reverse.json() == {"position": {"path": "main.tex", "line": 3, "revision": 1}}
        compile_broker.compile.assert_awaited_once()

        act(writing, "carol")
        assert (await http.post(preview_url, json=form)).status_code == 404
        assert (await http.post(compile_url, json=form)).status_code == 404
        assert (await http.get(url + "/compilation-logs/" + key)).status_code == 404

        act(writing, "alice")
        compile_broker.image_id = "replaced-image"
        assert (await http.post(preview_url, json=form)).status_code == 204
        saved = await http.put(url + "/files", json={"path": "main.tex", "revision": 1, "content": "Changed"})
        assert saved.status_code == 200
        assert (await http.post(preview_url, json=form)).status_code == 204
        new_form = {"revisions": {"main.tex": 2}}
        assert (await http.post(preview_url, json=new_form)).status_code == 204
        compile_broker.compile.assert_awaited_once()
        updated = await http.post(compile_url, json=new_form)
        assert updated.headers["X-Preview-Key"] != key and updated.content == cold.content
        assert compile_broker.compile.await_count == 2


@pytest.mark.asyncio
async def test_unchanged_failed_compile_returns_cached_log_until_sources_change(writing, compile_broker):
    async def failing_compile(job, entry):
        (job / "output" / "result.json").write_text('{"error": "TeX compilation failed"}')
        (job / "output" / "result.log").write_text("./main.tex:3: Undefined control sequence.")
        return {"image_id": compile_broker.image_id}

    compile_broker.compile.side_effect = failing_compile
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Broken draft", "group_id": "lab"})).json()
        url = f"{base}/{project['id']}/tools/compile"
        form = {"revisions": {"main.tex": 1}}
        for _ in range(2):
            failed = await http.post(url, json=form)
            assert failed.status_code == 422
            assert failed.json()["detail"] == "./main.tex:3: Undefined control sequence."
        compile_broker.compile.assert_awaited_once()

        saved = await http.put(f"{base}/{project['id']}/files", json={"path": "main.tex", "revision": 1, "content": "Fixed"})
        assert saved.status_code == 200
        assert (await http.post(url, json={"revisions": {"main.tex": 2}})).status_code == 422
        assert compile_broker.compile.await_count == 2


@pytest.mark.asyncio
async def test_duplicate_compile_waits_without_staging_while_other_projects_run(monkeypatch, compile_broker):
    monkeypatch.setattr(library_tex_tools, "slots", asyncio.Semaphore(2))
    monkeypatch.setattr(library_tex_tools, "current_compile_snapshot", lambda user, project_id, form: form)

    def stage(user, project_id, form, directory, stopped):
        (directory / "main.tex").write_text(project_id)
        return form

    monkeypatch.setattr(library_tex_tools, "stage_sources", stage)
    run_compile = compile_broker.compile.side_effect
    started = asyncio.Queue()
    release = asyncio.Event()

    async def compile_and_wait(job, entry):
        started.put_nowait((job / "sources" / entry).read_text())
        await release.wait()
        return await run_compile(job, entry)

    compile_broker.compile.side_effect = compile_and_wait
    form = library_tex_tools.ToolInput(revisions={"main.tex": 1})
    tasks = [asyncio.create_task(library_tex_tools.compile_project(None, project, form))
             for project in ("first", "first", "other")]
    try:
        assert {await asyncio.wait_for(started.get(), 3) for _ in range(2)} == {"first", "other"}
        assert compile_broker.compile.await_count == 2
    finally:
        release.set()
        compiled = await asyncio.gather(*tasks)
    assert compile_broker.compile.await_count == 2
    assert compiled[0].headers["X-Preview-Key"] == compiled[1].headers["X-Preview-Key"]
    assert compiled[0].path != compiled[1].path
    for response in compiled:
        send = AsyncMock()
        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
        assert send.await_args_list[1].args[0]["body"] == b"%PDF-test"


@pytest.mark.asyncio
async def test_concurrent_compiles_share_one_job_and_newer_saves_supersede_queued_ones(monkeypatch, writing, compile_broker):
    async with client(writing) as http:
        other = (await http.post("/library/tex/projects", json={"title": "Article"})).json()["id"]
    monkeypatch.setattr(library_tex_tools, "slots", asyncio.Semaphore(1))
    latest = {"first": 1, other: 1}
    monkeypatch.setattr(library_tex_tools, "current_compile_snapshot", lambda user, project_id, form:
                        library_tex_tools.ToolInput(revisions={"main.tex": latest[project_id]}))

    def stage(user, project_id, form, directory, stopped):
        (directory / "main.tex").write_text(f"{project_id}:{form.revisions['main.tex']}")
        return form

    monkeypatch.setattr(library_tex_tools, "stage_sources", stage)
    run_compile = compile_broker.compile.side_effect
    started = asyncio.Queue()
    release = asyncio.Event()

    async def compile_and_wait(job, entry):
        source = (job / "sources" / entry).read_text()
        started.put_nowait(source)
        await release.wait()
        if source == "first:1":
            raise HTTPException(504, "Compilation timed out")
        return await run_compile(job, entry)

    async def until(condition):
        async with asyncio.timeout(3):
            while not condition():
                await asyncio.sleep(0.01)

    compile_broker.compile.side_effect = compile_and_wait
    form = library_tex_tools.ToolInput(revisions={"main.tex": 1})
    jobs = lambda project: library_tex_tools.compile_jobs.get((project, "main.tex"), [])
    first = lambda: asyncio.create_task(library_tex_tools.compile_project(None, "first", form))
    timed_out = [first() for _ in range(3)]
    assert await asyncio.wait_for(started.get(), 3) == "first:1"
    await until(lambda: jobs("first")[0].waiters == 3)
    timed_out.pop().cancel()
    latest["first"] = 2
    superseded = first()
    await until(lambda: len(jobs("first")) == 2)
    latest["first"] = 3
    newest = first()
    await until(lambda: jobs("first")[1].waiters == 2)
    waiting = asyncio.create_task(library_tex_tools.compile_project(None, other, form))
    async with client(writing) as http:
        await until(lambda: any(job.queued for job in jobs(other)))
        assert (await http.get(f"/library/tex/projects/{other}/tools/compile")).json() == {"queued": True}
        release.set()
        for task in timed_out:
            with pytest.raises(HTTPException, match="Compilation timed out"):
                await task
        compiled = await asyncio.gather(superseded, newest, waiting)
        assert (await http.get(f"/library/tex/projects/{other}/tools/compile")).json() == {"queued": False}
    assert {started.get_nowait() for _ in range(started.qsize())} == {"first:3", f"{other}:1"}
    assert compile_broker.compile.await_count == 3
    assert compiled[0].headers["X-Preview-Key"] == compiled[1].headers["X-Preview-Key"]
    assert library_tex_tools.compile_jobs == {}
    for response in compiled:
        await response({"type": "http", "asgi": {"spec_version": "2.3"}},
                       AsyncMock(return_value={"type": "http.disconnect"}), AsyncMock())


@pytest.mark.asyncio
async def test_compile_disconnect_cancels_broker_job(writing, compile_broker):
    async with client(writing) as http:
        project = (await http.post("/library/tex/projects", json={"title": "Article"})).json()
    running = asyncio.Event()
    cancelled = asyncio.Event()

    async def compile_source(job, entry):
        running.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    async def receive():
        await running.wait()
        return {"type": "http.disconnect"}

    compile_broker.compile.side_effect = compile_source
    form = library_tex_tools.ToolInput(revisions={"main.tex": 1})
    request = library_tex_tools.Request({"type": "http"}, receive)
    response = await asyncio.wait_for(
        library_tex_tools.run_project_tool(project["id"], "compile", form, request, writing.user), 5,
    )
    assert response.status_code == 499 and cancelled.is_set()
    compile_broker.request.assert_any_call("DELETE", f"/jobs/{compile_broker.compile.await_args.args[0].name}")


@pytest.mark.asyncio
async def test_compile_preview_removes_temporary_pdf_on_disconnect(tmp_path):
    path = tmp_path / "preview.pdf"
    path.write_bytes(b"%PDF-test")
    response = library_tex_tools.CompiledPDFResponse(path, path.stat().st_size, "key")
    await response({"type": "http", "asgi": {"spec_version": "2.3"}},
                   AsyncMock(return_value={"type": "http.disconnect"}), AsyncMock())
    assert not path.exists()


@pytest.mark.asyncio
async def test_compiler_image_lookup_does_not_reuse_result_after_disconnect(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def first_lookup():
        started.set()
        await release.wait()
        finished.set()
        return {"image_id": "old-compiler"}

    responses = iter([first_lookup, AsyncMock(return_value={"image_id": "new-compiler"})])

    async def broker_request(method, endpoint):
        assert (method, endpoint) == ("GET", "/image")
        return await next(responses)()

    monkeypatch.setattr(library_tex_tools, "broker_request", broker_request)
    disconnected = asyncio.create_task(library_tex_tools.compiler_image_id())
    await started.wait()
    disconnected.cancel()
    with pytest.raises(asyncio.CancelledError):
        await disconnected
    release.set()
    await finished.wait()
    assert await library_tex_tools.compiler_image_id() == "new-compiler"


def test_compiled_pdf_cache_budget_counts_only_retained_files(tmp_path, monkeypatch):
    monkeypatch.setattr(library_tex_tools, "TEX_STAGING_DIR", tmp_path)
    monkeypatch.setattr(library_tex_tools, "PDF_CACHE_BYTES", 10)
    now = time.time()
    previews = tmp_path / "previews"
    previews.mkdir()
    for name, size, age in [("recent", 6, 1), ("overflow", 5, 2), ("fits", 4, 3),
                            ("expired", 2, library_tex_tools.SYNCTEX_MAX_AGE + 1)]:
        path = previews / f"compiled-{name}.pdf"
        path.write_bytes(b"x" * size)
        os.utime(path, (now - age, now - age))

    library_tex_tools._prune_cached_pdfs()

    assert {path.name for path in previews.iterdir()} == {"compiled-recent.pdf", "compiled-fits.pdf"}


@pytest.mark.asyncio
async def test_compiler_broker_unix_socket_and_service_errors(monkeypatch):
    async def image(request):
        return web.json_response({"image_id": "current-compiler"})

    app = web.Application()
    app.router.add_get("/image", image)
    runner = web.AppRunner(app)
    with tempfile.TemporaryDirectory(prefix="tex-") as directory:
        socket_path = str(Path(directory) / "broker.sock")
        monkeypatch.setattr(library_tex_tools, "TEX_BROKER_SOCKET", socket_path)
        await runner.setup()
        try:
            await web.UnixSite(runner, socket_path).start()
            assert await library_tex_tools.compiler_image_id() == "current-compiler"
        finally:
            await runner.cleanup()
        with pytest.raises(HTTPException, match="TeX compiler service is unavailable") as error:
            await library_tex_tools.compiler_image_id()
        assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_proofreading_uses_internal_http_and_reports_service_errors(monkeypatch):
    async def lint(request):
        payload = await request.json()
        assert payload["entry"] == "main.tex"
        if payload["source"] == "The samples is ready.":
            return web.json_response({"items": [{"rule": "AGREEMENT_SENT_START"}]})
        assert payload["source"] == "text"
        return web.json_response({"detail": "Proofreading timed out"}, status=504)

    app = web.Application()
    app.router.add_post("/lint", lint)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        host, port = runner.addresses[0][:2]
        monkeypatch.setattr(library_tex_tools, "PROOFREADING_URL", f"http://{host}:{port}/lint")
        monkeypatch.setattr(library_tex_tools, "TEX_BROKER_SOCKET", None)
        assert await library_tex_tools.run_lint("The samples is ready.", "main.tex") == {
            "items": [{"rule": "AGREEMENT_SENT_START"}],
        }
        with pytest.raises(HTTPException, match="Proofreading timed out") as error:
            await library_tex_tools.run_lint("text", "main.tex")
        assert error.value.status_code == 504
    finally:
        await runner.cleanup()
    with pytest.raises(HTTPException, match="Proofreading service is unavailable") as error:
        await library_tex_tools.run_lint("text", "main.tex")
    assert error.value.status_code == 503


def test_writing_migration_round_trip(tmp_path):
    migration = import_module("open_webui.migrations.versions.73af104ce120_library_writing")
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        GroupMember.__table__.create(connection)
        before = inspect(connection).get_table_names()
        migration.upgrade()
        inspector = inspect(connection)
        assert set(inspector.get_table_names()) - set(before) == {
            "library_writing_project", "library_writing_member", "library_writing_file"}
        assert inspector.get_pk_constraint("library_writing_file")["constrained_columns"] == ["project_id", "path"]
        migration.downgrade()
        assert inspect(connection).get_table_names() == before
    engine.dispose()


def test_writing_annotations_migration_round_trip_and_cascade(tmp_path):
    migration = import_module("open_webui.migrations.versions.6fb30472e195_library_writing_annotations")
    engine = create_engine(f"sqlite:///{tmp_path / 'writing-annotation-migration.db'}")
    project, blob, source, revision, annotation = (model.__table__ for model in (
        WritingProject, WritingBlob, WritingFile, WritingRevision, WritingAnnotation,
    ))
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        for table in (project, blob, source, revision):
            table.create(connection)
        digest = "a" * 64
        for project_id in ("old", "remove"):
            connection.execute(project.insert().values(id=project_id, owner_id="alice", title="Draft",
                                                       size_bytes=5, updated_at=1))
        connection.execute(blob.insert().values(digest=digest, size_bytes=5))
        connection.execute(source.insert().values(project_id="old", path="main.tex", blob_hash=digest, revision=1))
        connection.execute(revision.insert().values(project_id="old", path="main.tex", blob_hash=digest, revision=1))

        def assert_project_preserved():
            assert connection.execute(select(project.c.title).where(project.c.id == "old")).scalar_one() == "Draft"
            assert connection.execute(select(source.c.blob_hash)).scalar_one() == digest
            assert connection.execute(select(revision.c.revision)).scalar_one() == 1

        migration.upgrade()
        assert_project_preserved()
        connection.execute(annotation.insert().values(id="annotation", project_id="remove", path="main.tex",
                                                       revision=1, start_offset=0, end_offset=1, quote="A",
                                                       content="Comment", user_id="alice", created_at=1))
        assert connection.execute(select(annotation.c.content)).scalar_one() == "Comment"
        connection.execute(project.delete().where(project.c.id == "remove"))
        assert connection.execute(select(annotation.c.id)).all() == []

        migration.downgrade()
        assert not inspect(connection).has_table(annotation.name)
        assert_project_preserved()
        migration.upgrade()
        assert connection.execute(select(annotation.c.id)).all() == []
        assert_project_preserved()
    engine.dispose()


def test_writing_timeline_migration_keeps_legacy_content(tmp_path, monkeypatch):
    from hashlib import sha256

    import sqlalchemy as sa
    from sqlalchemy.orm import Session

    projects = import_module("open_webui.migrations.versions.73af104ce120_library_writing")
    history = import_module("open_webui.migrations.versions.9ca46d85ab30_library_writing_history")
    timeline = import_module("open_webui.migrations.versions.aba47a33ed21_library_writing_timeline")
    tags = import_module("open_webui.migrations.versions.0223913862db_library_writing_tags_viewers")
    engine = create_engine(f"sqlite:///{tmp_path / 'writing-timeline-migration.db'}")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        for model in (User, Group, GroupMember, LibraryGroupMember, AccessGrant):
            model.__table__.create(connection)
        connection.execute(User.__table__.insert().values(id="alice", name="Alice", email="alice@test.invalid",
                           role="user", profile_image_url="", created_at=1, updated_at=1, last_active_at=1))
        projects.upgrade()
        metadata = sa.MetaData()
        project = sa.Table("library_writing_project", metadata, autoload_with=connection)
        files = sa.Table("library_writing_file", metadata, autoload_with=connection)
        source = "Original text"
        connection.execute(project.insert().values(id="old", owner_id="alice", title="Draft", size_bytes=len(source), updated_at=10))
        connection.execute(files.insert().values(project_id="old", path="draft/chapter.tex", content=source,
                                                 size_bytes=len(source), revision=4))
        history.upgrade()
        timeline.upgrade()
        tags.upgrade()
        revision = WritingRevision.__table__
        row = connection.execute(select(revision)).one()
        assert (row.path, row.revision, row.created_at, row.history_key, row.recorded) == (
            "draft/chapter.tex", 4, None, "draft/chapter.tex:4", False,
        )
        chunk = WritingBlobChunk.__table__
        assert connection.scalar(select(chunk.c.data).where(chunk.c.blob_hash == row.blob_hash)) == source.encode()

        # A worker on the previous version still inserts revisions with the old column set.
        legacy_revision = sa.table("library_writing_revision", *(sa.column(name) for name in (
            "project_id", "path", "revision", "blob_hash", "created_at",
        )))
        with Session(connection) as db:
            for version, content in ((5, "Edited by an old worker"), (6, "Edited again")):
                raw = content.encode()
                digest = sha256(raw).hexdigest()
                library_writing.store_writing_blob(db, lambda: BytesIO(raw), len(raw), digest)
                connection.execute(legacy_revision.insert().values(project_id="old", path=row.path, revision=version,
                                                                    blob_hash=digest, created_at=11))
            keys = connection.scalars(select(revision.c.history_key).order_by(revision.c.revision)).all()
            assert keys[0] == "draft/chapter.tex:4"
            assert all(key and key.startswith("draft/chapter.tex:") for key in keys)
            assert len(set(keys)) == 3
            assert not next(column for column in inspect(connection).get_columns(revision.name)
                            if column["name"] == "history_key")["nullable"]

            monkeypatch.setattr(library_writing, "get_db", lambda: nullcontext(db))
            user = SimpleNamespace(id="alice")
            cursor = None
            details = {}
            for index in range(3):
                page = library_writing.list_project_changes("old", limit=1, cursor=cursor, user=user)
                assert len(page["items"]) == 1
                item = page["items"][0]
                assert item["action"] == "legacy"
                selected = library_writing.read_project_change("old", item["id"], path=row.path, user=user)["selected"]
                details[selected["revision"]] = (selected["before"], selected["after"])
                cursor = page["next_cursor"]
                assert (cursor is None) == (index == 2)
            assert details == {4: (None, source), 5: (source, "Edited by an old worker"),
                               6: ("Edited by an old worker", "Edited again")}

        timeline.downgrade()
        assert not inspect(connection).has_table(WritingChange.__tablename__)
        timeline.upgrade()
        connection.execute(WritingChange.__table__.insert().values(project_id="old", created_at=15, action="rename",
                                                                  actors=[], files=[]))
        with pytest.raises(RuntimeError, match="discard project change history"):
            timeline.downgrade()
        connection.execute(project.delete().where(project.c.id == "old"))
        assert connection.scalar(select(sa.func.count()).select_from(WritingChange.__table__)) == 0
    engine.dispose()




@pytest.mark.asyncio
async def test_group_writing_conversation_is_paid_by_the_main_manager(writing, monkeypatch):
    from open_webui.utils.library import funding, service, writing_tools

    for module in (funding, service, writing_tools):
        monkeypatch.setattr(module, "get_db", writing.db)
    monkeypatch.setattr(funding, "ENABLE_LIBRARY", True)
    with writing.db() as db:
        groups.set_main_manager(db, "lab", "root", "root")
        db.commit()
    async with client(writing) as http:
        group_project = (await http.post("/library/tex/projects", json={"title": "Group", "group_id": "lab"})).json()
        own_project = (await http.post("/library/tex/projects", json={"title": "Own"})).json()
    with writing.db() as db:
        db.get(User, "alice").settings = {"wangh": {"writing_chats": {
            group_project["id"]: "chat-group", own_project["id"]: "chat-own"}}}
        db.commit()
    assert funding.chat_payer("chat-group", "alice") == "root"
    assert funding.chat_payer("chat-own", "alice") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("group_id", [None, "lab"])
async def test_writing_conversation_is_filed_in_the_library_and_keeps_history(writing, monkeypatch, group_id):
    from open_webui.models.agents import AgentSession
    from open_webui.models.chat_messages import ChatMessage
    from open_webui.models.chats import Chat, ChatForm, Chats
    from open_webui.models.folders import Folder
    from open_webui.routers import dsh_web
    from open_webui.utils.library import funding, service, workspace, writing_tools

    with writing.db() as db:
        for table in (Chat, ChatMessage, Folder, AgentSession):
            table.__table__.create(db.get_bind(), checkfirst=True)
        if group_id:
            groups.set_main_manager(db, group_id, "root", "root")
            db.commit()
    for module in (funding, service, writing_tools):
        monkeypatch.setattr(module, "get_db", writing.db)
    monkeypatch.setattr(funding, "ENABLE_LIBRARY", True)
    monkeypatch.setattr("open_webui.models.chats.get_db", writing.db)
    monkeypatch.setattr("open_webui.internal.db.get_db", writing.db)
    monkeypatch.setattr("open_webui.internal.db.DATABASE_ENABLE_SESSION_SHARING", False)
    monkeypatch.setattr(dsh_web, "_authorized_model_catalog", lambda *args, **kwargs: {"chat-model": {"id": "chat-model"}})
    async with client(writing) as http:
        project = (await http.post("/library/tex/projects", json={"title": "Thesis", "group_id": group_id})).json()
        url = f"/library/tex/projects/{project['id']}"
        first = (await http.post(url + "/conversation", json={})).json()
        assert first["folder_id"] == workspace.library_folder_id("alice")
        assert first.get("paid_by_name") == ("Root" if group_id else None)
        with writing.db() as db:
            assert workspace.is_library_folder(db.get(Folder, first["folder_id"]))
        assert (await http.post(url + "/conversation", json={"new": True})).json() == first
        assert service.library_link("alice", first["chat_id"]) == {"project_id": project["id"]}
        assert funding.chat_payer(first["chat_id"], "alice") == ("root" if group_id else None)
        with writing.db() as db:
            Chats.insert_new_chat("alice", ChatForm(chat={"title": "Intro"}, folder_id=first["folder_id"]), db=db,
                                  chat_id=first["chat_id"], meta={"library": {"project_id": project["id"]}})
        second = (await http.post(url + "/conversation", json={"new": True})).json()
        assert second["chat_id"] != first["chat_id"]
        assert second.get("paid_by_name") == first.get("paid_by_name")
        assert service.library_link("alice", first["chat_id"]) == {"project_id": project["id"]}
        assert service.library_link("alice", second["chat_id"]) == {"project_id": project["id"]}
        assert funding.chat_payer(first["chat_id"], "alice") == funding.chat_payer(second["chat_id"], "alice")
        assert [item["id"] for item in (await http.get(url + "/conversations")).json()["items"]] == [first["chat_id"]]
        act(writing, "carol")
        assert (await http.post(url + "/conversation", json={})).status_code == 404
        assert (await http.get(url + "/conversations")).status_code == 404


@pytest.mark.asyncio
async def test_compile_stages_and_opens_every_source_from_one_blob_read(writing, compile_broker, monkeypatch):
    from open_webui.models import library_writing as writing_models

    monkeypatch.setattr(writing_models, "WRITING_BLOB_CHUNK_BYTES", 4)
    base = "/library/tex/projects"
    async with client(writing) as http:
        project = (await http.post(base, json={"title": "Staging"})).json()
        url = f"{base}/{project['id']}"
        sources = {"chapters/a.tex": "shared text", "chapters/b.tex": "shared text", "empty.tex": "",
                   "notes/long.tex": "more than one stored chunk"}
        for path, content in sources.items():
            saved = await http.put(url + "/files", json={"path": path, "revision": 0, "content": content})
            assert saved.is_success, saved.text
        opened = (await http.get(url)).json()
        contents = {item["path"]: item["content"] for item in opened["files"]}
        assert {path: contents[path] for path in sources} == sources
        main = contents["main.tex"]
        compiled = await http.post(url + "/tools/compile", json={
            "entry": "main.tex", "revisions": {item["path"]: item["revision"] for item in opened["files"]}})
        assert compiled.status_code == 200, compiled.text
        assert compile_broker.staged == [("main.tex", {"main.tex": main.encode(),
                                                      **{path: content.encode() for path, content in sources.items()}})]
