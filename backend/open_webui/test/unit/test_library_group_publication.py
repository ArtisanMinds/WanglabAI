"""Normal application calls against isolated, synthetic research-group publications."""

import time

import pytest

from open_webui.models import library as models
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper, setup  # noqa: F401


@pytest.fixture(autouse=True)
def isolate_metadata_db(lab, monkeypatch):
    from open_webui.routers import library_metadata

    monkeypatch.setattr(library_metadata, "get_db", lab.db)


@pytest.mark.asyncio
async def test_old_partition_is_resolved_in_library_and_group_views(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        path = f"/library/papers/{paper['id']}"
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "bib": {"venue": "IEEE Robotics and Automation Letters",
                                 "metrics": {"cas_quartile": "1区", "year": 2026}}}
            db.commit()
        personal = (await http.get(path)).json()["metadata"]["bib"]["metrics"]
        assert (personal["jcr_quartile"], personal["year"]) == ("Q2", 2026)
        assert (personal["cas_quartile"], personal["cas_year"]) == ("2区", 2025)
        listed = (await http.get("/library/papers")).json()["items"][0]
        assert listed["metadata"]["bib"]["metrics"] == personal
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        shared = (await http.get("/library/groups/lab/shares")).json()["items"][0]
        assert shared["bib"]["metrics"] == personal
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert entry["metadata"]["bib"]["metrics"] == personal


@pytest.mark.asyncio
async def test_reader_retains_revision_identity_for_owner_and_legacy_share(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        path = f"/library/papers/{paper['id']}"
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            doc = db.get(models.LibraryDocument, row.document_id)
            source = f"{doc.sha256}:{doc.parse_version}"
            doc.meta = {**(doc.meta or {}), "complete": True}
            row.metadata_json = {**row.metadata_json, "guide": {
                "source_version": source, "pages": [0, 1], "sections": [{"title": "Guide", "content": "Evidence"}],
                "pipeline": {"recognition": {"source_version": source, "status": "ready", "done_pages": [0, 1]},
                             "references": {"source_version": source, "status": "partial", "missing_numbers": [7]},
                             "translations": {"source_version": source, "status": "partial", "citation_issues": 1}}}}
            db.commit()
        owner = (await http.get(path, params={"reader": True})).json()
        assert owner["metadata"]["complete"] is True
        assert owner["metadata"]["guide"]["parse_version"] == owner["parse_version"]
        assert owner["metadata"]["guide"]["pipeline"]["recognition"]["status"] == "ready"
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        reader = (await http.get(f"/library/papers/{entry['id']}", params={"reader": True})).json()
        guide = reader["metadata"]["guide"]
        assert guide["parse_version"] == reader["parse_version"] and guide["source_version"] == source
        assert guide["pipeline"]["recognition"]["status"] == "ready"
        assert guide["pipeline"]["graph"]["status"] != "ready"
        assert guide["pipeline"]["references"]["status"] == "partial"
        assert guide["pipeline"]["references"]["missing_numbers"] == [7]
        assert guide["pipeline"]["translations"]["citation_issues"] == 1
        assert guide["status"] == "partial" and not guide["complete"]
        act(lab, "alice")
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "guide": {"source_version": "older:parse", "status": "ready"}}
            db.commit()
        stale = (await http.get(path, params={"reader": True})).json()["metadata"]["guide"]
        assert "parse_version" not in stale and stale["source_version"] == "older:parse"


