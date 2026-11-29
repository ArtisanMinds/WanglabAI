import asyncio
import importlib.util
from pathlib import Path

import pytest

from open_webui.internal import db as internal_db
from open_webui.models.library_writing import WritingBlob, WritingChange, WritingRevision, personal_writing_bytes
from open_webui.routers import library_writing
from open_webui.test.unit.test_library_api import setup  # noqa: F401
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.test.unit.test_library_writing import accept_writing_invitation, writing  # noqa: F401
from open_webui.utils.library.writing_retention import history_bucket

BASE = "/library/tex/projects"
DAY = 86400
# Midnight in China Standard Time.
MIDNIGHT = 1_800_000_000 - 57600


@pytest.fixture
def clock(monkeypatch):
    now = [MIDNIGHT]
    monkeypatch.setattr(library_writing.time, "time", lambda: now[0])
    return now


async def kept_revisions(http, url, path):
    return [item["revision"] for item in (await http.get(url + "/history", params={"path": path})).json()["items"]]


async def assert_timeline_matches(http, url, path, contents):
    kept = sorted(await kept_revisions(http, url, path))
    items = (await http.get(url + "/changes", params={"limit": 100})).json()["items"]
    edited = []
    for item in items:
        if item["action"] != "edit" or item["files"][0]["restore_path"] != path:
            continue
        revision = item["files"][0]["revision"]
        detail = (await http.get(url + "/changes/" + item["id"], params={"path": item["files"][0]["path"]})).json()["selected"]
        assert (detail["before"], detail["after"]) == (contents[kept[kept.index(revision) - 1]], contents[revision])
        edited.append(revision)
    return edited


def blob_digests(db, project_id):
    return {digest for digest, in db.query(WritingRevision.blob_hash).filter_by(project_id=project_id)}


def test_buckets_nest_by_age():
    now = MIDNIGHT + 40 * DAY
    assert history_bucket(now - 60, now) == history_bucket(now - 599, now) != history_bucket(now - 601, now)
    assert history_bucket(now - 2 * DAY, now)[0] == 1 and history_bucket(now - 31 * DAY, now)[0] == 2
    assert history_bucket(MIDNIGHT, now) == history_bucket(MIDNIGHT + DAY - 1, now) != history_bucket(MIDNIGHT - 1, now)


@pytest.mark.asyncio
async def test_history_thins_each_tier_and_frees_personal_quota(writing, clock):
    async with client(writing) as http:
        project = (await http.post(BASE, json={"title": "Draft"})).json()
        url, main = f"{BASE}/{project['id']}", project["files"][0]
        path = main["path"]
        contents = {1: main["content"]}

        async def save(offset):
            clock[0] = MIDNIGHT + offset
            revision = max(contents)
            contents[revision + 1] = f"version {revision + 1}"
            saved = await http.put(url + "/files", json={"path": path, "revision": revision, "content": contents[revision + 1]})
            assert saved.json()["revision"] == revision + 1

        for offset in (60, 120, 900, 1500, 4000, 4100):
            await save(offset)
        assert await kept_revisions(http, url, path) == [7, 5, 4, 3, 1]
        assert (await http.put(url + "/history/4/tag", json={"path": path, "tag": "draft"})).is_success
        await save(2 * DAY)
        assert await kept_revisions(http, url, path) == [8, 7, 5, 4, 1]
        await save(40 * DAY)
        kept = [9, 8, 7, 4, 1]
        assert await kept_revisions(http, url, path) == kept
        assert await assert_timeline_matches(http, url, path, contents) == [9, 8, 7, 4]

        with writing.db() as db:
            assert db.query(WritingBlob).count() == len(blob_digests(db, project["id"])) == len(kept)
            assert personal_writing_bytes(db, "alice") == sum(len(contents[revision].encode()) for revision in kept)
        compare = (await http.get(url + "/history/compare", params={"path": path, "base": 4, "target": 9})).json()
        assert (compare["before"], compare["after"]) == (contents[4], contents[9])
        restored = await http.post(url + "/history/4/restore", json={"path": path, "revision": 9})
        assert restored.json()["revision"] == 10
        assert (await http.get(url + "/files", params={"path": path})).json()["content"] == contents[4]


