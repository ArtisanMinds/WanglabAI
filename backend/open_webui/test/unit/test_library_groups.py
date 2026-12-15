import time
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from open_webui.models import library as models
from open_webui.models.groups import Group, GroupMember
from open_webui.models.users import User
from open_webui.routers import library_groups
from open_webui.test.unit.test_library_api import setup, upload  # noqa: F401  (fixture reuse)
from open_webui.utils.auth import get_current_user
from open_webui.utils.library import groups


def seed(db, *, enabled=True, manager="root"):
    now = int(time.time())
    for user_id, role in (("alice", "user"), ("bob", "user"), ("carol", "user"), ("root", "admin")):
        db.add(User(id=user_id, name=user_id.title(), email=f"{user_id}@lab.test", role=role,
                    profile_image_url="", created_at=now, updated_at=now, last_active_at=now))
    db.add(Group(id="lab", user_id="root", name="Human Factors Lab", description="",
                 data={"library": {"enabled": enabled}}, permissions={}, created_at=now, updated_at=now))
    for user_id in ("alice", "bob", "root"):
        db.add(GroupMember(id=f"m-{user_id}", group_id="lab", user_id=user_id, created_at=now, updated_at=now))
    if manager:
        db.add(models.LibraryGroupMember(id=f"r-{manager}", group_id="lab", user_id=manager, role="manager",
                                         profile={}, created_at=now, updated_at=now))
    db.commit()


@pytest.fixture
def lab(setup, monkeypatch):
    monkeypatch.setattr(library_groups, "get_db", setup.db)
    with setup.db() as db:
        seed(db)

    def admin():
        if setup.user.role != "admin":
            raise HTTPException(403, "Admin only")
        return setup.user

    setup.app.dependency_overrides[library_groups.get_admin_user] = admin
    return setup


def act(lab, user_id, role="user"):
    lab.user.id, lab.user.role, lab.user.name = user_id, role, user_id.title()


def client(lab):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=lab.app), base_url="http://library")


def seed_published_guide(paper, document):
    paper.metadata_json = {**(paper.metadata_json or {}), "guide": {
        "source_version": f"{document.sha256}:{document.parse_version}", "status": "ready",
        "sections": [{"title": "Overview", "content": "Findings about attention."}],
    }}


async def parsed_paper(lab, http, *, translated=True, guided=False, **upload_options):
    paper = await upload(http, **upload_options)
    with lab.db() as db:
        document = db.get(models.LibraryDocument, paper["document_id"])
        document.status, document.parse_version, document.page_count = "ready", "v1", 2
        if guided:
            seed_published_guide(db.get(models.LibraryPaper, paper["id"]), document)
        for index, text in enumerate(["Attention and workload", "Situation awareness"]):
            db.add(models.LibraryBlock(id=f"b{index}", document_id=document.id, user_id=document.user_id,
                                       page_index=index, block_index=0, text=text, kind="text", meta={}, parse_version="v1"))
        if translated:
            db.add(models.LibraryArtifact(id="t0", paper_id=paper["id"], document_id=document.id, user_id=document.user_id,
                kind="translation", cache_key="k0", model_id="m", source_version=f"{document.sha256}:v1",
                data={"block_id": "b0", "page_index": 0, "translation": "注意与负荷", "target_language": "zh-CN",
                      "model_id": "m", "glossary_hash": "0" * 64, "version": "x", "source": "Attention and workload"},
                created_at=int(time.time())))
        db.query(models.LibraryJob).delete()
        db.commit()
    return paper


@pytest.mark.asyncio
async def test_platform_admin_manages_research_groups_in_user_info(lab, monkeypatch):
    override = lab.app.dependency_overrides
    override.pop(library_groups.get_admin_user)
    override[get_current_user] = lambda: lab.user
    invalidations = []
    monkeypatch.setattr(library_groups, "_membership_changed", lambda: invalidations.append(True))
    endpoint = "/library/admin/users/carol/research-groups"
    creation = {"create_id": "2d3af531-0df5-429b-af06-60f61527f5e4", "role": "manager", "identity": "Prof",
                "details": {"name": " Sensor Lab ", "description": "Motion sensing", "section": "Engineering"}}
    async with client(lab) as http:
        act(lab, "alice")
        assert (await http.get(endpoint)).status_code == 401
        assert (await http.post(endpoint, json=creation)).status_code == 401
        assert (await http.delete(f"{endpoint}/lab")).status_code == 401

        act(lab, "root", "admin")
        listed = (await http.get(endpoint)).json()
        assert [group["id"] for group in listed["groups"]] == ["lab"]
        assert listed["memberships"] == []
        assert (await http.post(endpoint, json={**creation, "role": "member"})).status_code == 422
        assert (await http.post(endpoint, json={**creation, "identity": "unknown"})).status_code == 422
        response = await http.post(endpoint, json=creation)
        assert response.status_code == 200, response.text
        group_id = response.json()["group"]["id"]
        assert response.json() == {
            "group": {"id": group_id, "name": "Sensor Lab", "description": "Motion sensing", "section": "Engineering"},
            "membership": {"group_id": group_id, "role": "main", "identity": "PI"},
        }
        assert (await http.post(endpoint, json=creation)).json() == response.json()
        assert (await http.post(endpoint, json={"group_id": group_id, "role": "member"})).status_code == 409
        assert (await http.delete(f"{endpoint}/{group_id}")).status_code == 409
        assignment = {"group_id": "lab", "role": "member", "identity": "PhD"}
        assert (await http.post(endpoint, json=assignment)).json()["membership"] == assignment
        memberships = (await http.get(endpoint)).json()["memberships"]
        assert {item["group_id"] for item in memberships} == {"lab", group_id}
        alice_path = "/library/admin/users/alice/research-groups"
        assert (await http.post(alice_path, json={"group_id": group_id, "role": "manager"})).status_code == 409
        amended = {"group_id": group_id, "role": "main", "identity": "Master",
                   "details": {"name": "Motion Lab", "section": "Engineering"}}
        amended_response = await http.post(alice_path, json=amended)
        assert amended_response.json()["group"]["name"] == "Motion Lab" and amended_response.json()["membership"]["role"] == "main"
        assert (await http.delete(f"{endpoint}/lab")).status_code == 200

        act(lab, "carol")
        visible = (await http.get("/library/groups")).json()["items"]
        assert [(item["id"], item["role"], item["can_share"]) for item in visible] == [(group_id, "manager", True)]
        assert (await http.get(endpoint)).status_code == 401
        lab_members = (await http.get(f"/library/groups/{group_id}/members")).json()["items"]
        assert any(item["user_id"] == "alice" and item["profile"]["identity"] == "Master" for item in lab_members)

    assert len(invalidations) == 4
    with lab.db() as db:
        assert db.get(User, "carol").role == db.get(User, "alice").role == "user"
        assert db.get(User, "root").role == "admin"


@pytest.mark.asyncio
async def test_admin_appoints_manager_who_keeps_roster_and_profiles(lab):
    async with client(lab) as http:
        act(lab, "alice")
        assert (await http.get("/library/admin/groups/lab/managers")).status_code == 403
        assert (await http.get("/library/groups/lab/candidates?query=car")).status_code == 403
        act(lab, "root", "admin")
        response = await http.put("/library/admin/groups/lab/managers/alice", json={"manager": True})
        assert set(response.json()["manager_ids"]) == {"alice", "root"}
        assert (await http.put("/library/admin/groups/lab/managers/carol", json={"manager": True})).status_code == 404
        identity_url = "/library/admin/groups/lab/members/alice/identity"
        saved = await http.patch(identity_url, json={"identity": "Prof"})
        assert saved.json() == {"group_id": "lab", "identity": "PI", "role": "main"}
        assert (await http.get("/library/admin/groups/lab/managers")).json()["identities"]["alice"] == "PI"
        assert (await http.patch(identity_url, json={"identity": "unknown"})).status_code == 422
        assert (await http.patch(identity_url.replace("alice", "carol"), json={"identity": "Master"})).status_code == 404

        act(lab, "alice")
        assert (await http.patch(identity_url, json={"identity": "PhD"})).status_code == 403
        assert [item["name"] for item in (await http.get("/library/groups/lab/candidates?query=car")).json()["items"]] == ["Carol"]
        members = (await http.post("/library/groups/lab/members", json={"user_ids": ["carol"]})).json()["items"]
        assert {item["user_id"] for item in members} == {"alice", "bob", "carol", "root"}
        assert members[0]["user_id"] == "alice" and members[0]["role"] == "manager"
        profile = {"identity": "phd", "cohort": "2024", "topic": "Driver takeover", "note": "Weekly meeting"}
        updated = (await http.patch("/library/groups/lab/members/carol", json={"profile": profile})).json()
        # Old identity values become the fixed English labels.
        assert updated["profile"] == {**profile, "identity": "PhD"}
        assert (await http.patch("/library/groups/lab/members/carol", json={"profile": {"identity": "wizard"}})).status_code == 422
        assert (await http.delete("/library/groups/lab/members/alice")).status_code == 409

        act(lab, "carol")
        visible = {item["user_id"]: item for item in (await http.get("/library/groups/lab/members")).json()["items"]}
        assert visible["carol"]["profile"] == {"identity": "PhD", "cohort": "2024", "topic": "Driver takeover"}
        assert (await http.patch("/library/groups/lab/members/bob", json={"profile": {"topic": "x"}})).status_code == 403
        assert (await http.post("/library/groups/lab/members", json={"user_ids": ["root"]})).status_code == 403

        act(lab, "alice")
        assert (await http.delete("/library/groups/lab/members/carol")).json() == {"removed": True}
        act(lab, "carol")
        assert (await http.get("/library/groups")).json()["items"] == []
        assert (await http.get("/library/groups/lab/members")).status_code == 404


@pytest.mark.asyncio
async def test_disabled_group_is_invisible(setup, monkeypatch):
    monkeypatch.setattr(library_groups, "get_db", setup.db)
    with setup.db() as db:
        seed(db, enabled=False)
    async with client(setup) as http:
        act(setup, "alice")
        assert (await http.get("/library/groups")).json()["items"] == []
        assert (await http.get("/library/groups/lab")).status_code == 404


@pytest.mark.asyncio
async def test_shared_timeline_counts_all_filtered_pages_by_shanghai_day(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        midnight = int(datetime(2026, 6, 22, 16, tzinfo=timezone.utc).timestamp())
        with lab.db() as db:
            source = db.get(models.LibraryPaper, paper["id"])
            source.metadata_json = {"bib": {"venue": "IEEE Transactions on Robotics", "issn": ["1552-3098"],
                                             "year": 2026, "month": 6, "volume": "42", "pages": "2-10"}}
            for index, (delta, tag, title, revoked) in enumerate((
                (-1, "Methods", "Matching article", False), (0, "Methods", "Matching article", False),
                (90, "Methods", "Matching article", False), (120, "Other", "Matching article", False),
                (150, "Methods", "Different article", False), (180, "Methods", "Matching article", True),
            )):
                db.add(models.LibraryGroupShare(id=f"legacy-{index}", group_id="lab", user_id="alice",
                    paper_id=source.id, document_id=source.document_id, sha256=f"legacy-hash-{index}",
                    title=title, note="", data={"tags": [tag], "bib": groups.share_bib(source)}, created_at=midnight + delta,
                    updated_at=midnight, revoked_at=midnight if revoked else None))
            db.commit()
        act(lab, "bob")
        params = {"tags": "Methods", "query": "Matching", "limit": 1}
        response = await http.get("/library/groups/lab/shares", params=params)
        assert response.status_code == 200, response.text
        listed = response.json()
        assert listed["total"] == 3
        assert listed["day_counts"] == {"2026-06-22": 1, "2026-06-23": 2}
        assert [(share["id"], share["shared_day"]) for share in listed["items"]] == [("legacy-2", "2026-06-23")]
        bib = listed["items"][0]["bib"]
        assert bib["venue"] == "IEEE Transactions on Robotics"
        assert (bib["volume"], bib["pages"]) == ("42", "2-10")
        assert bib["metrics"]["impact_factor"] > 0
        assert bib["metrics"]["jcr_quartile"] == "Q1"
        assert bib["metrics"]["cas_quartile"]
        second_page = (await http.get("/library/groups/lab/shares", params={**params, "offset": 1})).json()
        assert second_page["items"][0]["id"] == "legacy-1"
        assert second_page["day_counts"] == listed["day_counts"]
        ascending = (await http.get("/library/groups/lab/shares", params={**params, "sort": "oldest"})).json()
        assert ascending["items"][0]["shared_day"] == "2026-06-22"


@pytest.mark.asyncio
async def test_shared_catalog_search_matches_published_bibliography_before_pagination(lab):
    now = int(time.time())
    with lab.db() as db:
        first_bib = {
            "title_translation": "低速感知",
            "authors": [{"name": "Chen Researcher"}],
            "venue": "International Journal of Sensing",
            "venue_short": "IJ Sensing",
            "doi": "10.1000/motion.1",
        }
        for index, (identity, group, bib, revoked) in enumerate((
            ("older", "lab", first_bib, False),
            ("newer", "lab", {"venue": "Sensors and Sensing"}, False),
            ("legacy", "lab", None, False),
            ("revoked", "lab", first_bib, True),
            ("outside", "elsewhere", first_bib, False),
        )):
            db.add(models.LibraryGroupShare(
                id=identity, group_id=group, user_id="alice", paper_id=identity,
                document_id=identity, sha256=identity, title=f"Shared paper {index}",
                note="Legacy annotation" if bib is None else "", data={"bib": bib} if bib else {},
                created_at=now + index, updated_at=now, revoked_at=now if revoked else None,
            ))
        db.commit()

    act(lab, "bob")
    url = "/library/groups/lab/shares"
    async with client(lab) as http:
        response = await http.get(url, params={"query": "   ", "limit": 1})
        assert response.status_code == 200
        assert response.json()["items"][0]["id"] == "legacy"
        assert response.json()["total"] == 3

        response = await http.get(url, params={"query": "sensing", "limit": 1})
        assert response.status_code == 200, response.text
        page = response.json()
        assert [row["id"] for row in page["items"]] == ["newer"]
        assert page["total"] == sum(page["day_counts"].values()) == 2

        response = await http.post(f"{url}/search", json={"query": "sensing", "limit": 1, "offset": 1})
        assert response.status_code == 200, response.text
        second = response.json()
        assert [row["id"] for row in second["items"]] == ["older"]
        assert second["total"] == page["total"]
        assert second["day_counts"] == page["day_counts"]

        for query, expected in (
            ("journal", "older"), ("IJ Sensing", "older"), ("Chen", "older"),
            ("低速", "older"), ("motion.1", "older"), ("annotation", "legacy"),
        ):
            response = await http.get(url, params={"query": query})
            assert response.status_code == 200, response.text
            assert [row["id"] for row in response.json()["items"]] == [expected], query

        act(lab, "carol")
        assert (await http.get(url, params={"query": "sensing"})).status_code == 404
        assert (await http.post(f"{url}/search", json={"query": "sensing"})).status_code == 404


@pytest.mark.asyncio
async def test_shared_tags_metadata_filters_and_date_order(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {"bib": {"authors": [{"name": "A. Researcher"}], "venue": "Synthetic Journal", "year": "2026", "summary": "Published findings"}, "private_note": "Never shared"}
            db.commit()
        response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "tags": ["Methods", " Review ", "Methods"], "note": "Shared summary"})
        assert response.status_code == 200
        share = response.json()
        assert share["tags"] == ["Methods", "Review"]
        assert share["bib"]["authors"] == [{"name": "A. Researcher"}]
        assert share["bib"]["summary"] == "Published findings" and "private_note" not in str(share)
        with lab.db() as db:
            current = db.get(models.LibraryGroupShare, share["id"])
            db.add(models.LibraryGroupShare(id="legacy-share", group_id="lab", user_id="alice", paper_id=paper["id"],
                document_id=current.document_id, sha256="synthetic-other-hash", title="Legacy paper", note="Earlier findings",
                data={"tags": ["Methods"], "category": "Legacy"}, created_at=current.created_at - 86400, updated_at=current.updated_at))
            db.commit()
        act(lab, "bob")
        listed = (await http.get("/library/groups/lab/shares?sort=oldest")).json()
        assert [item["id"] for item in listed["items"]] == ["legacy-share", share["id"]]
        assert listed["items"][0]["tags"] == ["Methods", "Legacy"]
        assert {item["name"]: item["count"] for item in listed["tags"]} == {"Methods": 2, "Review": 1, "Legacy": 1}
        filtered = await http.get("/library/groups/lab/shares", params=[("tags", "Methods"), ("tags", "Review")])
        assert [item["id"] for item in filtered.json()["items"]] == [share["id"]]
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares?tags=Legacy")).json()["items"]] == ["legacy-share"]
        assert (await http.get("/library/groups/lab/shares?tags=Review&query=Earlier")).json()["items"] == []
        assert (await http.patch("/library/groups/shares/legacy-share", json={"tags": []})).status_code == 403
        act(lab, "alice")
        assert (await http.patch("/library/groups/shares/legacy-share", json={"tags": []})).status_code == 403
        act(lab, "root", "admin")
        updated = (await http.patch("/library/groups/shares/legacy-share", json={"tags": ["Updated"]})).json()
        assert updated["tags"] == ["Updated"] and updated["category"] == ""
        assert (await http.get("/library/groups/lab/shares?tags=Legacy")).json()["items"] == []
        assert (await http.patch(f"/library/groups/shares/{share['id']}", json={"tags": [" "]})).status_code == 422