@pytest.mark.asyncio
async def test_personal_bibliography_edits_do_not_change_group_list_discussion_or_reader(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        saved = await http.put(f"/library/papers/{paper['id']}/bibliography", json={
            "bib": {"title": "Published title", "summary": "Published summary", "year": 2026}})
        assert saved.status_code == 200
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "guide": {
                "sections": [{"title": "Overview", "content": "Published guide", "instructions": "Private context"}],
                "paper_key": "private-cache", "instructions": "Private context", "cost": 10,
                "pipeline": {"paper": {"status": "ready", "job_id": "private-job", "tokens": 20}},
            }}
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        changed = await http.put(f"/library/papers/{paper['id']}/bibliography", json={
            "bib": {"title": "Private corrected title", "summary": "Private corrected summary", "year": 2030}})
        assert changed.status_code == 200
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "guide": {"sections": [
                {"title": "Private run", "content": "Private later guide"}]}}
            db.commit()
        for user_id in ("alice", "bob", "root"):
            act(lab, user_id)
            listed = (await http.get("/library/groups/lab/shares")).json()["items"][0]
            assert listed["bib"]["summary"] == "Published summary"
            assert listed["bib"]["year"] == 2026
            assert listed["title"] == "Published title"
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert entry["metadata"]["bib"]["summary"] == "Published summary"
        assert entry["metadata"]["guide"]["sections"] == [{"title": "Overview", "content": "Published guide"}]
        assert entry["metadata"]["guide"]["pipeline"] == {"paper": {"status": "ready"}}
        assert "private-" not in str(entry["metadata"]["guide"])
        discussion = (await http.get(f"/library/papers/{entry['id']}/discussion")).json()["items"][0]
        assert discussion["bib"]["summary"] == "Published summary"
        assert "Private corrected" not in str(discussion)


@pytest.mark.asyncio
async def test_legacy_publication_metadata_and_reader_edits_survive_opening_a_share(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        with lab.db() as db:
            snapshot = db.get(models.LibraryGroupShare, share["id"])
            snapshot.data = {**snapshot.data, "bib": {"item_type": "journal_article", "month": "September"}}
            db.commit()

        act(lab, "bob")
        listed = (await http.get("/library/groups/lab/shares")).json()["items"][0]
        assert listed["bib"] == {"item_type": "journalArticle", "month": 9}
        path = f"/library/groups/shares/{share['id']}/library"
        entry = (await http.post(path)).json()
        assert entry["metadata"]["bib"] == listed["bib"]
        saved = await http.put(f"/library/papers/{entry['id']}/bibliography", json={"bib": {"item_type": "report"}})
        assert saved.status_code == 200, saved.text
        reopened = (await http.post(path)).json()["metadata"]["bib"]
        assert reopened["item_type"] == "report" and "month" not in reopened
        assert reopened["edited"] == ["item_type", "month"]
        assert (await http.get("/library/groups/lab/shares")).json()["items"][0]["bib"] == listed["bib"]


@pytest.mark.asyncio
async def test_reference_model_checks_membership_at_call_and_uses_the_current_group_payer(lab, monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException
    from open_webui.internal import db as internal_db
    from open_webui.models.groups import Group, GroupMember
    from open_webui.routers import library_metadata
    from open_webui.utils.library import model_gateway

    member = SimpleNamespace(id="bob")
    request = SimpleNamespace()
    model_calls = []

    def gateway(request, user, **options):
        async def verify(model, system, prompt):
            model_calls.append((user.id, model, options["purpose"]))
            return {"text": '{"matches":{}}'}
        return verify

    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *args: {"text-model": {}})
    monkeypatch.setattr(model_gateway, "openwebui_complete", gateway)
    monkeypatch.setattr(internal_db, "get_db", lab.db)
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        with lab.db() as db:
            group = db.get(Group, "lab")
            group.data = {"library": {"enabled": True, "main_manager_id": "root"}}
            db.commit()
        verify = library_metadata._reference_completion(request, member, entry["id"])
        await verify("system", "prompt")
        assert model_calls == [("root", "text-model", "reference_abstract")]
        with lab.db() as db:
            db.query(GroupMember).filter_by(group_id="lab", user_id="bob").delete()
            db.commit()
        with pytest.raises(HTTPException, match="Research group not found"):
            await verify("system", "prompt")
        assert len(model_calls) == 1


@pytest.mark.asyncio
async def test_duplicate_publications_keep_separate_reading_entries_on_one_stored_document(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        await http.put(f"/library/papers/{paper['id']}/bibliography", json={"bib": {"summary": "First publication"}})
        first = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "tags": ["First"]})).json()
        await http.put(f"/library/papers/{paper['id']}/bibliography", json={"bib": {"summary": "Second publication"}})
        second = (await http.post("/library/groups/lab/shares", json={
            "paper_id": paper["id"], "tags": ["Second"], "duplicate_policy": "add"})).json()
        act(lab, "bob")
        opened = []
        for share in (first, second, first, second):
            response = await http.post(f"/library/groups/shares/{share['id']}/library")
            assert response.status_code == 200, response.text
            opened.append(response.json())
        assert opened[0]["id"] == opened[2]["id"] != opened[1]["id"] == opened[3]["id"]
        assert len({item["document_id"] for item in opened}) == 1
        assert [item["metadata"]["group_share_id"] for item in opened] == [first["id"], second["id"]] * 2
        assert [item["metadata"]["bib"]["summary"] for item in opened] == ["First publication", "Second publication"] * 2
        assert (await http.get("/library/papers")).json()["items"] == []
        listed = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert {item["library_paper_id"] for item in listed} == {opened[0]["id"], opened[1]["id"]}
        with lab.db() as db:
            assert db.query(models.LibraryDocument).filter_by(user_id="bob").count() == 1
            assert db.query(models.LibraryJob).filter(models.LibraryJob.user_id == "bob",
                models.LibraryJob.kind.in_(("guide", "translate", "recognize"))).count() == 0