@pytest.mark.asyncio
async def test_restore_points_and_renamed_revisions_survive_merges_in_group_space(writing, clock):
    async with client(writing) as http:
        project = (await http.post(BASE, json={"title": "Draft", "group_id": "lab"})).json()
        url, main = f"{BASE}/{project['id']}", project["files"][0]
        path = main["path"]
        contents = {1: main["content"]}

        async def save(file, revision, content, offset):
            clock[0] = MIDNIGHT + offset
            saved = await http.put(url + "/files", json={"path": file, "revision": revision, "content": content})
            contents[saved.json()["revision"]] = content

        await save(path, 1, "a", 10)
        await save(path, 2, "b", 700)
        clock[0] = MIDNIGHT + 710
        assert (await http.post(url + "/history/2/restore", json={"path": path, "revision": 3})).json()["revision"] == 4
        contents[4] = "a"
        await save(path, 4, "c", 720)
        await save(path, 5, "d", 730)
        assert await kept_revisions(http, url, path) == [6, 4, 3, 2, 1]
        assert await assert_timeline_matches(http, url, path, contents) == [6, 3, 2]
        storage = (await http.get("/library/storage?group_id=lab")).json()
        assert storage["writing_bytes"] == len(main["content"].encode()) + len("abd")

        renamed = "paper.tex"
        assert (await http.patch(url + "/files", json={"path": path, "new_path": renamed, "revisions": {path: 6}})).is_success
        await save(renamed, 6, "e", 740)
        await save(renamed, 7, "f", 750)
        assert await kept_revisions(http, url, renamed) == [8, 6, 4, 3, 2, 1]
        await save(renamed, 8, "g", 2 * DAY)
        # In the hourly tier the restore target, both sides of the restore and the renamed revision remain.
        assert await kept_revisions(http, url, renamed) == [9, 8, 6, 4, 3, 2, 1]
        assert await assert_timeline_matches(http, url, renamed, contents) == [9, 8, 6, 3, 2]
        rename = next(item for item in (await http.get(url + "/changes")).json()["items"] if item["action"] == "rename")
        detail = (await http.get(url + "/changes/" + rename["id"], params={"path": renamed})).json()["selected"]
        assert detail["before"] == detail["after"] == "d"
        assert (await http.post(url + "/history/2/restore", json={"path": renamed, "revision": 9})).json()["revision"] == 10


@pytest.mark.asyncio
async def test_merged_edits_keep_every_collaborator(writing, clock):
    async with client(writing) as http:
        project = (await http.post(BASE, json={"title": "Draft", "group_id": "lab"})).json()
        url, path = f"{BASE}/{project['id']}", project["files"][0]["path"]
        assert (await http.put(url + "/sharing", json={"user_ids": ["bob"]})).is_success
        act(writing, "bob")
        await accept_writing_invitation(http, url)
        for revision, user in ((1, "alice"), (2, "bob"), (3, "alice")):
            act(writing, user)
            clock[0] += 30
            assert (await http.put(url + "/files", json={"path": path, "revision": revision, "content": f"by {user} {revision}"})).is_success
        edits = [item for item in (await http.get(url + "/changes")).json()["items"] if item["action"] == "edit"]
        assert [(item["files"][0]["revision"], [actor["id"] for actor in item["actors"]]) for item in edits] == [(4, ["alice", "bob"])]


@pytest.mark.asyncio
async def test_concurrent_saves_keep_the_current_revision(writing, clock):
    async with client(writing) as http:
        project = (await http.post(BASE, json={"title": "Draft"})).json()
        url, path = f"{BASE}/{project['id']}", project["files"][0]["path"]
        assert (await http.put(url + "/files", json={"path": path, "revision": 1, "content": "start"})).is_success
        responses = await asyncio.gather(*(
            http.put(url + "/files", json={"path": path, "revision": 2, "content": content}) for content in ("left", "right")
        ), http.put(url + "/files", json={"path": "notes.tex", "revision": 0, "content": "notes"}))
        assert sorted(response.status_code for response in responses[:2]) == [200, 409]
        assert responses[2].is_success
        winner = next(response.json() for response in responses[:2] if response.is_success)
        current = (await http.get(url + "/files", params={"path": path})).json()
        assert (current["revision"], current["content"]) == (3, winner["content"])
        assert await kept_revisions(http, url, path) == [3, 1]
        # A writer still holding the replaced revision is told to reload; the current one is never removed.
        stale = await http.put(url + "/files", json={"path": path, "revision": 2, "content": "late"})
        assert stale.status_code == 409
        assert (await http.put(url + "/files", json={"path": path, "revision": 3, "content": "late"})).json()["revision"] == 4
        assert await kept_revisions(http, url, path) == [4, 1]