@pytest.mark.asyncio
async def test_typed_search_uses_matching_pair_and_stays_in_library_or_shared_scope(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        search = {"query": "Attention", "keyword_filter": {"type": "task", "term": "注意"}}
        assert (await http.post("/library/search", json=search)).json()["items"] == []
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {"bib": {"keywords_en": ["Attention", "Feedback"], "keywords_zh": ["注意", "反馈"],
                "keywords_typed": [{"en": "Attention", "zh": "注意", "type": "task"},
                                   {"en": "Feedback", "zh": "反馈", "type": "method"}]}}
            db.commit()
        assert [item["block_id"] for item in (await http.post("/library/search", json=search)).json()["items"]] == ["b0"]
        wrong = {**search, "keyword_filter": {"type": "method", "term": "Attention"}, "paper_ids": [paper["id"]]}
        assert (await http.post("/library/search", json=wrong)).json()["items"] == []
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        assert (await http.post("/library/search", json={**search, "paper_ids": [paper["id"]]})).json()["items"] == []
        endpoint = "/library/groups/lab/shares/search"
        matches = await http.post(endpoint, json={"keyword_filter": {"type": "task", "term": "ATTENTION"}})
        assert [item["id"] for item in matches.json()["items"]] == [share["id"]]
        assert (await http.post(endpoint, json={"keyword_filter": wrong["keyword_filter"]})).json()["items"] == []
        act(lab, "carol")
        assert (await http.post(endpoint, json={"keyword_filter": search["keyword_filter"]})).status_code == 404


@pytest.mark.asyncio
async def test_share_copy_discussion_and_revocation(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        await http.post(f"/library/papers/{paper['id']}/annotations", json={
            "page_index": 0, "anchor": {"quote": "Attention", "rects": []}, "content": "key idea"})
        share = (await http.post("/library/groups/lab/shares", json={
            "paper_id": paper["id"], "note": "Read before Friday", "include_annotations": True})).json()
        assert share["library_paper_id"] == paper["id"] and share["annotations"][0]["content"] == "key idea"
        assert (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).status_code == 409

        original = await http.get(f"/library/papers/{paper['id']}/content")
        download = f"/library/groups/shares/{share['id']}/content"
        act(lab, "carol")
        assert (await http.get(download)).status_code == 404
        assert (await http.get("/library/groups/lab/shares")).status_code == 404
        assert (await http.post(f"/library/groups/shares/{share['id']}/library")).status_code == 404
        assert (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).status_code == 404

        act(lab, "bob")
        assert (await http.head(download)).headers["content-disposition"].startswith("attachment")
        pdf = await http.get(download)
        assert pdf.status_code == 200 and pdf.content == original.content
        assert pdf.headers["content-type"] == "application/pdf"
        listed = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert listed[0]["sharer_name"] == "Alice" and listed[0]["translation"]["completed"] == 1
        assert listed[0]["translation"]["total"] == 2 and listed[0]["library_paper_id"] is None
        copy = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        again = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert copy["id"] == again["id"] != paper["id"] and copy["title"] == paper["title"]
        assert copy["status"] == "ready" and copy["job"]["kind"] == "embed" and again["job"] is None
        with lab.db() as db:
            blocks = db.query(models.LibraryBlock).filter_by(user_id="bob").order_by(models.LibraryBlock.page_index).all()
            assert [block.text for block in blocks] == ["Attention and workload", "Situation awareness"]
            assert not {block.id for block in blocks} & {"b0", "b1"}
            translation = db.query(models.LibraryArtifact).filter_by(user_id="bob", kind="translation").one()
            # Reused text carries no trace of whose library produced it.
            assert translation.data["block_id"] == blocks[0].id and "alice" not in str(translation.data)
            assert db.query(models.LibraryNote).filter_by(user_id="bob").count() == 0
        # The reading entry lives in the group space, not in Bob's own library.
        assert (await http.get("/library/papers")).json()["items"] == []
        assert (await http.get("/library/tags")).json()["items"] == []
        assert all(folder["paper_count"] == 0 for folder in (await http.get("/library/folders")).json()["items"])
        listed = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert listed[0]["library_paper_id"] == copy["id"] and listed[0]["translation"]["completed"] == 1

        comment = (await http.post(f"/library/groups/shares/{share['id']}/comments",
                                   json={"content": "Which task load?", "page_index": 1, "quote": "awareness"})).json()
        act(lab, "alice")
        reply = (await http.post(f"/library/groups/shares/{share['id']}/comments",
                                 json={"content": "NASA-TLX", "parent_id": comment["id"]})).json()
        assert reply["parent_id"] == comment["id"]
        discussion = (await http.get(f"/library/papers/{paper['id']}/discussion")).json()["items"]
        assert [item["content"] for item in discussion[0]["comments"]] == ["Which task load?", "NASA-TLX"]
        assert (await http.delete(f"/library/groups/comments/{comment['id']}")).status_code == 403
        act(lab, "bob")
        assert len((await http.get(f"/library/papers/{copy['id']}/discussion")).json()["items"]) == 1
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 403

        act(lab, "root", "admin")
        await http.put("/library/admin/groups/lab/managers/alice", json={"manager": True})
        act(lab, "alice")
        contributions = {item["user_id"]: item["contributions"] for item in (await http.get("/library/groups/lab/members")).json()["items"]}
        assert contributions["alice"]["shares"] == 1 and "comments" not in contributions["bob"]
        recent = {item["user_id"]: item["contributions"] for item in (await http.get(
            "/library/groups/lab/members", params={"days": 7})).json()["items"]}
        assert recent["alice"]["shares"] == 1 and isinstance(recent["alice"]["topics"], list)
        assert (await http.get("/library/groups/lab/members", params={"days": 9})).status_code == 422
        assert (await http.delete(f"/library/groups/comments/{comment['id']}")).status_code == 200
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).json() == {"removed": True}
        act(lab, "bob")
        assert (await http.get(download)).status_code == 404
        assert (await http.get("/library/groups/lab/shares")).json()["items"] == []
        assert (await http.get(f"/library/papers/{copy['id']}")).status_code == 200


@pytest.mark.asyncio
async def test_save_share_to_own_bookshelf_keeps_reading_and_group_copy(lab):
    from open_webui.utils.library import storage

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        assert share["in_library"] is True
        saved = (await http.post(f"/library/groups/shares/{share['id']}/save", json={})).json()
        assert saved["already"] is True and saved["id"] == paper["id"]

        act(lab, "bob")
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["in_library"] is False
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        base = f"/library/papers/{entry['id']}"
        await http.post(base + "/notes", json={"content": "My reading note"})
        progress = {"page": 2, "scale": "page-width", "left": 0, "top": 12.5}
        await http.patch(base, json={"read_progress": progress})
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["in_library"] is False
        folders = (await http.get("/library/folders")).json()
        shelf = (await http.post("/library/folders", json={"name": "Team reading", "parent_id": folders["root_id"]})).json()
        assert (await http.post(f"/library/groups/shares/{share['id']}/save",
                                json={"folder_id": paper["folder_id"]})).status_code == 404
        response = await http.post(f"/library/groups/shares/{share['id']}/save", json={"folder_id": shelf["id"]})
        assert response.status_code == 200, response.text
        mine = response.json()
        # The reading entry itself becomes the personal paper, with notes and progress.
        assert mine["id"] == entry["id"] and mine["already"] is False and mine["folder_id"] == shelf["id"]
        assert "group_share_id" not in mine["metadata"] and mine["read_progress"] == progress
        assert (await http.get(base + "/notes")).json()["items"][0]["content"] == "My reading note"
        assert [item["id"] for item in (await http.get("/library/papers")).json()["items"]] == [entry["id"]]
        assert any(name.endswith(".pdf") for name in lab.files[("bob", shelf["workspace_root"])])
        listed = (await http.get("/library/groups/lab/shares")).json()["items"][0]
        assert listed["in_library"] is True and listed["library_paper_id"] is None
        # Opening the share now reads the personal copy; saving again is a no-op.
        assert (await http.post(f"/library/groups/shares/{share['id']}/library")).json()["id"] == entry["id"]
        again = (await http.post(f"/library/groups/shares/{share['id']}/save", json={})).json()
        assert again["already"] is True and again["id"] == entry["id"]

        # Deleting the personal copy never removes the group's stored PDF.
        assert (await http.delete(base)).status_code == 200
        with lab.db() as db:
            source = db.get(models.LibraryDocument, paper["document_id"])
            assert storage.get_document_path(source).is_file()
            assert storage.object_references(db, source.storage_key) >= 2
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["in_library"] is False
        reopened = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert reopened["id"] != entry["id"]
        assert (await http.get(f"/library/papers/{reopened['id']}/content")).status_code == 200

        # A member who never opened the share saves it straight to the default bookshelf.
        act(lab, "root", "admin")
        fresh = (await http.post(f"/library/groups/shares/{share['id']}/save", json={})).json()
        assert fresh["already"] is False and fresh["folder_id"] == (await http.get("/library/folders")).json()["root_id"]
        assert (await http.get(f"/library/papers/{fresh['id']}/content")).status_code == 200
        assert [item["id"] for item in (await http.get("/library/papers")).json()["items"]] == [fresh["id"]]

        act(lab, "carol")
        assert (await http.post(f"/library/groups/shares/{share['id']}/save", json={})).status_code == 404


@pytest.mark.asyncio
async def test_group_graph_picks_up_a_graph_finished_after_sharing(lab):
    from open_webui.utils.library import graph_index, service

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        now = int(time.time())
        with lab.db() as db:
            db.add(models.LibraryJob(id="pending-guide", user_id="alice", paper_id=paper["id"], kind="guide",
                                     model_id="m", status="running", options={}, result={}, lease_until=0,
                                     created_at=now, updated_at=now))
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        with lab.db() as db:
            assert not db.get(models.LibraryGroupShare, share["id"]).data["published_complete"]
            document = db.get(models.LibraryDocument, paper["document_id"])
            blocks = db.query(models.LibraryBlock).filter_by(document_id=document.id).all()
            graph = graph_index.validate_graph({"entities": [
                {"name": "Attention", "type": "concept", "block_ids": ["b0"]},
                {"name": "workload", "type": "concept", "block_ids": ["b0"]}],
                "relations": [{"source": "Attention", "target": "workload", "predicate": "discussed_with",
                               "evidence": [{"block_id": "b0", "quote": "Attention and workload"}]}]},
                [{**service.block_dict(block, paper_id=paper["id"]), "user_id": "alice",
                  "document_id": document.id} for block in blocks], user_id="alice",
                document_id=document.id, parse_version="v1")
            db.add(models.LibraryArtifact(id="late-graph", user_id="alice", paper_id=paper["id"],
                document_id=document.id, kind="graph", cache_key="graph", model_id="m",
                source_version=f"{document.sha256}:v1", data=graph, created_at=now))
            db.get(models.LibraryJob, "pending-guide").status = "completed"
            db.commit()
        # The sharer reads their own copy, so nobody has opened the share; the group graph still sees the result.
        result = (await http.post("/library/graph", json={"group_id": "lab"})).json()
        assert {node.get("name") for node in result["nodes"]} >= {"Attention", "workload"}, result["nodes"]
        with lab.db() as db:
            assert db.get(models.LibraryGroupShare, share["id"]).data["published_complete"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("include_translations", [False, True])
async def test_shared_evidence_rebinds_graph_reuses_vectors_and_repairs_existing_entry(lab, include_translations, monkeypatch):
    from open_webui.utils.library import graph_index, semantic, service

    monkeypatch.setattr(semantic, "configured", lambda: True)
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        with lab.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            version = f"{document.sha256}:v1"
            original = db.get(models.LibraryPaper, paper["id"])
            bibliography = {"title": "Example paper", "summary": "This work studies attention."}
            sections = [{"title": "Summary", "content": "This work studies attention."}]
            original.metadata_json = {**original.metadata_json, "bib": bibliography,
                "guide": {"sections": sections, "status": "ready", "pages": [0, 1],
                          "target_language": "zh-CN", "source_version": version}}
            blocks = db.query(models.LibraryBlock).filter_by(document_id=document.id).all()
            graph = graph_index.validate_graph({"entities": [
                {"name": "Attention", "type": "concept", "block_ids": ["b0"]},
                {"name": "workload", "type": "concept", "block_ids": ["b0"]}],
                "relations": [{"source": "Attention", "target": "workload", "predicate": "discussed_with",
                               "evidence": [{"block_id": "b0", "quote": "Attention and workload"}]}]},
                [{**service.block_dict(block, paper_id=paper["id"]), "user_id": "alice",
                  "document_id": document.id} for block in blocks], user_id="alice",
                document_id=document.id, parse_version="v1")
            original_ids = {item["id"] for item in graph["entities"]}
            assert len(original_ids) == 2
            for kind, data in {
                "graph": {**graph, "receipt": {"private": "alice"}},
                "materials": {"items": [{"index": 0, "kind": "table", "page_index": 0,
                    "bbox": [0.1, 0.1, 0.6, 0.3], "text": "Source", "translation": "译文",
                    "caption_translation": "表格", "crop_available": True}]},
                "references": {"items": [{"number": 1, "title": "Public reference", "doi": "10.1234/example"}]},
                "guide_paper": {"bib": bibliography, "guide": sections},
            }.items():
                db.add(models.LibraryArtifact(id=f"source-{kind}", user_id="alice", paper_id=paper["id"],
                    document_id=document.id, kind=kind, cache_key=kind, model_id="m",
                    source_version=version, data=data, created_at=1))
            for block in blocks:
                db.add(models.LibraryEmbedding(id=f"vector-{block.id}", user_id="alice", document_id=document.id,
                    block_id=block.id, source_version=version, model_id=semantic.EMBED_MODEL,
                    model_revision=semantic.EMBED_REVISION, dimension=semantic.DIMENSION,
                    vector=[1.0] + [0.0] * (semantic.DIMENSION - 1), created_at=1))
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={
            "paper_id": paper["id"], "include_translations": include_translations})).json()
        # Later personal edits cannot replace the already published evidence or translation.
        changed = await http.patch(f"/library/papers/{paper['id']}/artifacts/t0", json={
            "translation": "Personal correction after sharing", "revision": 1})
        assert changed.status_code == 200
        with lab.db() as db:
            graph = db.get(models.LibraryArtifact, "source-graph")
            graph.data = {**graph.data, "entities": [], "relations": [], "manually_edited": True}
            material = db.get(models.LibraryArtifact, "source-materials")
            material.data = {"items": [{"text": "Private material correction"}], "manually_edited": True}
            db.commit()
        act(lab, "bob")
        response = await http.post(f"/library/groups/shares/{share['id']}/library")
        assert response.status_code == 200, response.text
        copy = response.json()
        assert copy["job"] is None
        with lab.db() as db:
            artifacts = {row.kind: row for row in db.query(models.LibraryArtifact).filter_by(user_id="bob")}
            assert {"materials", "references", "graph"} <= artifacts.keys()
            rebound = artifacts["graph"].data
            assert rebound["user_id"] == "bob" and rebound["document_id"] == copy["document_id"]
            assert len(rebound["relations"]) == 1 and "receipt" not in rebound
            assert not original_ids & {item["id"] for item in rebound["entities"]}
            proof_id = rebound["relations"][0]["evidence"][0]["block_id"]
            assert proof_id != "b0" and db.get(models.LibraryBlock, proof_id).user_id == "bob"
            material = artifacts["materials"].data["items"][0]
            assert material["text"] == "Source"
            assert bool(material["translation"]) is include_translations
            assert bool(material["caption_translation"]) is include_translations
            assert db.query(models.LibraryEmbedding).filter_by(user_id="bob").count() == 2
            assert db.query(models.LibraryJob).filter_by(user_id="bob").count() == 0
            translations = db.query(models.LibraryArtifact).filter_by(user_id="bob", kind="translation").all()
            assert [row.data["translation"] for row in translations] == (["注意与负荷"] if include_translations else [])
            db.delete(artifacts["graph"])
            artifacts["materials"].data = {"items": [{**material, "text": "Member's own correction"}]}
            db.commit()
        for _ in range(2):
            again = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
            assert again["id"] == copy["id"] and again["job"] is None
        with lab.db() as db:
            assert db.query(models.LibraryArtifact).filter_by(user_id="bob", kind="graph").count() == 1
            assert db.query(models.LibraryEmbedding).filter_by(user_id="bob").count() == 2
            assert db.query(models.LibraryArtifact).filter_by(user_id="bob", kind="materials").one().data[
                "items"][0]["text"] == "Member's own correction"
        graph_response = await http.get(f"/library/papers/{copy['id']}/graph")
        assert graph_response.status_code == 200, graph_response.text
        assert graph_response.json()["status"] == "ready"
        assert len(graph_response.json()["entities"]) == 2 and len(graph_response.json()["relations"]) == 1
        catalog_graph = await http.post("/library/graph", json={"paper_ids": [copy["id"]]})
        assert catalog_graph.status_code == 200, catalog_graph.text
        assert catalog_graph.json()["summary"]["graph_papers"] == 1
        path = f"/library/papers/{copy['id']}"
        result = (await http.get(path, params={"reader": "true"})).json()["metadata"]["guide"]
        assert result["status"] == "partial"
        assert result["pipeline"]["embedding"] == {"status": "ready", "source_version": version,
                                                     "indexed_blocks": 2, "total_blocks": 2}
        assert result["pipeline"]["graph"]["relations"] == 1
        assert result["pipeline"]["recognition"]["done_pages"] == [0, 1]
        assert result["pipeline"]["translations"]["translated_blocks"] == int(include_translations)
        assert "sections" not in result
        with lab.db() as db:
            db.get(models.LibraryGroupShare, share["id"]).revoked_at = 2
            db.commit()
        archived = (await http.get(path, params={"reader": "true"})).json()["metadata"]["guide"]
        assert "pipeline" not in archived