@pytest.mark.asyncio
async def test_removed_members_lose_group_surfaces_and_cannot_publish_a_pending_term(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        proposal = (await http.post("/library/groups/lab/proposals", json={"term": "attention", "translation": "注意"})).json()
        act(lab, "root")
        assert (await http.delete("/library/groups/lab/members/bob")).status_code == 200
        assert (await http.post(f"/library/groups/lab/proposals/{proposal['id']}", json={"approve": True})).status_code == 409
        for user_id in ("bob", "carol"):
            act(lab, user_id)
            for path in ("/groups/lab", "/groups/lab/shares", "/groups/lab/stats", "/groups/lab/settings",
                         "/groups/lab/proposals", "/groups/lab/members", f"/groups/shares/{share['id']}/comments"):
                assert (await http.get("/library" + path)).status_code == 404
            assert (await http.post(f"/library/groups/shares/{share['id']}/library")).status_code == 404
            assert (await http.post(f"/library/groups/shares/{share['id']}/comments", json={"content": "Synthetic comment"})).status_code == 404
            assert (await http.get("/library/notifications")).json()["items"] == []
        act(lab, "bob")
        assert (await http.get(f"/library/papers/{entry['id']}")).status_code == 200
        assert (await http.get(f"/library/papers/{entry['id']}/discussion")).json()["items"] == []


@pytest.mark.asyncio
async def test_revoked_share_does_not_keep_comment_text_in_notifications(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        await http.post(f"/library/groups/shares/{share['id']}/comments", json={
            "content": "Published group discussion", "mentions": ["bob"], "page_index": 1})
        act(lab, "root")
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 200
        act(lab, "bob")
        notice = (await http.get("/library/notifications")).json()["items"][0]
        assert notice["available"] is False and notice["excerpt"] == "" and notice["page_index"] is None
        assert (await http.get(f"/library/groups/shares/{share['id']}/comments")).status_code == 404
        assert (await http.post(f"/library/groups/shares/{share['id']}/library")).status_code == 404


@pytest.mark.asyncio
async def test_pending_source_uses_completed_generated_cache_without_private_metadata_or_paid_rerun(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        with lab.db() as db:
            source = db.get(models.LibraryDocument, paper["document_id"])
            source.parse_version, source.status = None, "uploaded"
            db.commit()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        # Synthetic completion of the already authorized source pipeline.
        with lab.db() as db:
            source = db.get(models.LibraryDocument, paper["document_id"])
            source.parse_version, source.status = "v1", "ready"
            owner = db.get(models.LibraryPaper, paper["id"])
            owner.metadata_json = {**owner.metadata_json, "bib": {"summary": "Private later summary"},
                                   "guide": {"sections": [{"content": "Private later guide"}]}}
            db.add(models.LibraryArtifact(id="generated-publication", paper_id=owner.id, document_id=source.id,
                user_id="alice", kind="guide_paper", cache_key="generated", model_id="m",
                source_version=f"{source.sha256}:v1", data={"bib": {"summary": "Generated source summary"},
                    "guide": [{"title": "Overview", "content": "Generated source guide"}]}, created_at=1))
            db.commit()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert entry["status"] == "ready"
        assert entry["metadata"]["bib"]["summary"] == "Generated source summary"
        assert entry["metadata"]["guide"]["sections"][0]["content"] == "Generated source guide"
        with lab.db() as db:
            assert db.get(models.LibraryGroupShare, share["id"]).data["published_complete"] is True
            assert db.query(models.LibraryJob).filter(models.LibraryJob.user_id == "bob",
                models.LibraryJob.kind.in_(("guide", "translate", "recognize"))).count() == 0


@pytest.mark.asyncio
async def test_finished_group_guide_publishes_a_frozen_snapshot_without_a_reader(lab):
    from open_webui.utils.library import service

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "tags": ["Our tag"]})).json()
        with lab.db() as db:
            publication = db.get(models.LibraryGroupShare, share["id"])
            assert publication.data["published_complete"]
            doc = db.get(models.LibraryDocument, publication.document_id)
            version = f"{doc.sha256}:{doc.parse_version}"
            now = int(time.time())
            db.add(models.LibraryJob(id="recovery", user_id="alice", paper_id=paper["id"], kind="guide",
                status="running", options={"_guide_group_id": "lab", "_source_revision": doc.sha256},
                lease_token="active", lease_until=now + 300, created_at=now, updated_at=now))
            for kind, data in (("guide_paper", {"bib": {"summary": "From the PDF"},
                                                "guide": [{"title": "Results", "content": "Shared result"}]}),
                               ("graph", {"status": "ready", "entities": []})):
                db.add(models.LibraryArtifact(id=kind, user_id="alice", paper_id=paper["id"], document_id=doc.id,
                    kind=kind, cache_key=kind, source_version=version, data=data, created_at=now))
            db.commit()
        result = {"source_version": version, "paper_key": "guide_paper"}
        assert service.finish_job("recovery", "alice", "active", "completed", result)
        assert not service.finish_job("recovery", "alice", "active", "completed", result)
        with lab.db() as db:
            published = db.get(models.LibraryGroupShare, share["id"]).data
            assert published["published_complete"] and published["tags"] == ["Our tag"]
            assert published["bib"]["summary"] == "From the PDF"
            assert published["guide"]["sections"][0]["content"] == "Shared result"
            row = db.get(models.LibraryGroupShare, share["id"])
            assert "published_artifacts" not in published
            assert sorted(item["kind"] for item in row.published["published_artifacts"]) == ["graph", "guide_paper"]
            # An existing installation may have finished the guide before the publication hook existed.
            row.data = {**row.data, "settled_guide_job": None, "guide": {}}
            row.published = {**row.published, "published_artifacts": []}
            owner = db.get(models.LibraryPaper, paper["id"])
            owner.metadata_json = {**owner.metadata_json, "guide": {"job_id": "recovery"}}
            db.commit()
        act(lab, "bob")
        for _ in range(2):
            assert (await http.get("/library/groups/lab/shares")).status_code == 200
        with lab.db() as db:
            row = db.get(models.LibraryGroupShare, share["id"])
            assert row.data["settled_guide_job"] == "recovery"
            assert sorted(item["kind"] for item in row.published["published_artifacts"]) == ["graph", "guide_paper"]