@pytest.mark.asyncio
async def test_maintenance_thins_existing_and_legacy_history_once(writing, clock, monkeypatch):
    async with client(writing) as http:
        project = (await http.post(BASE, json={"title": "Draft"})).json()
        url, main = f"{BASE}/{project['id']}", project["files"][0]
        path = main["path"]
        contents = {1: main["content"]}
        thin_file_history = library_writing.thin_file_history
        monkeypatch.setattr(library_writing, "thin_file_history", lambda *_: set())
        for revision in range(1, 8):
            clock[0] += 30
            contents[revision + 1] = f"version {revision + 1}"
            saved = await http.put(url + "/files", json={"path": path, "revision": revision, "content": contents[revision + 1]})
            assert saved.is_success
            if revision == 3:
                with writing.db() as db:
                    # Revisions saved before the timeline existed have no change entries.
                    for row in db.query(WritingRevision).filter(WritingRevision.project_id == project["id"],
                                                                WritingRevision.revision.in_((2, 3, 4))):
                        row.recorded, row.history_key = False, f"{path}:{row.revision}"
                    db.query(WritingChange).filter_by(project_id=project["id"], action="edit").delete()
                    db.commit()
        monkeypatch.setattr(library_writing, "thin_file_history", thin_file_history)
        assert await kept_revisions(http, url, path) == [8, 7, 6, 5, 4, 3, 2, 1]
        with writing.db() as db:
            before = personal_writing_bytes(db, "alice")

        plan = library_writing.plan_project_history(project["id"], clock[0])
        assert plan == {"revisions": 8, "removed": 6, "freed_bytes": sum(len(contents[n]) for n in range(2, 8))}
        assert library_writing.thin_project_history(project["id"], clock[0]) == plan["freed_bytes"]
        assert await kept_revisions(http, url, path) == [8, 1]
        assert await assert_timeline_matches(http, url, path, contents) == [8]
        assert not [item for item in (await http.get(url + "/changes")).json()["items"] if item["action"] == "legacy"]
        with writing.db() as db:
            assert personal_writing_bytes(db, "alice") == before - plan["freed_bytes"]
            assert db.query(WritingBlob).count() == 2

        assert library_writing.plan_project_history(project["id"], clock[0])["removed"] == 0
        assert library_writing.thin_project_history(project["id"], clock[0]) == 0
        assert await assert_timeline_matches(http, url, path, contents) == [8]


def test_maintenance_script_dry_run_then_apply(writing, clock, monkeypatch, capsys):
    script = Path(__file__).parents[4] / "wangh/deploy/ops/thin-writing-history.py"
    spec = importlib.util.spec_from_file_location("thin_writing_history", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(internal_db, "get_db", writing.db)

    async def build():
        async with client(writing) as http:
            project = (await http.post(BASE, json={"title": "Draft"})).json()
            thin_file_history = library_writing.thin_file_history
            monkeypatch.setattr(library_writing, "thin_file_history", lambda *_: set())
            for revision in (1, 2, 3):
                clock[0] += 30
                await http.put(f"{BASE}/{project['id']}/files",
                               json={"path": project["entry"], "revision": revision, "content": f"v{revision}"})
            monkeypatch.setattr(library_writing, "thin_file_history", thin_file_history)
            return project["id"]

    project_id = asyncio.run(build())
    assert module.main([]) == 0
    dry = capsys.readouterr().out
    assert f"{project_id}\tDraft\trevisions=4\tremove=2\tfree_bytes=4" in dry and "dry run" in dry
    with writing.db() as db:
        assert db.query(WritingRevision).count() == 4
    assert module.main(["--apply", "--project", project_id]) == 0
    assert "freed_bytes=4" in capsys.readouterr().out
    assert module.main([]) == 0
    assert "remove=0\tfree_bytes=0" in capsys.readouterr().out