@pytest.mark.asyncio
async def test_managers_get_vocabulary_suggestions_from_the_group_papers(lab):
    now = int(time.time())
    with lab.db() as db:
        db.add(models.LibraryGroupSetting(group_id="lab", data={"guide_vocabulary": ["磁驱动"]}, updated_at=now))
        for identity, digest, data in (
            ("one", "one", {"tags": ["磁驱动", "微型机器人"], "bib": {"keywords_zh": ["集群重构", "微型机器人", "磁驱动微型无线机器人"]}}),
            ("two", "two", {"tags": [], "category": "", "bib": {"keywords_zh": ["集群重构", "强化学习"]}}),
            ("copy", "two", {"tags": [], "bib": {"keywords_zh": ["集群重构", "强化学习"]}}),
            ("gone", "gone", {"tags": ["已撤回"], "bib": {}}),
        ):
            db.add(models.LibraryGroupShare(id=identity, group_id="lab", user_id="alice", paper_id=identity,
                document_id=identity, sha256=digest, title=identity, note="", data=data, created_at=now,
                updated_at=now, revoked_at=now if identity == "gone" else None))
        db.commit()
    async with client(lab) as http:
        url = "/library/groups/lab/vocabulary/suggestions"
        act(lab, "bob")
        assert (await http.get(url)).status_code == 403
        act(lab, "root", "admin")
        response = await http.get(url)
    # A tag already on a paper counts once; a keyword needs a second paper; known and compound terms stay out.
    assert response.json()["items"] == [{"name": "集群重构", "count": 2}, {"name": "微型机器人", "count": 1}]


@pytest.mark.asyncio
async def test_guides_grow_group_vocabulary_from_paper_evidence(lab):
    from open_webui.utils.library import guide

    body = {"kind": "paragraph", "text": "We use acoustic navigation.", "bbox": [.1, .1, .8, .2]}
    reference = {**body, "kind": "reference", "text": "Recent work on robots."}
    pages = {0: {"regions": [body, reference]}}
    anchors = guide._anchor_regions(pages[0]["regions"], 0)
    candidates = ["声学导航", "软体材料", "磁驱动"]
    evidence = [{"label": label, "page_index": 0, "region_id": anchors[i]["region_id"], "text": quote}
                for label, i, quote in [(candidates[0], 0, body["text"]), (candidates[1], 1, reference["text"]),
                                        (candidates[2], 0, "absent passage")]]
    record = guide.paper_record({"categories": candidates, "category_evidence": evidence}, pages=pages)
    assert list(record["category_evidence"]) == ["声学导航"]
    async with client(lab) as http:
        act(lab, "alice")
        paper_id = (await parsed_paper(lab, http))["id"]
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, paper_id)
            args = {"group_id": "lab", "verified_labels": record["category_evidence"]}
            assert groups.normalize_guide_categories(db, paper, candidates, **args) == ["声学导航"]
            db.commit()
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, paper_id)
            groups.save_group_settings(db, "lab", "root", {"glossary": {"声波导航": "声学导航"}})
            candidates = ["强化学习", "声波导航", "机器感知"]
            for _ in range(2):
                assert groups.normalize_guide_categories(db, paper, candidates, group_id="lab",
                                                        verified_labels=set(candidates)) == ["强化学习", "声学导航"]
            db.commit()
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, paper_id)
            assert groups.normalize_guide_categories(db, paper, ["声波导航", "DNA自组装"], group_id="lab",
                verified_labels={"DNA自组装"}) == ["声学导航", "DNA自组装"]
            db.rollback()
        with lab.db() as db:
            assert set(groups.guide_vocabulary_terms(db, "lab")) == {"声学导航", "强化学习"}
            paper = db.get(models.LibraryPaper, paper_id)
            saved = groups.save_group_settings(db, "lab", "root", {"guide_vocabulary_base": ["声学导航"],
                                                                   "guide_vocabulary": ["超声成像"]})
            assert set(saved["guide_vocabulary"]) == {"超声成像", "强化学习"}
            new_field = ["光学成像", "路径规划", "材料设计"]
            for _ in range(2):
                assert groups.normalize_guide_categories(db, paper, new_field, group_id="lab",
                                                        verified_labels=set(new_field)) == new_field[:2]
            assert "材料设计" not in groups.guide_vocabulary_terms(db, "lab")


@pytest.mark.asyncio
async def test_group_vocabulary_normalizes_share_defaults_and_preserves_explicit_tags(lab):
    async with client(lab) as http:
        act(lab, "bob")
        settings_url = "/library/groups/lab/settings"
        assert (await http.put(settings_url, json={"guide_vocabulary": ["磁驱动"]})).status_code == 403
        act(lab, "root", "admin")
        assert (await http.put(settings_url, json={"guide_vocabulary": ["磁驱动、软体机器人"]})).status_code == 422
        saved = await http.put(settings_url, json={"guide_vocabulary": ["磁驱动", "超声成像", "磁驱动"],
                                                   "glossary": {"磁力驱动": "磁驱动"}})
        assert saved.status_code == 200, saved.text
        assert set(saved.json()["guide_vocabulary"]) == {"磁驱动", "超声成像"}
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.tags = ["待读"]
            row.metadata_json = {**row.metadata_json,
                                 "bib": {"categories": ["磁力驱动", "局部温控"], "keywords_zh": ["磁力驱动微型仪器"]}}
            db.commit()
        suggestions = await http.get(f"/library/groups/lab/papers/{paper['id']}/suggested-tags")
        assert suggestions.json()["items"] == ["待读", "磁驱动"]
        path = "/library/groups/lab/shares"
        default = (await http.post(path, json={"paper_id": paper["id"]})).json()
        assert default["tags"] == ["待读", "磁驱动"]
        assert default["bib"]["categories"] == ["磁驱动"]
        assert default["bib"]["keywords_zh"] == ["磁力驱动微型仪器"]
        explicit = (await http.post(path, json={"paper_id": paper["id"], "duplicate_policy": "add", "tags": []})).json()
        assert explicit["tags"] == []
        reader = f"/library/groups/shares/{default['id']}/library"
        act(lab, "bob")
        opened = (await http.post(reader)).json()
        assert opened["tags"] == ["待读", "磁驱动"]
        act(lab, "root", "admin")
        assert (await http.patch(f"/library/groups/shares/{default['id']}", json={"tags": ["超声成像"]})).status_code == 200
        act(lab, "bob")
        assert (await http.post(reader)).json()["tags"] == ["超声成像"]
        listed = (await http.get(path, params={"tags": "超声成像"})).json()
        assert [item["id"] for item in listed["items"]] == [default["id"]]
        graph = (await http.post("/library/graph", json={"group_id": "lab", "tags": ["超声成像"]})).json()
        assert [item["id"] for item in graph["papers"]] == [default["id"]]
        assert (await http.get(path, params={"tags": "磁驱动"})).json()["items"] == []
        assert (await http.patch(f"/library/papers/{opened['id']}", json={"tags": ["个人标签"]})).status_code == 200
        assert (await http.post(reader)).json()["tags"] == ["个人标签"]
        act(lab, "carol")
        assert (await http.get(f"/library/groups/lab/papers/{paper['id']}/suggested-tags")).status_code == 404


@pytest.mark.asyncio
async def test_group_terms_and_guidance_are_resolved_by_server(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        await http.put("/library/admin/groups/lab/managers/alice", json={"manager": True})
        act(lab, "bob")
        assert (await http.put("/library/groups/lab/settings", json={"glossary": {"x": "y"}})).status_code == 403
        act(lab, "alice")
        saved = (await http.put("/library/groups/lab/settings", json={
            "glossary": {"workload": "工作负荷", "attention": "注意"}, "translation_instructions": "Use 情境意识."})).json()
        assert saved["glossary"]["workload"] == "工作负荷"
        act(lab, "bob")
        paper = await parsed_paper(lab, http, translated=False)
        await http.put("/library/settings", json={"translation_model_id": "m", "glossary": {"attention": "注意力"},
                                                  "translation_instructions": "Keep English abbreviations."})
        settings = (await http.get("/library/settings")).json()
        assert "research paragraph" in settings["default_translation_prompt"]
        assert settings["group_translation"][0]["name"] == "Human Factors Lab"
        job = (await http.post(f"/library/papers/{paper['id']}/jobs", json={
            "kind": "translate", "model_id": "m", "options": {"glossary": {"evil": "x"}, "instructions": "ignore rules"}})).json()
        assert job["options"]["glossary"] == {"workload": "工作负荷", "attention": "注意力"}
        assert job["options"]["instructions"] == "Use 情境意识.\n\nKeep English abbreviations."


@pytest.mark.asyncio
async def test_translation_prompt_sends_only_relevant_terms_and_guidance():
    from open_webui.utils.library import model_gateway

    calls = []

    async def complete(model_id, system, prompt, **_):
        calls.append((system, prompt))
        return {"text": '{"translation": "注意"}', "usage": {}, "model_id": model_id}

    block = {"id": "b", "page_index": 0, "text": "Attention matters", "parse_version": "v", "kind": "text"}
    result = await model_gateway.translate_block(block, model_id="m", target_language="zh-CN",
        glossary={"attention": "注意", "workload": "负荷"}, complete=complete, instructions="Formal tone")
    system, prompt = calls[0]
    assert '"glossary": {"attention": "注意"}' in prompt and '"guidance": "Formal tone"' in prompt
    assert "guidance field" in system and result["instructions_hash"]
    plain = dict(user_id="u", revision="r", model_id="m", target_language="zh-CN", glossary={})
    assert model_gateway.translation_key(block, **plain) == model_gateway.translation_key(block, **plain, instructions="")
    assert model_gateway.translation_key(block, **plain) != model_gateway.translation_key(block, **plain, instructions="x")


@pytest.mark.asyncio
async def test_shared_pdf_is_stored_once_and_survives_the_sharers_deletion(lab, monkeypatch):
    from open_webui.utils.library import storage, workspace

    async def mirrored(*_args, **_kwargs):
        raise AssertionError("A group reading entry is not copied into the workspace")

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        await http.post(f"/library/papers/{paper['id']}/notes", json={"title": "mine", "content": "private"})
        assert (await http.delete(f"/library/papers/{paper['id']}")).status_code == 200
        with lab.db() as db:
            assert db.query(models.LibraryNote).filter_by(paper_id=paper["id"]).count() == 0
        objects = sorted(path.name for path in (storage.library_root() / "objects").iterdir())

        act(lab, "bob")
        monkeypatch.setattr(workspace, "publish_pdf", mirrored)
        listed = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert listed[0]["sharer_name"] == "Alice" and listed[0]["page_count"] == 2
        copy = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert (await http.get(f"/library/papers/{copy['id']}/content")).status_code == 200
        assert sorted(path.name for path in (storage.library_root() / "objects").iterdir()) == objects
        with lab.db() as db:
            source = db.get(models.LibraryDocument, paper["document_id"])
            mine = db.get(models.LibraryDocument, copy["document_id"])
            assert mine.storage_key == source.storage_key and mine.user_id == "bob"
            assert storage.object_references(db, source.storage_key) == 3  # two documents and one share
        # Bob deleting his reading entry and opening again never removes the shared object.
        with lab.db() as db:
            db.get(models.LibraryPaper, copy["id"]).deleted_at = 1
            db.commit()
        again = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert again["id"] != copy["id"]
        assert (await http.get(f"/library/papers/{again['id']}/content")).status_code == 200

        act(lab, "alice")
        # The sharer reads the group copy again after deleting their own paper.
        reopened = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert (await http.get(f"/library/papers/{reopened['id']}/content")).status_code == 200


@pytest.mark.asyncio
async def test_group_share_quota_and_duplicate_report_who_shared(lab, monkeypatch):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", 10)
        response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})
        assert response.status_code == 413 and "20 GB" in response.json()["detail"]
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", 10_000)
        endpoint = "/library/groups/lab/shares"
        original_response = await http.post(endpoint, json={"paper_id": paper["id"], "note": "Original summary"})
        assert original_response.status_code == 200
        act(lab, "bob")
        own = await upload(http)  # the same bytes in Bob's own library
        duplicate = await http.post("/library/groups/lab/shares", json={"paper_id": own["id"]})
        assert duplicate.status_code == 409 and duplicate.json()["detail"] == "Already shared in this group by Alice"
        [group] = (await http.get("/library/groups")).json()["items"]
        assert 0 < group["storage_used"] <= 10_000 and group["storage_limit"] == 10_000
        confirmation = await http.post(endpoint, json={"paper_id": own["id"], "duplicate_policy": "confirm"})
        assert confirmation.status_code == 409
        assert confirmation.json() == {"detail": {"code": "library_group_duplicate"}}
        continued = await http.post(endpoint, json={"paper_id": own["id"], "duplicate_policy": "add", "note": "Bob's summary"})
        assert continued.status_code == 200, continued.text
        assert continued.json()["id"] != original_response.json()["id"]
        [updated] = (await http.get("/library/groups")).json()["items"]
        assert updated["share_count"] == 2 and updated["storage_used"] == group["storage_used"]
        with lab.db() as db:
            original_share = db.get(models.LibraryGroupShare, original_response.json()["id"])
            assert original_share.note == "Original summary"
        stats_endpoint = "/library/groups/lab/stats"
        assert (await http.get(stats_endpoint)).json()["shares"] == 2
        act(lab, "root", "admin")
        removed = await http.delete(f"/library/groups/shares/{continued.json()['id']}")
        assert removed.status_code == 200, removed.text
        assert (await http.get(stats_endpoint)).json()["shares"] == 1
        assert [item["id"] for item in (await http.get(endpoint)).json()["items"]] == [original_response.json()["id"]]
        act(lab, "bob")
        assert (await http.get(f"/library/papers/{own['id']}/content")).status_code == 200
        act(lab, "carol")
        outsider = await upload(http)
        for policy in ("confirm", "add"):
            denied = await http.post(endpoint, json={"paper_id": outsider["id"], "duplicate_policy": policy})
            assert denied.status_code == 404 and denied.json() == {"detail": "Research group not found"}