@pytest.mark.asyncio
@pytest.mark.parametrize("publication_scope", ["owner", "archive", "opt-out", "old-version", "other-owner"])
async def test_verified_translation_projects_only_into_its_publication(lab, publication_scope):
    from open_webui.utils.library import groups, guide, service

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        with lab.db() as db:
            owner = db.get(models.LibraryPaper, paper["id"])
            doc = db.get(models.LibraryDocument, owner.document_id)
            version = f"{doc.sha256}:{doc.parse_version}"
            pipeline = {key: {"source_version": version, "status": "ready"} for key in guide.PIPELINE_STAGES}
            pipeline["translations"] = {"source_version": version, "status": "partial", "citation_issues": 1}
            state = {"job_id": "old-guide", "target_language": "zh-CN", "source_version": version,
                     "sections": [{"title": "Overview", "content": "Existing review"}], "pipeline": pipeline,
                     "status": "partial", "complete": False, "pages": [0, 1]}
            owner.metadata_json = {**owner.metadata_json, "guide": state,
                                   **({"group_upload": "lab"} if publication_scope == "archive" else {})}
            doc.meta = {**doc.meta, "pages": [{"page_index": 0}, {"page_index": 1, "guide": {
                "target_language": "zh-CN", "quality": {"citation_issues": [{"region_id": "region-b1", "status": "source_unconfirmed"}]}}}]}
            block = db.get(models.LibraryBlock, "b1")
            block.meta = {"region_id": "region-b1"}
            db.add(models.LibraryJob(id="old-guide", paper_id=owner.id, user_id=owner.user_id, kind="guide", status="completed",
                options={}, result=state, created_at=1, updated_at=1))
            db.commit()
        share_response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "include_translations": True})
        assert share_response.status_code == 200, share_response.text
        share_id = share_response.json()["id"]
        act(lab, "bob")
        entry_id = (await http.post(f"/library/groups/shares/{share_id}/library")).json()["id"]
        act(lab, "alice")
        with lab.db() as db:
            owner = db.get(models.LibraryPaper, paper["id"])
            doc = db.get(models.LibraryDocument, owner.document_id)
            share = db.get(models.LibraryGroupShare, share_id)
            if publication_scope == "archive":
                share.user_id = None
                share.data = {**share.data, "collection": "output"}
            if publication_scope == "opt-out":
                share.data = {**share.data, "include_translations": False}
            if publication_scope == "old-version":
                share.published = {**share.published, "published_parse": {**share.published["published_parse"], "parse_version": "old"}}
            if publication_scope == "other-owner":
                share.user_id = "bob"
            options = {"_source_revision": doc.sha256, "_parse_version": doc.parse_version, "_guide_group_id": "lab",
                       "target_language": "zh-CN", "rerecognize_source": True}
            job = models.LibraryJob(id="new-translate", paper_id=owner.id, user_id=owner.user_id, kind="translate",
                                    status="running", options=options, created_at=2, updated_at=2)
            repaired = models.LibraryArtifact(id="repaired-translation", paper_id=owner.id, document_id=doc.id,
                user_id=owner.user_id, kind="translation", cache_key="k1", model_id="m", source_version=version, created_at=2,
                data={"block_id": "b1", "page_index": 1, "source": "Situation awareness [12]", "source_block_text": "Situation awareness",
                      "native_repair": True, "target_language": "zh-CN", "translation": "Awareness translation [12]"})
            db.add_all([job, repaired])
            db.flush()
            before = share.published
            groups.refresh_shared_guide_evidence(db, owner, doc, job, repaired)
            assert owner.metadata_json["guide"]["status"] == "ready"
            assert db.get(models.LibraryJob, "old-guide").result["status"] == "ready"
            assert doc.meta["pages"][1]["guide"]["quality"]["citation_issues"] == []
            if publication_scope in {"owner", "archive"}:
                assert share.data["guide"]["status"] == "ready"
                assert [item["id"] for item in share.published["published_artifacts"]] == ["t0", repaired.id]
                groups.refresh_shared_guide_evidence(db, owner, doc, job, repaired)
                assert [item["id"] for item in share.published["published_artifacts"]] == ["t0", repaired.id]
            else:
                assert share.published == before
            db.commit()
        if publication_scope not in {"owner", "archive"}:
            return
        act(lab, "bob")
        assert (await http.post(f"/library/groups/shares/{share_id}/library")).json()["id"] == entry_id
        with lab.db() as db:
            entry = db.get(models.LibraryPaper, entry_id)
            copied = db.query(models.LibraryArtifact).filter_by(paper_id=entry.id, kind="translation").filter(
                models.LibraryArtifact.data["native_repair"].as_boolean().is_(True)).one()
            assert copied.data["block_id"] != "b1"
            assert copied.data["source_block_text"] == "Situation awareness"
            copied.data = {**copied.data, "translation": "My edited translation [12]", "manually_edited": True}
            db.commit()
        assert (await http.post(f"/library/groups/shares/{share_id}/library")).json()["id"] == entry_id
        with lab.db() as db:
            entry = db.get(models.LibraryPaper, entry_id)
            doc = service.require_document(db, entry)
            copied = db.query(models.LibraryArtifact).filter_by(paper_id=entry.id, kind="translation").filter(
                models.LibraryArtifact.data["native_repair"].as_boolean().is_(True)).one()
            assert copied.data["translation"] == "My edited translation [12]"
            assert doc.meta["pages"][1]["guide"]["quality"]["citation_issues"] == []