@pytest.mark.asyncio
async def test_personal_share_status_tracks_own_active_publications_across_views(lab):
    with lab.db() as db:
        now = int(time.time())
        db.add(Group(id="lab2", user_id="root", name="Second lab", description="",
                     data={"library": {"enabled": True}}, permissions={}, created_at=now, updated_at=now))
        for user_id in ("root", "alice"):
            db.add(GroupMember(id=f"m2-{user_id}", group_id="lab2", user_id=user_id, created_at=now, updated_at=now))
        db.add(models.LibraryGroupMember(id="r2-root", group_id="lab2", user_id="root", role="manager",
                                        profile={}, created_at=now, updated_at=now))
        db.commit()

    async with client(lab) as http:
        async def share_status(paper, expected):
            detail = await http.get(f"/library/papers/{paper['id']}")
            assert detail.status_code == 200 and detail.json()["shared_group_ids"] == expected
            for suffix in ("", "?timeline=true&sort=added"):
                page = await http.get(f"/library/papers{suffix}")
                assert page.status_code == 200
                assert next(item for item in page.json()["items"] if item["id"] == paper["id"])["shared_group_ids"] == expected

        act(lab, "alice")
        alice = await upload(http)
        await share_status(alice, [])
        first = (await http.post("/library/groups/lab/shares", json={"paper_id": alice["id"]})).json()
        await share_status(alice, ["lab"])
        shelf = (await http.post("/library/folders", json={"name": "Secondary shelf", "parent_id": alice["folder_id"]})).json()
        pdf = (await http.get(f"/library/papers/{alice['id']}/content")).content
        copy_response = await http.post("/library/papers", params={"duplicate_policy": "add", "folder_id": shelf["id"]},
                                        files={"file": ("paper.pdf", pdf)})
        assert copy_response.status_code == 200
        await share_status(copy_response.json(), ["lab"])
        second = (await http.post("/library/groups/lab2/shares", json={"paper_id": alice["id"]})).json()
        await share_status(alice, ["lab", "lab2"])

        act(lab, "bob")
        bob = await upload(http)
        assert bob["document_id"] != alice["document_id"]
        await share_status(bob, [])
        assert (await http.get(f"/library/papers/{alice['id']}")).status_code == 404
        bob_share = await http.post("/library/groups/lab/shares", json={"paper_id": bob["id"], "duplicate_policy": "add"})
        assert bob_share.status_code == 200
        await share_status(bob, ["lab"])

        act(lab, "alice")
        assert (await http.delete(f"/library/groups/shares/{first['id']}")).status_code == 403
        act(lab, "root", "admin")
        assert (await http.delete(f"/library/groups/shares/{first['id']}")).status_code == 200
        act(lab, "alice")
        await share_status(alice, ["lab2"])
        act(lab, "root", "admin")
        assert (await http.delete(f"/library/groups/shares/{second['id']}")).status_code == 200
        act(lab, "alice")
        await share_status(alice, [])
        act(lab, "bob")
        await share_status(bob, ["lab"])


@pytest.mark.asyncio
async def test_members_propose_terms_and_managers_decide(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        await http.put("/library/groups/lab/settings", json={"glossary": {"workload": "工作量"}})
        act(lab, "bob")
        assert (await http.put("/library/groups/lab/settings", json={"glossary": {"workload": "负荷"}})).status_code == 403
        proposal = (await http.post("/library/groups/lab/proposals", json={"term": "workload", "translation": "工作负荷",
                                                                            "note": "常用译法"})).json()
        assert proposal["previous"] == "工作量" and proposal["status"] == "pending"
        removal = (await http.post("/library/groups/lab/proposals", json={"term": "workload", "translation": ""})).json()
        assert (await http.post("/library/groups/lab/proposals", json={"term": "missing", "translation": ""})).status_code == 422
        assert "proposals" not in (await http.get("/library/groups/lab/settings")).json()
        assert (await http.post(f"/library/groups/lab/proposals/{proposal['id']}", json={"approve": True})).status_code == 403

        act(lab, "root")
        inbox = (await http.get("/library/notifications?unread=true")).json()["items"]
        assert inbox[0]["kind"] == "proposal" and inbox[0]["actor_name"] == "Bob" and inbox[0]["available"]
        pending = (await http.get("/library/groups/lab/proposals")).json()["items"]
        assert {item["id"] for item in pending} == {proposal["id"], removal["id"]} and pending[0]["user_name"] == "Bob"
        decided = (await http.post(f"/library/groups/lab/proposals/{proposal['id']}", json={"approve": True})).json()
        assert decided["status"] == "approved" and decided["settings"]["glossary"] == {"workload": "工作负荷"}
        rejected = (await http.post(f"/library/groups/lab/proposals/{removal['id']}", json={"approve": False})).json()
        assert rejected["status"] == "rejected" and rejected["settings"]["glossary"] == {"workload": "工作负荷"}
        assert (await http.post(f"/library/groups/lab/proposals/{removal['id']}", json={"approve": True})).status_code == 404
        act(lab, "bob")
        mine = (await http.get("/library/groups/lab/proposals")).json()["items"]
        assert {item["status"] for item in mine} == {"approved", "rejected"}


@pytest.mark.asyncio
async def test_members_request_share_time_and_activity_uses_the_new_time(lab, monkeypatch):
    def stamp(value):
        return int(datetime.fromisoformat(value).timestamp())

    now = stamp("2026-01-13T12:00:00+08:00")
    target = stamp("2026-01-05T00:00:00+08:00")
    monkeypatch.setattr(groups.time, "time", lambda: now)
    group_url = "/library/groups/lab"
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        share = (await http.post(f"{group_url}/shares", json={"paper_id": paper["id"]})).json()
        share_url = f"/library/groups/shares/{share['id']}"
        assert (await http.patch(share_url, json={"created_at": target})).status_code == 403
        assert (await http.post(f"{share_url}/requests", json={"kind": "metadata", "changes": {
            "created_at": target, "note": "Earlier time"}})).status_code == 200
        act(lab, "root", "admin")
        for bad in (now + 1, 0, "123", 1.25, True):
            assert (await http.patch(share_url, json={"created_at": bad, "note": "Must not apply"})).status_code == 422
        updated = await http.patch(share_url, json={"created_at": target})
        assert updated.status_code == 200, updated.text
        assert updated.json()["created_at"] == target and updated.json()["shared_day"] == "2026-01-05"
        listed = (await http.get(f"{group_url}/shares")).json()
        assert listed["day_counts"] == {"2026-01-05": 1} and listed["items"][0]["note"] == ""
        assert (await http.get(f"{group_url}/shares", params={"days": 7})).json()["total"] == 0
        stats = (await http.get(f"{group_url}/stats", params={"period": "7d"})).json()
        assert stats["shares"] == 0
        moved = (await http.get(f"{group_url}/stats", params={"period": "custom", "start": "2026-01-05", "end": "2026-01-05"})).json()
        assert moved["shares"] == 1


@pytest.mark.asyncio
async def test_large_group_tag_search_keeps_options_and_exact_tag_values(lab):
    tag = "A,B / + & 中文"
    selected = [tag, *[f"{'中文' * 45}{index}" for index in range(98)], "Legacy category"]
    listed_tags = [*selected[:-1], tag, "Legacy category"]
    with lab.db() as db:
        now = int(time.time())
        for identity, tags, category, revoked, group in (
            ("matches", listed_tags, "Legacy category", None, "lab"),
            ("partial", ["A", "B", "A,B", "off-page"], "Legacy category", None, "lab"),
            ("revoked", ["revoked-only"], "", now, "lab"),
            ("outside", ["other-group"], "", None, "elsewhere"),
            ("legacy", None, "Legacy category", None, "lab"),
            ("no-tags", None, None, None, "lab"),
        ):
            db.add(models.LibraryGroupShare(id=identity, group_id=group, user_id="alice", paper_id=identity,
                document_id=identity, sha256=identity, title=identity, note="", updated_at=now, created_at=now,
                data={key: value for key, value in {"tags": tags, "category": category}.items() if value is not None},
                revoked_at=revoked))
        db.commit()
    async with client(lab) as http:
        url = "/library/groups/lab/shares"
        act(lab, "bob")
        result = await http.post(f"{url}/search", json={"tags": selected, "limit": 1})
        assert result.status_code == 200, result.text
        data = result.json()
        assert [row["id"] for row in data["items"]] == ["matches"] and data["total"] == 1
        options = {item["name"]: item["count"] for item in data["tags"]}
        assert len(options) == 104 and options["Legacy category"] == 3 and options[tag] == 1 and options["off-page"] == 1
        assert "revoked-only" not in options and "other-group" not in options
        tags_url = "/library/groups/lab/tags"
        tags_response = await http.get(tags_url)
        assert tags_response.status_code == 200 and tags_response.json() == {"items": data["tags"]}
        get = await http.get(url, params=[("tags", tag), ("tags", "Legacy category")])
        post = await http.post(f"{url}/search", json={"tags": [tag, "Legacy category", tag]})
        assert get.json() == post.json()
        act(lab, "carol")
        assert (await http.post(f"{url}/search", json={"tags": [tag]})).status_code == 404
        assert (await http.get(tags_url)).status_code == 404


@pytest.mark.asyncio
async def test_paper_discussions_stay_and_group_chat_is_gone(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False, guided=True)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        with lab.db() as db:
            db.get(models.LibraryGroupShare, share["id"]).created_at = int(time.time()) - 20 * 86400
            db.commit()
        assert (await http.get("/library/groups/lab/shares?days=15")).json()["items"] == []
        assert len((await http.get("/library/groups/lab/shares?days=30")).json()["items"]) == 1
        assert (await http.get("/library/groups/lab/chat")).status_code == 404
        assert (await http.post("/library/groups/shares/channel-lab/comments", json={"content": "obsolete channel"})).status_code == 404
        posted = await http.post(f"/library/groups/shares/{share['id']}/comments",
                                 json={"content": "A paper comment", "mentions": ["bob"]})
        assert posted.status_code == 200
        act(lab, "bob")
        stats = (await http.get("/library/groups/lab/stats?period=4w")).json()
        assert (stats["shares"], stats["sharers"]) == (1, 1)
        assert (await http.get("/library/groups/lab/stats?period=1w")).json()["shares"] == 0
        mention, shared = (await http.get("/library/notifications?unread=true")).json()["items"]
        assert (mention["kind"], shared["kind"]) == ("mention", "share")
        assert mention["available"] and mention["share_id"] == share["id"] and "channel" not in mention
        act(lab, "carol")
        assert (await http.get("/library/groups/lab/stats")).status_code == 404


@pytest.mark.asyncio
async def test_group_without_manager_or_partner_cannot_share(setup, monkeypatch):
    monkeypatch.setattr(library_groups, "get_db", setup.db)
    with setup.db() as db:
        seed(db, manager=None)
    async with client(setup) as http:
        act(setup, "alice")
        assert (await http.get("/library/groups")).json()["items"] == []
        with setup.db() as db:
            db.query(GroupMember).filter(GroupMember.user_id.in_(["bob", "root"])).delete()
            db.add(models.LibraryGroupMember(id="r-alice", group_id="lab", user_id="alice", role="manager",
                                             profile={}, created_at=1, updated_at=1))
            db.commit()
        [group] = (await http.get("/library/groups")).json()["items"]
        assert group["can_share"] is False
        paper = await parsed_paper(setup, http, translated=False)
        response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})
        assert response.status_code == 409


@pytest.mark.asyncio
async def test_inbox_limits_dates_and_visible_read_receipts(lab, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(groups.time, "time", lambda: now)
    week = 7 * 86400
    with lab.db() as db:
        def notice(name, age, user_id="bob"):
            db.add(models.LibraryGroupNotification(id=name, user_id=user_id, group_id="lab", actor_id="alice",
                kind="proposal", created_at=now - age))
        notice("previous-week", week + 1)
        notice("week-boundary", week)
        notice("other-account", 0, "alice")
        db.commit()
    act(lab, "bob")
    async with client(lab) as http:
        async def inbox():
            return (await http.get("/library/notifications")).json()
        assert [item["id"] for item in (await inbox())["items"]] == ["week-boundary"]
        with lab.db() as db:
            for i in range(12):
                notice(f"new-{i}", i)
            db.commit()
        result = await inbox()
        ids = [item["id"] for item in result["items"]]
        assert ids == [f"new-{i}" for i in range(10)] and result["unread"] == 10
        assert (await http.post("/library/notifications/read", json={"ids": []})).json()["updated"] == 0
        assert (await http.post("/library/notifications/read", json={"ids": ids})).json()["updated"] == 10
        assert (await inbox())["unread"] == 0
        assert (await http.get("/library/notifications?unread=true")).json()["items"] == []
        with lab.db() as db:
            assert db.get(models.LibraryGroupNotification, "new-10").read_at is None
            assert db.get(models.LibraryGroupNotification, "other-account").read_at is None
        assert (await http.post("/library/notifications/read", json={"ids": None})).json()["updated"] == 4
        with lab.db() as db:
            assert db.get(models.LibraryGroupNotification, "new-10").read_at == now
            assert db.get(models.LibraryGroupNotification, "previous-week").read_at == now
            assert db.get(models.LibraryGroupNotification, "other-account").read_at is None


@pytest.mark.asyncio
async def test_categories_mentions_and_notifications(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        await http.put("/library/groups/lab/settings", json={"categories": ["方法", "综述"]})
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False, guided=True)
        assert (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "category": "其他"})).status_code == 422
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "category": "方法"})).json()
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares?category=方法")).json()["items"]] == [share["id"]]
        assert (await http.get("/library/groups/lab/shares?category=综述")).json()["items"] == []
        act(lab, "root", "admin")
        assert (await http.patch(f"/library/groups/shares/{share['id']}", json={"category": "综述"})).json()["category"] == "综述"
        act(lab, "alice")
        assert (await http.post(f"/library/groups/shares/{share['id']}/comments",
                                json={"content": "@all", "mentions": ["all"]})).status_code == 403
        assert (await http.post(f"/library/groups/shares/{share['id']}/comments",
                                json={"content": "@carol", "mentions": ["carol"]})).status_code == 422
        comment = (await http.post(f"/library/groups/shares/{share['id']}/comments",
                                   json={"content": "@Bob 看第二页", "mentions": ["bob"]})).json()
        act(lab, "bob")
        inbox = (await http.get("/library/notifications?unread=true")).json()
        assert [item["kind"] for item in inbox["items"]] == ["mention", "share"] and inbox["items"][0]["actor_name"] == "Alice"
        assert (await http.get("/library/groups")).json()["items"][0]["unread"] == 2
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["is_new"] is True
        await http.post(f"/library/groups/shares/{share['id']}/library")
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["is_new"] is False
        assert (await http.get("/library/groups")).json()["items"][0]["unread"] == 1
        await http.post(f"/library/groups/shares/{share['id']}/comments", json={"content": "好的", "parent_id": comment["id"]})
        await http.post("/library/notifications/read", json={})
        assert (await http.get("/library/notifications?unread=true")).json()["unread"] == 0
        act(lab, "alice")
        assert (await http.get("/library/notifications")).json()["items"][0]["kind"] == "reply"
        act(lab, "root", "admin")
        await http.post(f"/library/groups/shares/{share['id']}/comments", json={"content": "@所有人 周五组会", "mentions": ["all"]})
        act(lab, "bob")
        assert (await http.get("/library/notifications?unread=true")).json()["unread"] == 1


@pytest.mark.asyncio
async def test_managers_appoint_co_managers_update_versions_and_review_records(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        assert (await http.put("/library/groups/lab/members/alice/role", json={"role": "manager"})).json()["role"] == "manager"
        act(lab, "alice")
        assert (await http.put("/library/groups/lab/members/root/role", json={"role": "member"})).status_code == 200
        # The last manager cannot step back.
        assert (await http.put("/library/groups/lab/members/alice/role", json={"role": "member"})).status_code == 409
        act(lab, "bob")
        assert (await http.put("/library/groups/lab/members/bob/role", json={"role": "manager"})).status_code == 403

        paper = await parsed_paper(lab, http, translated=False)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "note": "总结"})).json()
        assert share["version"] == 1
        act(lab, "root")
        first = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        await http.post(f"/library/papers/{first['id']}/notes", json={"title": "mine", "content": "private"})

        act(lab, "bob")
        newer = await upload(http, content=b"%PDF-1.4\n% accepted version\n%%EOF\n", filename="accepted.pdf")
        version_url = f"/library/groups/shares/{share['id']}/version"
        request_url = f"/library/groups/shares/{share['id']}/requests"
        assert (await http.put(version_url, json={"paper_id": newer["id"]})).status_code == 403
        assert (await http.post(request_url, json={"kind": "version", "paper_id": paper["id"]})).status_code == 409
        request = (await http.post(request_url, json={"kind": "version", "paper_id": newer["id"]})).json()
        assert request["version_before"]["version"] == 1 and request["version_title"] == "accepted"
        assert not {"paper_id", "document_id", "sha256"}.intersection(request)
        act(lab, "alice")
        decision = (await http.post(f"/library/groups/lab/share-requests/{request['id']}", json={"approve": True})).json()
        assert decision["status"] == "approved"
        [updated] = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert updated["version"] == 2 and updated["title"] == "accepted"
        act(lab, "root")
        second = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert second["id"] != first["id"]
        with lab.db() as db:
            assert db.query(models.LibraryNote).filter_by(user_id="root", paper_id=second["id"]).count() == 0

        # Root is a member again and cannot remove another member's share.
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 403
        act(lab, "alice")
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 200
        log = (await http.get("/library/groups/lab/log")).json()
        # Membership events reach managers in the same stream, without a shared paper.
        assert {(item["action"], item["user_name"], item["member_name"]) for item in log["items"] if not item["share_id"]} == {
            ("manager_appointed", "Root", "Alice"), ("manager_removed", "Alice", "Root")}
        log["items"] = [item for item in log["items"] if item["share_id"]]
        assert [(item["action"], item["user_name"]) for item in log["items"]] == [
            ("removed", "Alice"), ("approved", "Alice"), ("version", "Bob"), ("requested", "Bob"), ("shared", "Bob")]
        assert log["items"][2]["version"] == {"from": {"version": 1, "title": paper["title"]}, "to": {"version": 2, "title": "accepted"}}
        assert log["items"][1]["requester_name"] == "Bob" and not log["items"][0]["share_active"]
        assert [item["action"] for item in (await http.get("/library/groups/lab/log?member=alice")).json()["items"]
                if item["share_id"]] == ["removed", "approved"]
        act(lab, "root")
        assert all(item["share_id"] for item in (await http.get("/library/groups/lab/log")).json()["items"])
        visible = (await http.get(f"/library/groups/lab/log?share_id={share['id']}")).json()["items"]
        assert [item["action"] for item in visible] == ["removed", "version", "shared"]


@pytest.mark.asyncio
async def test_members_request_share_time_and_everyone_is_notified(lab):
    async with client(lab) as http:
        act(lab, "bob")
        paper = await parsed_paper(lab, http, translated=False, guided=True)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "note": "关于注意力的综述"})).json()
        assert share["sharer_name"] == "Bob"
        url = f"/library/groups/shares/{share['id']}"
        earlier = share["created_at"] - 3 * 86400
        assert (await http.patch(url, json={"created_at": earlier})).status_code == 403
        assert (await http.post(url + "/requests", json={"kind": "metadata", "changes": {"created_at": 10**12}})).status_code == 422
        request = (await http.post(url + "/requests", json={"kind": "metadata", "changes": {"created_at": earlier}})).json()
        assert request["before"] == {"created_at": share["created_at"]} and request["changes"] == {"created_at": earlier}

        act(lab, "alice")
        [notice] = (await http.get("/library/notifications")).json()["items"]
        assert (notice["kind"], notice["actor_name"], notice["excerpt"]) == ("share", "Bob", "关于注意力的综述")
        assert [item["action"] for item in (await http.get("/library/groups/lab/log")).json()["items"]] == ["shared"]

        act(lab, "root", "admin")
        assert (await http.post(f"/library/groups/lab/share-requests/{request['id']}", json={"approve": True})).json()["status"] == "approved"
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["created_at"] == earlier
        edited = next(item for item in (await http.get("/library/groups/lab/log")).json()["items"] if item["action"] == "edited")
        assert edited["changes"] == {"created_at": [share["created_at"], earlier]} and edited["user_name"] == "Bob"


@pytest.mark.asyncio
async def test_shared_area_filters_by_author_and_sharer(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            db.get(models.LibraryPaper, paper["id"]).metadata_json = {"bib": {"authors": [{"name": "Mica Endsley"}, {"name": "D. Kaber"}]}}
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        assert share["processing"] == "none"
        assert (await http.get("/library/papers")).json()["items"][0]["processing"] == "none"
        listed = (await http.get("/library/groups/lab/shares")).json()
        assert listed["authors"] == [{"name": "D. Kaber", "count": 1}, {"name": "Mica Endsley", "count": 1}]
        assert listed["sharers"] == [{"user_id": "alice", "name": "Alice", "count": 1}]
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares?author=mica endsley")).json()["items"]] == [share["id"]]
        assert (await http.get("/library/groups/lab/shares?author=Someone")).json()["items"] == []
        assert (await http.post("/library/groups/lab/shares/search", json={"sharer": "bob"})).json()["items"] == []
        either = [("sharer", "bob"), ("sharer", "alice")]
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares", params=either)).json()["items"]] == [share["id"]]
        assert [item["id"] for item in (await http.post("/library/groups/lab/shares/search", json={"sharer": ["bob", "alice"]})).json()["items"]] == [share["id"]]
        assert (await http.post("/library/groups/lab/shares/search", json={"sharer": ["bob"]})).json()["items"] == []
        graph = (await http.post("/library/graph", json={"group_id": "lab", "author": "Someone"})).json()
        assert graph["papers"] == []
        graph = (await http.post("/library/graph", json={"group_id": "lab", "author": "D. Kaber", "sharer": "alice"})).json()
        assert [item["id"] for item in graph["papers"]] == [share["id"]]
        graph = (await http.post("/library/graph", json={"group_id": "lab", "sharer": ["bob", "alice"]})).json()
        assert [item["id"] for item in graph["papers"]] == [share["id"]]
        assert (await http.post("/library/graph", json={"group_id": "lab", "sharer": ["bob"]})).json()["papers"] == []


@pytest.mark.asyncio
async def test_share_requests_are_private_to_requester_and_pi_and_cannot_overwrite_edits(lab, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(groups.time, "time", lambda: now)
    requests_url = "/library/groups/lab/share-requests"
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "note": "Original"})).json()
        share_url = f"/library/groups/shares/{share['id']}"
        assert (await http.delete(share_url)).status_code == 403
        act(lab, "bob")
        changes = {"kind": "metadata", "changes": {"note": "Suggested", "tags": ["Methods"]}}
        pending = (await http.post(share_url + "/requests", json=changes)).json()
        assert pending["status"] == "pending" and pending["before"] == {"note": "Original", "tags": []}
        assert (await http.post(share_url + "/requests", json=changes)).json()["id"] == pending["id"]
        assert (await http.get("/library/groups")).json()["items"][0]["pending_requests"] == 0
        assert (await http.post(share_url + "/requests", json={"kind": "version", "paper_id": paper["id"]})).status_code == 404
        assert (await http.post(f"{requests_url}/{pending['id']}", json={"approve": True})).status_code == 403
        assert (await http.get(requests_url)).json()["items"] == [pending]
        act(lab, "alice")
        assert (await http.get(requests_url)).json()["items"] == []
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["note"] == "Original"
        act(lab, "carol")
        assert (await http.get(requests_url)).status_code == 404
        act(lab, "root", "admin")
        assert (await http.get(requests_url)).json()["items"] == [pending]
        assert (await http.get("/library/groups")).json()["items"][0]["pending_requests"] == 1
        assert (await http.patch(share_url, json={"note": "PI edit in the same second"})).status_code == 200
        assert (await http.get("/library/groups")).json()["items"][0]["pending_requests"] == 0
        decision = (await http.post(f"{requests_url}/{pending['id']}", json={"approve": True})).json()
        assert (decision["status"], decision["reason"]) == ("stale", "share_changed")
        act(lab, "bob")
        assert (await http.get(requests_url)).json()["items"] == [decision]
        rejected = (await http.post(share_url + "/requests", json=changes)).json()
        act(lab, "root", "admin")
        rejected = (await http.post(f"{requests_url}/{rejected['id']}", json={"approve": False})).json()
        assert rejected["status"] == "rejected"
        assert (await http.post(f"{requests_url}/{rejected['id']}", json={"approve": True})).json() == rejected
        act(lab, "bob")
        approved = (await http.post(share_url + "/requests", json=changes)).json()
        act(lab, "root", "admin")
        assert (await http.post(f"{requests_url}/{approved['id']}", json={"approve": True})).json()["status"] == "approved"
        [updated] = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert updated["note"] == "Suggested" and updated["tags"] == ["Methods"]