@pytest.mark.asyncio
async def test_legacy_record_never_falls_back_to_current_private_bibliography(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        with lab.db() as db:
            row = db.get(models.LibraryGroupShare, share["id"])
            row.data = {"include_translations": True, "bib": {"summary": "Existing published snapshot"}}
            row.published = None
            owner = db.get(models.LibraryPaper, paper["id"])
            owner.metadata_json = {"bib": {"summary": "Unpublished current summary"},
                                   "guide": {"sections": [{"content": "Unpublished current guide"}]}}
            translation = db.get(models.LibraryArtifact, "t0")
            translation.data = {**translation.data, "translation": "Private revision", "manually_edited": True}
            db.commit()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert entry["metadata"]["bib"]["summary"] == "Existing published snapshot"
        assert not entry["metadata"].get("guide")
        with lab.db() as db:
            assert db.query(models.LibraryArtifact).filter_by(user_id="bob", kind="translation").count() == 0


@pytest.mark.asyncio
async def test_private_source_reparse_keeps_the_published_extraction_without_new_parse_or_guide(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        with lab.db() as db:
            source = db.get(models.LibraryDocument, paper["document_id"])
            source.parse_version, source.status, source.meta = "private-next-parse", "uploaded", {"private": "new processing"}
            db.commit()
        act(lab, "bob")
        response = await http.post(f"/library/groups/shares/{share['id']}/library")
        assert response.status_code == 200, response.text
        entry = response.json()
        assert entry["status"] == "ready" and entry["parse_version"] == "v1"
        with lab.db() as db:
            assert db.get(models.LibraryDocument, entry["document_id"]).meta == {}
            assert db.query(models.LibraryBlock).filter_by(user_id="bob", parse_version="v1").count() == 2
            assert db.query(models.LibraryArtifact).filter_by(user_id="bob", kind="translation").one().data["translation"] == "注意与负荷"
            assert db.query(models.LibraryJob).filter(models.LibraryJob.user_id == "bob",
                models.LibraryJob.kind.in_(("parse", "guide", "translate", "recognize"))).count() == 0


@pytest.mark.asyncio
async def test_comment_withdrawal_and_pi_moderation_remove_quote_and_page_associations(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        comment = (await http.post(f"/library/groups/shares/{share['id']}/comments", json={
            "content": "Synthetic authored comment", "quote": "Attention and workload", "page_index": 1,
            "mentions": ["bob"]})).json()
        act(lab, "bob")
        assert (await http.delete(f"/library/groups/comments/{comment['id']}")).status_code == 403
        act(lab, "carol", "admin")
        assert (await http.delete(f"/library/groups/comments/{comment['id']}")).status_code == 404
        act(lab, "alice")
        assert (await http.delete(f"/library/groups/comments/{comment['id']}")).status_code == 200
        act(lab, "bob")
        listed = (await http.get(f"/library/groups/shares/{share['id']}/comments")).json()["items"][0]
        assert listed["deleted"] is True and listed["content"] == ""
        assert listed["anchor"] is None and listed["page_index"] is None
        notification = (await http.get("/library/notifications")).json()["items"][0]
        assert notification["excerpt"] == "" and notification["page_index"] is None
        second = (await http.post(f"/library/groups/shares/{share['id']}/comments", json={
            "content": "Synthetic member comment", "quote": "Situation awareness", "page_index": 0})).json()
        act(lab, "root")
        assert (await http.delete(f"/library/groups/comments/{second['id']}")).status_code == 200
        deleted = (await http.get(f"/library/groups/shares/{share['id']}/comments")).json()["items"]
        assert all(item["content"] == "" and item["anchor"] is None and item["page_index"] is None for item in deleted)