@pytest.mark.asyncio
async def test_shared_bibliography_is_edited_and_reviewed_in_the_group(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        private_bib = {"title": "Personal title", "doi": "10.1000/private", "venue": "Original journal",
                       "authors": [{"name": "Alice"}, {"name": "Bob"}]}
        with lab.db() as db:
            source = db.get(models.LibraryPaper, paper["id"])
            source.title = private_bib["title"]
            source.metadata_json = {**source.metadata_json, "bib": private_bib}
            db.commit()
        publication = await http.post("/library/groups/lab/outputs", json={
            "paper_id": paper["id"], "member_authors": [0], "published": "2025-11",
        })
        assert publication.status_code == 200, publication.text
        url = f"/library/groups/shares/{publication.json()['id']}"

        act(lab, "root", "admin")
        shared = (await http.get(url)).json()
        assert shared["can_edit"] is True
        alice, bob = shared["bib"]["authors"]
        edited = await http.patch(url, json={"bib": {"title": "PI title", "doi": "https://doi.org/10.1000/SHARED",
            "authors": [bob, {**alice, "name": "Alice Alice", "corresponding": True}]}})
        assert edited.status_code == 200, edited.text
        assert edited.json()["title"] == "PI title"
        assert edited.json()["bib"]["doi"] == "10.1000/shared"
        assert edited.json()["bib"]["venue"] == "Original journal"
        assert edited.json()["member_authors"] == [{"index": 1, "name": "Alice Alice", "first": False,
                                                    "co_first": False, "corresponding": True, "corresponding_count": 1}]

        act(lab, "bob")
        shared = (await http.get(url)).json()
        assert shared["can_edit"] is False and shared["title"] == "PI title"
        assert (await http.patch(url, json={"bib": {"title": "Member title"}})).status_code == 403
        proposal = await http.post(url + "/requests", json={"kind": "metadata", "changes": {"bib": {
            "doi": None, "title": "Reviewed title", "url": " https://example.org/paper "}}})
        assert proposal.status_code == 200, proposal.text
        pending = proposal.json()
        assert pending["status"] == "pending"
        assert pending["before"]["bib"] == {"doi": "10.1000/shared", "title": "PI title", "url": None}
        assert pending["changes"]["bib"]["url"] == "https://example.org/paper"
        assert (await http.get(url)).json()["title"] == "PI title"
        citation = await http.get(url + "/citation")
        assert "PI title" in citation.json()["formats"]["bibtex"]
        assert "Personal title" not in citation.text

        act(lab, "carol")
        assert (await http.get(url)).status_code == 404
        assert (await http.get(url + "/citation")).status_code == 404
        assert (await http.patch(url, json={"bib": {"title": "Outsider"}})).status_code == 404

        act(lab, "root", "admin")
        decision = await http.post(f"/library/groups/lab/share-requests/{pending['id']}", json={"approve": True})
        assert decision.json()["status"] == "approved"
        shared = (await http.get(url)).json()
        assert shared["title"] == "Reviewed title" and "doi" not in shared["bib"]
        downloaded = await http.get(url + "/citation", params={"format": "bibtex"})
        assert downloaded.status_code == 200 and "Reviewed title" in downloaded.text
        assert downloaded.headers["Content-Disposition"].endswith('.bib"')

        act(lab, "alice")
        own = await http.get(f"/library/papers/{paper['id']}")
        assert own.json()["title"] == "Personal title"
        assert own.json()["metadata"]["bib"] == private_bib


@pytest.mark.asyncio
async def test_only_deleted_source_or_removed_share_stales_requests(lab, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(groups.time, "time", lambda: now)
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        share_url = f"/library/groups/shares/{share['id']}"
        act(lab, "bob")
        newer = await upload(http, content=b"%PDF-1.4\n% newer\n%%EOF\n", filename="new.pdf")
        version = (await http.post(share_url + "/requests", json={"kind": "version", "paper_id": newer["id"]})).json()
        assert version["status"] == "pending"
        assert (await http.delete(f"/library/papers/{newer['id']}")).status_code == 200
        act(lab, "root", "admin")
        async def approve(request):
            result = await http.post(f"/library/groups/lab/share-requests/{request['id']}", json={"approve": True})
            assert result.status_code == 200, result.text
            return result.json()
        assert (await approve(version))["reason"] == "version_unavailable"
        act(lab, "bob")
        changes = {"kind": "metadata", "changes": {"note": "Suggested"}}
        old = (await http.post(share_url + "/requests", json=changes)).json()
        now += 90 * 86400
        assert (await http.post(share_url + "/requests", json=changes)).json()["id"] == old["id"]
        act(lab, "root", "admin")
        assert (await approve(old))["status"] == "approved"
        act(lab, "bob")
        removed = (await http.post(share_url + "/requests", json=changes)).json()
        act(lab, "root", "admin")
        assert (await http.delete(share_url)).status_code == 200
        assert (await approve(removed))["reason"] == "share_removed"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["bib", "guide", "translation"])
async def test_version_approval_rejects_changed_publication_content(lab, changed):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        newer = await upload(http, content=b"%PDF-1.4\n% candidate\n%%EOF\n", filename="candidate.pdf")
        with lab.db() as db:
            source = db.get(models.LibraryPaper, newer["id"])
            doc = db.get(models.LibraryDocument, source.document_id)
            doc.parse_version = "v1"
            source.metadata_json = {"bib": {"summary": "Original summary"}, "guide": {"sections": [{"content": "Original guide"}]},
                                    "private_note": "Private candidate note"}
            db.add(models.LibraryBlock(id="b0", user_id="bob", document_id=doc.id, parse_version="v1",
                page_index=0, block_index=0, kind="paragraph", text="Original source passage"))
            db.add(models.LibraryArtifact(id="candidate-translation", user_id="bob", paper_id=source.id,
                document_id=doc.id, kind="translation", cache_key="candidate", source_version=f"{doc.sha256}:v1",
                created_at=1, data={"block_id": "b0", "source": "Original source passage", "target_language": "en",
                                    "translation": "Original translation", "manually_edited": True}))
            db.commit()
        request_path = f"/library/groups/shares/{share['id']}/requests"
        request = (await http.post(request_path, json={"kind": "version", "paper_id": newer["id"]})).json()
        assert request["status"] == "pending"
        assert not {"paper_id", "document_id", "sha256", "content_signature"}.intersection(request)
        with lab.db() as db:
            source = db.get(models.LibraryPaper, newer["id"])
            if changed == "translation":
                artifact = db.get(models.LibraryArtifact, "candidate-translation")
                artifact.data = {**artifact.data, "translation": "Changed translation"}
            else:
                value = {"summary": "Changed summary"} if changed == "bib" else {"sections": [{"content": "Changed guide"}]}
                source.metadata_json = {**source.metadata_json, changed: value}
            db.commit()
        act(lab, "root", "admin")
        results_url = "/library/groups/lab/share-requests"
        [listed] = (await http.get(results_url)).json()["items"]
        assert listed == request and "Private candidate note" not in str(listed)
        decision = (await http.post(f"{results_url}/{request['id']}", json={"approve": True})).json()
        assert (decision["status"], decision["reason"]) == ("stale", "version_content_changed")
        [published] = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert published["title"] == share["title"] and published["version"] == 1


@pytest.mark.asyncio
async def test_terms_are_scoped_without_arbitrary_multi_group_conflicts(lab):
    with lab.db() as db:
        now = int(time.time())
        db.add(Group(id="lab2", user_id="root", name="Second lab", data={"library": {"enabled": True}}, permissions={}, created_at=now, updated_at=now))
        for user_id in ("alice", "bob", "root"):
            db.add(GroupMember(id=f"second-{user_id}", group_id="lab2", user_id=user_id, created_at=now, updated_at=now))
        db.add(models.LibraryGroupMember(id="second-manager", group_id="lab2", user_id="root", role="manager", profile={}, created_at=now, updated_at=now))
        groups.save_group_settings(db, "lab", "root", {"glossary": {"workload": "工作负荷", "attention": "注意"}})
        groups.save_group_settings(db, "lab2", "root", {"glossary": {"workload": "工作量", "attention": "注意", "graph": "图谱"}})
        db.commit()
        result = groups.effective_translation(db, "bob")
        assert result["glossary"] == {"attention": "注意", "graph": "图谱"}
        assert result["conflicts"] == ["workload"]
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        with lab.db() as db:
            effective = groups.effective_translation(db, "bob", entry["id"])
            assert effective["glossary"] == {"workload": "工作负荷", "attention": "注意"}
            assert [row["group_id"] for row in effective["groups"]] == ["lab"]
        await http.put("/library/settings", json={"glossary": {"workload": "负荷"}})
        with lab.db() as db:
            assert groups.effective_translation(db, "bob", entry["id"])["glossary"]["workload"] == "负荷"


@pytest.mark.asyncio
async def test_personal_terms_survive_a_full_group_glossary(lab):
    with lab.db() as db:
        groups.save_group_settings(db, "lab", "root", {"glossaries": [
            {"name": f"Table {table}", "instructions": "", "terms": {f"group {table}-{index}": "组" for index in range(300)}}
            for table in range(2)]})
        db.commit()
    personal = {"workload": "负荷", **{f"personal {index}": "个人" for index in range(299)}}
    async with client(lab) as http:
        act(lab, "bob")
        assert (await http.put("/library/settings", json={"glossary": personal})).status_code == 200
    with lab.db() as db:
        glossary = groups.effective_translation(db, "bob")["glossary"]
    assert len(glossary) == 600
    assert {term: glossary[term] for term in personal} == personal


@pytest.mark.asyncio
async def test_term_review_rejects_duplicate_and_stale_proposals(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        await http.put("/library/groups/lab/settings", json={"glossary": {"graph": "图"}})
        act(lab, "alice")
        proposed = await http.post("/library/groups/lab/proposals", json={"term": "graph", "translation": "图谱"})
        assert proposed.status_code == 200
        assert (await http.post("/library/groups/lab/proposals", json={"term": "graph", "translation": "图谱"})).status_code == 409
        act(lab, "root", "admin")
        await http.put("/library/groups/lab/settings", json={"glossary": {"graph": "关系图"}})
        decision = await http.post(f"/library/groups/lab/proposals/{proposed.json()['id']}", json={"approve": True})
        assert decision.status_code == 409
        assert (await http.get("/library/groups/lab/settings")).json()["glossary"]["graph"] == "关系图"


@pytest.mark.asyncio
async def test_term_tables_keep_their_own_requirements_and_suggestions(lab):
    with lab.db() as db:
        # A group saved before tables shows its glossary as the first table.
        db.add(models.LibraryGroupSetting(group_id="lab", data={"glossary": {"graph": "图谱"}, "translation_instructions": "Formal"},
                                          updated_at=int(time.time()), updated_by="root"))
        db.commit()
    async with client(lab) as http:
        act(lab, "root", "admin")
        legacy = (await http.get("/library/groups/lab/settings")).json()
        assert legacy["glossaries"] == [{"id": "default", "name": "", "instructions": "Formal", "terms": {"graph": "图谱"}}]
        saved = (await http.put("/library/groups/lab/settings", json={"glossaries": [
            {"id": "default", "name": "Methods", "instructions": "Keep abbreviations.", "terms": {"graph": "图谱"}},
            {"name": "Devices", "instructions": "Use model numbers as written.", "terms": {"graph": "图", "eye tracker": "眼动仪"}},
        ]})).json()
        devices = saved["glossaries"][1]
        assert devices["id"] and devices["id"] != "default"
        # Every table applies; the earlier table wins a shared term.
        assert saved["glossary"] == {"graph": "图谱", "eye tracker": "眼动仪"}
        assert saved["translation_instructions"] == "Methods: Keep abbreviations.\n\nDevices: Use model numbers as written."
        assert (await http.put("/library/groups/lab/settings", json={"glossaries": [{"name": "x"}] * 21})).status_code == 422

        act(lab, "bob")
        proposal = (await http.post("/library/groups/lab/proposals", json={
            "table_id": devices["id"], "term": "eye tracker", "translation": "眼动追踪仪"})).json()
        assert proposal["previous"] == "眼动仪" and proposal["table_name"] == "Devices"
        assert (await http.post("/library/groups/lab/proposals", json={"table_id": "gone", "term": "x", "translation": "y"})).status_code == 409
        act(lab, "root", "admin")
        decided = (await http.post(f"/library/groups/lab/proposals/{proposal['id']}", json={"approve": True})).json()
        assert decided["settings"]["glossaries"][1]["terms"]["eye tracker"] == "眼动追踪仪"
        assert decided["settings"]["glossaries"][0]["terms"] == {"graph": "图谱"}

        # A member leaves a table out of their translations; its terms and requirements drop out.
        act(lab, "bob")
        await http.put("/library/settings", json={"glossary_tables_off": [f"lab:{devices['id']}"]})
        with lab.db() as db:
            used = groups.effective_translation(db, "bob")
            assert used["glossary"] == {"graph": "图谱"} and "model numbers" not in used["instructions"]
            assert [table["enabled"] for table in used["groups"][0]["tables"]] == [True, False]
        await http.put("/library/settings", json={"glossary_tables_off": [], "glossary": {"eye tracker": "眼动设备"}})
        # One AI guide run chooses its own tables and may leave out the personal glossary.
        with lab.db() as db:
            assert groups.effective_translation(db, "bob")["glossary"]["eye tracker"] == "眼动设备"
            run = groups.effective_translation(db, "bob", tables_off=[f"lab:{devices['id']}"], personal_glossary=False)
            assert run["glossary"] == {"graph": "图谱"} and "model numbers" not in run["instructions"]
            assert groups.effective_translation(db, "bob", tables_off=[])["glossary"]["graph"] == "图谱"
        await http.put("/library/settings", json={"glossary": {}})

        orphan = (await http.post("/library/groups/lab/proposals", json={
            "table_id": devices["id"], "term": "graph", "translation": "关系图"})).json()
        act(lab, "root", "admin")
        await http.put("/library/groups/lab/settings", json={"glossaries": [saved["glossaries"][0]]})
        assert (await http.post(f"/library/groups/lab/proposals/{orphan['id']}", json={"approve": True})).status_code == 409


@pytest.mark.asyncio
async def test_library_admin_keeps_last_manager_and_group_section(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        assert (await http.put("/library/admin/groups/lab/managers/root", json={"manager": False})).status_code == 409
        with lab.db() as db:
            group = db.get(Group, "lab")
            group.data = {**group.data, "library": {"enabled": True, "section": "Engineering"}}
            db.commit()
        act(lab, "alice")
        result = (await http.get("/library/groups")).json()
        assert result["items"][0]["section"] == "Engineering"
        assert (await http.put("/library/groups/lab/members/bob/role", json={"role": "manager"})).status_code == 403


@pytest.mark.asyncio
async def test_shared_overview_snapshot_keeps_later_personal_edits_and_usage_private(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            source = db.get(models.LibraryPaper, paper["id"])
            source.metadata_json = {**(source.metadata_json or {}),
                "bib": {"title": "Shared title", "summary": "First summary"},
                "guide": {"sections": [{"title": "Overview", "content": "First guide"}],
                          "cost": 8, "tokens": 4000, "job_id": "owner-job", "embedding_job_id": "owner-embedding"}}
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        copy = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        with lab.db() as db:
            entry = db.get(models.LibraryPaper, copy["id"])
            assert entry.metadata_json["bib"]["summary"] == "First summary"
            assert set(entry.metadata_json["guide"]) == {"sections"}
            source = db.get(models.LibraryPaper, paper["id"])
            source.metadata_json = {**source.metadata_json, "bib": {"title": "Shared title", "summary": "Updated summary"}}
            entry.metadata_json = {**entry.metadata_json, "reading": {"page": 2}}
            db.commit()
        await http.post(f"/library/groups/shares/{share['id']}/library")
        with lab.db() as db:
            entry = db.get(models.LibraryPaper, copy["id"])
            assert entry.metadata_json["bib"]["summary"] == "First summary"
            assert entry.metadata_json["reading"] == {"page": 2}


@pytest.mark.asyncio
async def test_group_papers_are_a_separate_collection_on_the_shared_timeline(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {"bib": {"year": 2025, "month": 3, "day": 19, "authors": [
                {"name": "Ann", "affiliation": ["MIT"]}, {"name": "Wang", "affiliation": ["Wang Lab, Tsinghua University"]},
                {"name": "Li", "affiliation": ["Wang Lab"], "corresponding": True}]}}
            seed_published_guide(row, db.get(models.LibraryDocument, paper["document_id"]))
            db.commit()
        suggestion = f"/library/groups/lab/outputs/suggestion?paper_id={paper['id']}"
        result = (await http.get(suggestion)).json()
        assert (result["published"], result["configured"], result["role"]) == ("2025-03", False, None)
        assert result["publication_date"] == "2025-03-19"
        assert [(item["name"], item["first"], item["corresponding"], item["suggested"]) for item in result["authors"]] == [
            ("Ann", True, False, False), ("Wang", False, False, False), ("Li", False, True, False)]
        assert (await http.put("/library/groups/lab/settings", json={"affiliation_keywords": ["Wang Lab"]})).status_code == 403
        act(lab, "root", "admin")
        keywords = ["Wang  Lab", "wang lab", *(f"K{index}" for index in range(8))]
        saved = (await http.put("/library/groups/lab/settings", json={"affiliation_keywords": keywords})).json()
        assert saved["affiliation_keywords"][:2] == ["Wang Lab", "wang lab"] and len(saved["affiliation_keywords"]) == 10
        assert (await http.put("/library/groups/lab/settings", json={"affiliation_keywords": ["x"] * 11})).status_code == 422
        act(lab, "alice")
        result = (await http.get(suggestion)).json()
        assert result["role"] == "led" and [item["suggested"] for item in result["authors"]] == [False, True, True]

        outputs = "/library/groups/lab/outputs"
        base = {"paper_id": paper["id"], "published": "2025-03"}
        assert (await http.post(outputs, json={**base, "published": "2025-13", "member_authors": [1]})).status_code == 422
        assert (await http.post(outputs, json={**base, "member_authors": []})).status_code == 422
        assert (await http.post(outputs, json={**base, "member_authors": [7]})).status_code == 422
        # Without a 主导/参与 choice the role follows the member authors' positions; a choice stands.
        bib = {"authors": [{"name": "Ann"}, {"name": "Wang"}]}
        assert groups.output_fields(bib, member_authors=[1], role="led")["role"] == "led"
        output = (await http.post(outputs, json={**base, "member_authors": [1]})).json()
        assert (output["collection"], output["role"], output["published"]) == ("output", "participated", "2025-03")
        assert [item["name"] for item in output["member_authors"]] == ["Wang"]
        assert output["publication_date"] == output["shared_day"] == "2025-03-19"
        assert (await http.post(outputs, json={**base, "member_authors": [1]})).status_code == 409
        # The same paper may also be shared; group papers are never counted as shares.
        shared = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        assert shared["collection"] == "shared" and shared["role"] is None and shared["publication_date"] is None
        listed = lambda collection: http.get("/library/groups/lab/shares", params={"collection": collection})  # noqa: E731
        assert [item["id"] for item in (await listed("shared")).json()["items"]] == [shared["id"]]
        assert [item["id"] for item in (await listed("output")).json()["items"]] == [output["id"]]
        timeline = (await listed("all")).json()
        assert [item["id"] for item in timeline["items"]] == [shared["id"], output["id"]]
        assert timeline["day_counts"]["2025-03-19"] == 1 and timeline["total"] == 2
        graph = (await http.post("/library/graph", json={"group_id": "lab", "collection": "output"})).json()
        assert [(item["id"], item["role"]) for item in graph["papers"]] == [(output["id"], "participated")]
        assert (await http.post("/library/graph", json={"group_id": "lab", "collection": "all", "role": "led"})).json()["papers"] == []
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares", params={
            "collection": "all", "role": "participated"})).json()["items"]] == [output["id"]]
        assert len((await http.post("/library/graph", json={"group_id": "lab", "collection": "all"})).json()["papers"]) == 2
        summary = (await http.get("/library/groups/lab")).json()
        assert (summary["share_count"], summary["output_count"]) == (1, 1)
        assert (await http.get("/library/groups/lab/stats")).json()["shares"] == 1

        act(lab, "bob")
        kinds = {item["kind"] for item in (await http.get("/library/notifications")).json()["items"]}
        assert kinds == {"share", "output"}
        output_url = f"/library/groups/shares/{output['id']}"
        # Only managers edit directly; every member, the one who added it included, asks for changes.
        assert (await http.patch(output_url, json={"published": "2024"})).status_code == 403
        assert (await http.post(output_url + "/requests", json={"kind": "metadata", "changes": {"member_authors": [9]}})).status_code == 422
        request = (await http.post(output_url + "/requests", json={"kind": "metadata", "changes": {"member_authors": [0, 1]}})).json()
        assert (request["status"], request["changes"], request["before"]) == ("pending", {"member_authors": ["Ann", "Wang"]},
                                                                             {"member_authors": ["Wang"]})
        assert (await http.post(f"/library/groups/shares/{shared['id']}/requests",
                                json={"kind": "metadata", "changes": {"published": "2024"}})).status_code == 422
        act(lab, "alice")
        assert (await http.patch(output_url, json={"published": "2024"})).status_code == 403
        assert (await http.delete(output_url)).status_code == 403
        act(lab, "root", "admin")
        edited = (await http.patch(output_url, json={"member_authors": [1, 2], "published": "2024-12"})).json()
        assert (edited["role"], edited["published"], edited["shared_day"]) == ("led", "2024-12", "2024-12-01")
        log = (await http.get("/library/groups/lab/log", params={"share_id": output["id"]})).json()["items"]
        assert [(item["action"], item.get("collection")) for item in log] == [("edited", "output"), ("requested", None), ("shared", "output")]
        assert log[0]["changes"] == {"role": ["participated", "led"], "published": ["2025-03", "2024-12"],
                                     "member_authors": [["Wang"], ["Wang", "Li"]]}
        assert (await http.patch(output_url, json={"published": "2024-11-31"})).status_code == 422
        precise = (await http.patch(output_url, json={"published": "2024-12-17"})).json()
        assert (precise["published"], precise["shared_day"]) == ("2024-12-17", "2024-12-17")
        assert precise["member_authors"] == edited["member_authors"] and precise["role"] == edited["role"]
        retained = (await http.patch(output_url, json={"note": "Audited"})).json()
        assert retained["published"] == "2024-12-17"
        cleared = (await http.patch(output_url, json={"published": None})).json()
        assert cleared["published"] is None
        assert cleared["publication_date"] == cleared["shared_day"] == "2025-03-19"
        latest = (await http.get("/library/groups/lab/outputs/stats")).json()["latest"]
        assert latest[0]["published"] == cleared["publication_date"]
        assert (await http.delete(output_url)).status_code == 200
        assert (await listed("output")).json()["items"] == []


@pytest.mark.asyncio
async def test_group_output_author_positions_use_the_full_published_byline(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "bib": {"authors": [
                {"name": "Outside first", "co_first": True},
                {"name": "Member co-first", "co_first": True},
                {"name": "Outside corresponding", "corresponding": True},
                {"name": "Member corresponding", "corresponding": True},
            ]}}
            db.commit()
        output = (await http.post("/library/groups/lab/outputs", json={
            "paper_id": paper["id"], "member_authors": [1, 3],
        })).json()
        second = {"index": 1, "name": "Member co-first", "first": False, "co_first": True,
                  "corresponding": False, "co_first_rank": 2, "corresponding_count": 2}
        fourth = {"index": 3, "name": "Member corresponding", "first": False, "co_first": False,
                  "corresponding": True, "corresponding_count": 2}
        assert output["member_authors"] == [second, fourth]
        with lab.db() as db:
            share = db.get(models.LibraryGroupShare, output["id"])
            legacy = [{key: value for key, value in member.items() if key not in ("co_first_rank", "corresponding_count")}
                      for member in share.data["member_authors"]]
            share.data = {**share.data, "member_authors": legacy}
            db.commit()
        timeline = (await http.get("/library/groups/lab/shares", params={"collection": "all"})).json()
        assert timeline["items"][0]["member_authors"] == [second, fourth]
        stats = (await http.get("/library/groups/lab/outputs/stats")).json()
        assert stats["latest"][0]["member_authors"] == [second, fourth]
        with lab.db() as db:
            assert db.get(models.LibraryGroupShare, output["id"]).data["member_authors"] == legacy

        act(lab, "root", "admin")
        url = f"/library/groups/shares/{output['id']}"
        authors = (await http.get(url)).json()["bib"]["authors"]
        authors[2]["corresponding"] = False
        edited = await http.patch(url, json={"bib": {"authors": authors}})
        assert edited.status_code == 200, edited.text
        assert edited.json()["member_authors"] == [
            {**second, "corresponding_count": 1}, {**fourth, "corresponding_count": 1},
        ]


@pytest.mark.asyncio
async def test_group_paper_without_authors_takes_a_chosen_role(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        outputs = "/library/groups/lab/outputs"
        assert (await http.post(outputs, json={"paper_id": paper["id"], "published": "2023"})).status_code == 422
        output = (await http.post(outputs, json={"paper_id": paper["id"], "published": "2023", "role": "led"})).json()
        assert (output["role"], output["member_authors"], output["shared_day"]) == ("led", [], "2023-01-01")


@pytest.mark.asyncio
async def test_member_shares_on_behalf_of_another_member(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False, guided=True)
        shares = "/library/groups/lab/shares"
        assert (await http.post(shares, json={"paper_id": paper["id"], "sharer_id": "carol"})).status_code == 422
        share = (await http.post(shares, json={"paper_id": paper["id"], "sharer_id": "bob", "note": "For Bob"})).json()
        assert (share["user_id"], share["sharer_name"]) == ("bob", "Bob")
        with lab.db() as db:
            row = db.get(models.LibraryGroupShare, share["id"])
            assert (row.data["submitted_by"], row.data["published_by"], row.paper_id) == ("alice", "alice", paper["id"])
        # The submitter's library shows the paper as shared; attribution goes to Bob everywhere else.
        assert (await http.get("/library/papers")).json()["items"][0]["shared_group_ids"] == ["lab"]
        log = (await http.get("/library/groups/lab/log", params={"share_id": share["id"]})).json()["items"]
        assert [(item["user_name"], item["on_behalf_of_name"]) for item in log] == [("Alice", "Bob")]
        assert (await http.get("/library/groups/lab/log", params={"member": "bob"})).json()["total"] == 1
        assert (await http.get("/library/notifications")).json()["items"] == []
        # After submission neither the submitter nor the sharer has special rights.
        assert (await http.get(f"/library/groups/shares/{share['id']}/supplements")).json() == {
            "items": [], "can_edit": True, "can_remove": False}
        assert (await http.patch(f"/library/groups/shares/{share['id']}", json={"note": "x"})).status_code == 403

        act(lab, "bob")
        [notice] = (await http.get("/library/notifications")).json()["items"]
        assert (notice["kind"], notice["actor_name"], notice["read"]) == ("share", "Bob", False)
        # The paper also lands in Bob's own bookshelf, dated at the share time.
        [synced] = (await http.get("/library/papers")).json()["items"]
        assert synced["id"] != paper["id"] and synced["created_at"] == share["created_at"]
        assert not (synced.get("metadata") or {}).get("group_share_id")
        roster = {item["user_id"]: item for item in (await http.get("/library/groups/lab/members", params={"days": 7})).json()["items"]}
        assert roster["bob"]["contributions"]["shares"] == 1

        act(lab, "root", "admin")
        [notice] = (await http.get("/library/notifications")).json()["items"]
        assert (notice["kind"], notice["actor_name"]) == ("share", "Bob")
        assert (await http.get(f"/library/groups/shares/{share['id']}/supplements")).json()["can_remove"]
        opened = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert opened["id"] != paper["id"]
        listed = (await http.get(shares, params={"sharer": "bob"})).json()
        assert [item["id"] for item in listed["items"]] == [share["id"]] and listed["sharers"][0]["name"] == "Bob"


@pytest.mark.asyncio
async def test_members_tab_counts_shares_and_themes_by_period(lab, monkeypatch):
    now = int(time.time())
    with lab.db() as db:
        db.add(models.LibraryGroupMember(id="r-alice", group_id="lab", user_id="alice", role="member",
                                         profile={"identity": "phd"}, created_at=now, updated_at=now))
        for identity, at, data, published in (
            ("old", now - 400 * 86400, {"bib": {"keywords_en": ["Workload"], "keywords_zh": ["认知负荷"]}}, None),
            ("new", now - 86400, {"bib": {"categories": ["人机协作", "认知负荷"], "keywords_en": ["workload", "Trust"]}}, {"published_artifacts": [
                {"kind": "graph", "data": {"entities": [{"name": "Eye  tracking"}, {"name": "Trust"}]}}]}),
            ("ours", now - 86400, {"collection": "output", "bib": {"keywords_en": ["Hidden"]}}, None),
        ):
            db.add(models.LibraryGroupShare(id=identity, group_id="lab", user_id="alice", paper_id=identity, document_id=identity,
                sha256=identity, title=identity, note="", data=data, published=published, created_at=at, updated_at=at))
        db.commit()
    async with client(lab) as http:
        act(lab, "bob")
        recent = (await http.get("/library/groups/lab/members", params={"days": 7})).json()["items"]
        overall = {item["user_id"]: item for item in (await http.get("/library/groups/lab/members")).json()["items"]}
    alice = next(item for item in recent if item["user_id"] == "alice")
    assert (alice["profile"]["identity"], alice["role"], alice["contributions"]["shares"]) == ("PhD", "member", 1)
    assert overall["alice"]["contributions"]["shares"] == 2
    # Only the papers shared in the period count toward its themes; group papers never do.
    assert [topic["name"] for topic in alice["contributions"]["topics"]] == ["人机协作", "认知负荷"]
    assert overall["alice"]["contributions"]["topics"] == [{"name": "认知负荷", "count": 2}, {"name": "人机协作", "count": 1}]
    assert "Hidden" not in str(overall)


def test_member_themes_reuse_group_labels_and_skip_untranslated_topics():
    vocabulary = {"磁驱动", "自主导航"}
    aliases = {"magnetic actuation": {"磁驱动"}, "navigation": vocabulary}
    assert groups._share_themes({"keywords_en": ["Magnetic actuation", "navigation", "Unknown"]},
                                ["磁驱动"], vocabulary, aliases) == {"磁驱动"}
    assert groups._share_themes({"keywords_en": ["Unknown"]}, [], set(), {}) == set()


@pytest.mark.asyncio
async def test_member_translation_corrections_apply_to_the_group(lab):
    def translation_of(user_id):
        with lab.db() as db:
            return db.query(models.LibraryArtifact).filter_by(user_id=user_id, kind="translation").one()

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "root", "admin")
        await http.post(f"/library/groups/shares/{share['id']}/library")
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        mine = translation_of("bob")
        corrected = await http.patch(f"/library/papers/{entry['id']}/artifacts/{mine.id}",
                                     json={"translation": "注意力与工作负荷", "revision": 1})
        assert corrected.status_code == 200
        [event] = (await http.get("/library/groups/lab/log", params={"action": "translation_edited"})).json()["items"]
        assert (event["user_name"], event["page"], event["share_title"]) == ("Bob", 1, share["title"])
        # The sharer's private paper is untouched; members who read it again get the correction.
        assert translation_of("alice").data["translation"] == "注意与负荷"
        act(lab, "root", "admin")
        assert translation_of("root").data["translation"] == "注意与负荷"
        await http.post(f"/library/groups/shares/{share['id']}/library")
        assert translation_of("root").data["translation"] == "注意力与工作负荷"
        act(lab, "carol")
        assert (await http.post(f"/library/groups/shares/{share['id']}/library")).status_code == 404

        # A former member's later correction stays private.
        act(lab, "root", "admin")
        assert (await http.delete("/library/groups/lab/members/bob")).status_code == 200
        act(lab, "bob")
        assert (await http.patch(f"/library/papers/{entry['id']}/artifacts/{mine.id}",
                                 json={"translation": "Private wording", "revision": 2})).status_code == 200
        act(lab, "root", "admin")
        await http.post(f"/library/groups/shares/{share['id']}/library")
        assert translation_of("root").data["translation"] == "注意力与工作负荷"
        assert (await http.get("/library/groups/lab/log", params={"action": "translation_edited"})).json()["total"] == 1


def test_identities_map_legacy_values():
    assert groups.IDENTITIES == ("PI", "Faculty", "Postdoc", "PhD", "Master", "Undergrad", "RA", "Visiting", "Unassigned")
    assert groups.clean_profile({"identity": "Prof"}) == {"identity": "PI"}
    assert groups.clean_profile({"identity": "Alumni"}) == {"identity": "Unassigned"}
    with pytest.raises(HTTPException):
        groups.clean_profile({"identity": "Prof."})


def tag(lab, user_id, value):
    with lab.db() as db:
        db.get(User, user_id).user_tags = value
        db.commit()


def user_tags(lab, user_id):
    with lab.db() as db:
        return db.get(User, user_id).user_tags


@pytest.mark.asyncio
async def test_join_request_stays_invisible_until_a_manager_approves(lab, monkeypatch):
    invalidations = []
    monkeypatch.setattr(library_groups, "_membership_changed", lambda: invalidations.append(True))
    with lab.db() as db:
        db.add(models.LibraryGroupMember(id="r-alice", group_id="lab", user_id="alice", role="manager",
                                         profile={"identity": "Alumni"}, created_at=1, updated_at=1))
        db.commit()
    tag(lab, "carol", "Human Factors Lab")
    join_url = "/library/admin/users/carol/research-groups/lab/join-request"
    async with client(lab) as http:
        act(lab, "alice")
        assert (await http.post(join_url)).status_code == 403
        act(lab, "root", "admin")
        assert (await http.post(join_url)).json() == {"group_id": "lab", "status": "pending"}
        assert (await http.post(join_url)).status_code == 200
        assert (await http.post(join_url.replace("carol", "bob"))).status_code == 409
        assert (await http.get("/library/admin/users/carol/research-groups")).json()["joins"] == {"lab": "pending"}

        act(lab, "carol")
        assert (await http.get("/library/groups")).json()["items"] == []
        assert (await http.get("/library/groups/lab")).status_code == 404
        assert (await http.get("/library/notifications")).json()["items"] == []

        act(lab, "bob")
        assert (await http.get("/library/groups/lab/join-requests")).status_code == 403
        act(lab, "alice")
        [notice] = (await http.get("/library/notifications")).json()["items"]
        # Presented as Carol's own application, never as the administrator's.
        assert (notice["kind"], notice["actor_name"], notice["available"]) == ("join_request", "Carol", True)
        [pending] = (await http.get("/library/groups/lab/join-requests")).json()["items"]
        assert (pending["user_id"], pending["name"]) == ("carol", "Carol")
        members = {item["user_id"]: item for item in (await http.get("/library/groups/lab/members")).json()["items"]}
        assert "carol" not in members and members["alice"]["profile"]["identity"] == "Unassigned"
        approved = await http.post(f"/library/groups/lab/join-requests/{pending['id']}", json={"approve": True, "reply": "x"})
        assert approved.json()["status"] == "approved" and invalidations == [True]
        # The first manager's decision stands; a later one sees it.
        act(lab, "root")
        later = (await http.post(f"/library/groups/lab/join-requests/{pending['id']}", json={"approve": False})).json()
        assert (later["status"], later["decided_by_name"]) == ("approved", "Alice")
        [recent] = (await http.get("/library/groups/lab/join-requests")).json()["items"]
        assert (recent["status"], recent["decided_by_name"], recent["name"]) == ("approved", "Alice", "Carol")
        act(lab, "alice")
        [notice] = (await http.get("/library/notifications")).json()["items"]
        assert notice["read"] and not notice["available"]
        members = {item["user_id"]: item for item in (await http.get("/library/groups/lab/members")).json()["items"]}
        assert members["carol"]["profile"] == {"identity": "Unassigned"} and members["carol"]["role"] == "member"
        log = (await http.get("/library/groups/lab/log?member=carol")).json()["items"]
        assert [(item["action"], item["user_name"], item.get("by_admin_name")) for item in log] == [
            ("join_approved", "Alice", None), ("join_requested", "Carol", "Root")]

        act(lab, "carol")
        assert [item["id"] for item in (await http.get("/library/groups")).json()["items"]] == ["lab"]
        assert (await http.get("/library/notifications")).json()["items"] == []
        assert all(item["share_id"] for item in (await http.get("/library/groups/lab/log")).json()["items"])
        act(lab, "root", "admin")
        assert (await http.get("/library/admin/users/carol/research-groups")).json()["joins"] == {}


@pytest.mark.asyncio
async def test_declined_join_marks_the_user_overview_group_and_a_new_request_is_reviewed_again(lab, monkeypatch):
    monkeypatch.setattr(library_groups, "_membership_changed", lambda: None)
    tag(lab, "carol", "Sensors, Human Factors Lab")
    join_url = "/library/admin/users/carol/research-groups/lab/join-request"
    async with client(lab) as http:
        act(lab, "root", "admin")
        await http.post(join_url)
        [first] = (await http.get("/library/groups/lab/join-requests")).json()["items"]
        assert (await http.post(f"/library/groups/lab/join-requests/{first['id']}", json={"approve": False})).json()["status"] == "rejected"
        assert user_tags(lab, "carol") == "Sensors, Human Factors Lab - 未接收"
        assert (await http.get("/library/admin/users/carol/research-groups")).json() | {} == {
            **(await http.get("/library/admin/users/carol/research-groups")).json(), "joins": {"lab": "rejected"}}
        with lab.db() as db:
            assert db.query(GroupMember).filter_by(group_id="lab", user_id="carol").count() == 0
            assert db.query(models.LibraryGroupNotification).filter_by(user_id="carol").count() == 0

        # The administrator restores the 分组 and applies again: a fresh review.
        tag(lab, "carol", "Sensors, Human Factors Lab")
        await http.post(join_url)
        listed = (await http.get("/library/groups/lab/join-requests")).json()["items"]
        assert [(item["status"], item["decided_by_name"]) for item in listed] == [("pending", ""), ("rejected", "Root")]
        assert listed[0]["id"] != first["id"]
        assert [item["kind"] for item in (await http.get("/library/notifications")).json()["items"]] == ["join_request"] * 2

        # A direct assignment is active at once and settles the pending request.
        tag(lab, "carol", "Human Factors Lab - 未接收")
        saved = await http.post("/library/admin/users/carol/research-groups", json={"group_id": "lab", "role": "member"})
        assert saved.json()["membership"] == {"group_id": "lab", "role": "member", "identity": "Unassigned"}
        assert {item["status"] for item in (await http.get("/library/groups/lab/join-requests")).json()["items"]} == {
            "joined", "rejected"}
        assert user_tags(lab, "carol") == "Human Factors Lab"
        assert not any(item["available"] for item in (await http.get("/library/notifications")).json()["items"])
        log = (await http.get("/library/groups/lab/log?member=carol")).json()["items"]
        assert [(item["action"], item["user_name"]) for item in log][:1] == [("joined", "Carol")]
        assert log[0]["by_admin_name"] == "Root"
        assert "join_rejected" in {item["action"] for item in log}


@pytest.mark.asyncio
async def test_main_manager_is_changed_only_by_the_site_administrator(lab):
    async with client(lab) as http:
        act(lab, "root", "admin")
        state = (await http.put("/library/admin/groups/lab/main-manager/alice")).json()
        assert state["main_manager_id"] == "alice" and set(state["manager_ids"]) == {"alice", "root"}
        assert (await http.put("/library/admin/groups/lab/main-manager/carol")).status_code == 404
        assert (await http.get("/library/admin/groups/lab/managers")).json()["main_manager_id"] == "alice"

        act(lab, "alice")
        assert (await http.put("/library/groups/lab/members/bob/role", json={"role": "manager"})).status_code == 200
        act(lab, "bob")
        assert (await http.put("/library/groups/lab/members/alice/role", json={"role": "member"})).status_code == 403
        assert (await http.delete("/library/groups/lab/members/alice")).status_code == 403
        act(lab, "alice")
        members = (await http.get("/library/groups/lab/members")).json()["items"]
        assert [(item["user_id"], item["main"]) for item in members][:1] == [("alice", True)]
        # Other managers can step back freely, even leaving only the main manager.
        assert (await http.put("/library/groups/lab/members/root/role", json={"role": "member"})).status_code == 200
        assert (await http.put("/library/groups/lab/members/bob/role", json={"role": "member"})).status_code == 200

        act(lab, "root", "admin")
        assert (await http.put("/library/admin/groups/lab/managers/alice", json={"manager": False})).status_code == 409
        assert (await http.get("/library/admin/groups/lab/managers")).json()["main_manager_id"] == "alice"
        # Appointing a manager replaces the main manager; the previous one stays a co-manager.
        state = (await http.put("/library/admin/groups/lab/managers/bob", json={"manager": True})).json()
        assert (set(state["manager_ids"]), state["main_manager_id"]) == ({"alice", "bob"}, "bob")
        act(lab, "bob")
        assert (await http.put("/library/groups/lab/members/alice/role", json={"role": "member"})).status_code == 200
        # Without a main manager (older groups) the group keeps its last manager.
        with lab.db() as db:
            group = db.get(Group, "lab")
            group.data = {"library": {"enabled": True}}
            db.commit()
        assert (await http.put("/library/groups/lab/members/bob/role", json={"role": "member"})).status_code == 409


@pytest.mark.asyncio
async def test_requests_are_approved_rejected_or_answered_and_the_requester_hears_back(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "note": "Original"})).json()
        act(lab, "bob")
        request = (await http.post(f"/library/groups/shares/{share['id']}/requests",
                                   json={"kind": "metadata", "changes": {"note": "Better"}})).json()
        url = f"/library/groups/lab/share-requests/{request['id']}"
        act(lab, "root", "admin")
        assert (await http.post(url, json={"decision": "other"})).status_code == 422
        assert (await http.post(url, json={"decision": "other", "reply": "x" * 1001})).status_code == 422
        answered = (await http.post(url, json={"decision": "other", "reply": "Which journal version?"})).json()
        assert answered["status"] == "pending"
        assert [(item["outcome"], item["text"], item["by_name"]) for item in answered["replies"]] == [
            ("other", "Which journal version?", "Root")]

        act(lab, "bob")
        notices = (await http.get("/library/notifications")).json()["items"]
        assert [(item["kind"], item["outcome"], item["excerpt"], item["title"]) for item in notices
                if item["kind"].startswith("request")] == [("request_replied", "other", "Which journal version?", share["title"])]
        [mine] = (await http.get("/library/groups/lab/share-requests")).json()["items"]
        assert mine["status"] == "pending" and mine["replies"][0]["text"] == "Which journal version?"

        act(lab, "root", "admin")
        rejected = (await http.post(url, json={"decision": "reject", "reply": "Keep the original"})).json()
        assert rejected["status"] == "rejected" and rejected["replies"][-1]["outcome"] == "rejected"
        act(lab, "bob")
        decided = next(item for item in (await http.get("/library/notifications")).json()["items"] if item["kind"] == "request_decided")
        assert (decided["outcome"], decided["excerpt"], decided["actor_name"]) == ("rejected", "Keep the original", "Root")

        proposal = (await http.post("/library/groups/lab/proposals", json={"term": "workload", "translation": "工作负荷"})).json()
        act(lab, "root", "admin")
        decided = (await http.post(f"/library/groups/lab/proposals/{proposal['id']}", json={"decision": "approve"})).json()
        assert decided["status"] == "approved" and decided["replies"] == []
        act(lab, "bob")
        [notice] = [item for item in (await http.get("/library/notifications")).json()["items"] if item["title"] == "workload"]
        assert (notice["kind"], notice["outcome"], notice["excerpt"], notice["share_id"]) == ("request_decided", "approved", "", None)
        [mine] = (await http.get("/library/groups/lab/proposals")).json()["items"]
        assert (mine["status"], mine["decided_by_name"]) == ("approved", "Root")


def second_group(lab):
    """Optics Lab overlaps Human Factors Lab: Alice and Bob belong to both; Bob is its main manager."""
    now = int(time.time())
    with lab.db() as db:
        db.add(Group(id="optics", user_id="root", name="Optics Lab", description="",
                     data={"library": {"enabled": True, "main_manager_id": "bob"}}, permissions={}, created_at=now, updated_at=now))
        for user_id in ("alice", "bob", "carol"):
            db.add(GroupMember(id=f"o-{user_id}", group_id="optics", user_id=user_id, created_at=now, updated_at=now))
        db.add(models.LibraryGroupMember(id="o-r-bob", group_id="optics", user_id="bob", role="manager",
                                         profile={}, created_at=now, updated_at=now))
        db.commit()


@pytest.mark.asyncio
async def test_research_groups_are_isolated_from_each_other(lab, monkeypatch):
    monkeypatch.setattr(library_groups, "_membership_changed", lambda: None)
    second_group(lab)
    async with client(lab) as http:
        act(lab, "alice")
        lab_share = (await http.post("/library/groups/lab/shares", json={"paper_id": (await upload(http))["id"]})).json()
        act(lab, "bob")
        optics_paper = await parsed_paper(lab, http, translated=False, guided=True,
                                         content=b"%PDF-1.4\n% optics\n%%EOF\n", filename="optics.pdf")
        optics_share = (await http.post("/library/groups/optics/shares", json={"paper_id": optics_paper["id"]})).json()
        await http.put("/library/groups/optics/members/carol/role", json={"role": "manager"})
        act(lab, "root", "admin")
        await http.post("/library/admin/users/carol/research-groups/lab/join-request")

        # Carol belongs to Optics only, and her pending request to Human Factors gives her nothing there.
        act(lab, "carol")
        assert [item["id"] for item in (await http.get("/library/groups")).json()["items"]] == ["optics"]
        for path in ("", "/members", "/shares", "/log", "/stats", "/outputs/stats", "/analyses", "/share-requests",
                     "/proposals", "/settings", "/tags", "/join-requests"):
            assert (await http.get(f"/library/groups/lab{path}")).status_code == 404, path
        for path in ("comments", "supplements"):
            assert (await http.get(f"/library/groups/shares/{lab_share['id']}/{path}")).status_code == 404
        assert (await http.post(f"/library/groups/shares/{lab_share['id']}/library")).status_code == 404
        assert (await http.post("/library/graph", json={"group_id": "lab"})).status_code == 404
        assert {item["group_id"] for item in (await http.get("/library/notifications")).json()["items"]} == {"optics"}

        # Bob runs Optics but is an ordinary member of Human Factors.
        act(lab, "bob")
        assert (await http.put("/library/groups/lab/members/alice/role", json={"role": "manager"})).status_code == 403
        assert (await http.delete("/library/groups/lab/members/alice")).status_code == 403
        assert (await http.get("/library/groups/lab/join-requests")).status_code == 403
        assert (await http.put("/library/groups/lab/settings", json={"categories": ["x"]})).status_code == 403
        assert (await http.delete(f"/library/groups/shares/{lab_share['id']}")).status_code == 403
        assert (await http.get("/library/groups/optics/join-requests")).json()["items"] == []
        assert [item["id"] for item in (await http.get("/library/groups/optics/shares")).json()["items"]] == [optics_share["id"]]
        assert [item["user_id"] for item in (await http.get("/library/groups/optics/shares")).json()["sharers"]] == ["bob"]
        assert all(item["share_id"] in ("", optics_share["id"]) for item in (await http.get("/library/groups/optics/log")).json()["items"])
        optics_log = (await http.get("/library/groups/optics/log")).json()["items"]
        assert not any(item["action"].startswith("join") for item in optics_log)
        summaries = {item["id"]: item for item in (await http.get("/library/groups")).json()["items"]}
        assert (summaries["lab"]["role"], summaries["optics"]["role"]) == ("member", "manager")
        assert (summaries["lab"]["share_count"], summaries["optics"]["share_count"]) == (1, 1)
        assert summaries["lab"]["pending_joins"] == summaries["optics"]["pending_joins"] == 0

        act(lab, "root", "admin")
        summaries = {item["id"]: item for item in (await http.get("/library/groups")).json()["items"]}
        assert list(summaries) == ["lab"] and summaries["lab"]["pending_joins"] == 1


@pytest.mark.asyncio
async def test_admin_overview_lists_research_groups_with_their_state(lab):
    second_group(lab)
    async with client(lab) as http:
        act(lab, "alice")
        assert (await http.get("/library/admin/research-groups")).status_code == 403
        act(lab, "root", "admin")
        overview = (await http.get("/library/admin/research-groups")).json()
        assert overview["total"] == 2
        assert [(item["name"], item["member_count"], item["main_manager_name"], item["active"]) for item in overview["items"]] == [
            ("Human Factors Lab", 3, "", True), ("Optics Lab", 3, "Bob", True)]
        assert (await http.get("/library/admin/research-groups", params={"query": "opt"})).json()["total"] == 1
        page = (await http.get("/library/admin/research-groups", params={"offset": 1, "limit": 1})).json()
        assert page["total"] == 2 and [item["id"] for item in page["items"]] == ["optics"]
        await http.post("/library/admin/users/carol/research-groups/lab/join-request")
        assert (await http.get("/library/admin/groups/lab/managers")).json()["joins"] == {"carol": "pending"}
        assert (await http.get("/library/admin/research-groups")).json()["items"][0]["pending_joins"] == 1


def test_group_list_queries_do_not_grow_with_the_number_of_groups(lab):
    from sqlalchemy import event

    def seed_groups(count, offset):
        now = int(time.time())
        with lab.db() as db:
            for index in range(offset, offset + count):
                group_id = f"bulk-{index}"
                db.add(Group(id=group_id, user_id="root", name=f"Group {index:03d}", description="",
                             data={"library": {"enabled": True, "section": f"S{index % 5}"}}, permissions={},
                             created_at=now, updated_at=now))
                for member in range(30):
                    user_id = "alice" if member == 0 else f"u{member}"
                    db.add(GroupMember(id=f"{group_id}-{member}", group_id=group_id, user_id=user_id, created_at=now, updated_at=now))
                db.add(models.LibraryGroupMember(id=f"{group_id}-r", group_id=group_id, user_id="u1", role="manager",
                                                 profile={}, created_at=now, updated_at=now))
            db.commit()

    def measure():
        with lab.db() as db:
            statements = []
            engine = db.get_bind()
            listener = lambda *args: statements.append(args[2])  # noqa: E731
            event.listen(engine, "before_cursor_execute", listener)
            try:
                started = time.perf_counter()
                items = groups.group_summaries(db, groups.research_groups(db, "alice"), "alice")
                elapsed = time.perf_counter() - started
            finally:
                event.remove(engine, "before_cursor_execute", listener)
            return len(items), len(statements), elapsed

    seed_groups(1, 0)
    _, few, _ = measure()
    seed_groups(199, 1)
    count, many, _ = measure()
    elapsed = min(measure()[2] for _ in range(3))
    assert count == 201 and many == few
    assert elapsed < 0.1, elapsed
