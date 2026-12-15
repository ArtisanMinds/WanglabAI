"""Normal application calls against isolated, synthetic research-group publications."""

from contextlib import contextmanager
import time

import pymupdf
import pytest

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import upload
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper, setup  # noqa: F401
from open_webui.utils.library import parse, semantic, service


@pytest.fixture(autouse=True)
def isolate_metadata_db(lab, monkeypatch):
    from open_webui.routers import library_metadata

    monkeypatch.setattr(library_metadata, "get_db", lab.db)


VISION_VERSION = "vision-8e6b85aaef9300374a4da65a"
PUBLISHED_BODY = ("Attention and workload", "Situation awareness")
PUBLISHED_TRANSLATIONS = ("注意与负荷", "态势感知")
NATIVE_BODY = ("Attention and work load", "Situation awareness")


@pytest.fixture
def reader_pdf():
    with pymupdf.open() as pdf:
        for paragraph in PUBLISHED_BODY:
            pdf.new_page().insert_text((50, 150), paragraph)
        return pdf.tobytes()


def seed_reader_parse(db, paper_id, version, body, *, translations=()):
    paper = db.get(models.LibraryPaper, paper_id)
    document = db.get(models.LibraryDocument, paper.document_id)
    extraction = "vision" if version.startswith("vision-") else "text_layer"
    document.status, document.parse_version, document.page_count = "ready", version, len(body)
    document.meta = {"pages": [{"page_index": i, "extraction": extraction} for i in range(len(body))]}
    source_version = f"{document.sha256}:{version}"
    now = int(time.time())
    for page_index, paragraph in enumerate(body):
        block_id = parse.block_id(document.id, page_index, 0, version)
        db.add(models.LibraryBlock(id=block_id, document_id=document.id, user_id=paper.user_id,
            page_index=page_index, block_index=0, text=paragraph, kind="paragraph", bbox=[.08, .16, .65, .20],
            meta={"extraction": extraction}, parse_version=version))
        if page_index < len(translations):
            db.add(models.LibraryArtifact(id=f"{paper.id}:{page_index}", paper_id=paper.id, document_id=document.id,
                user_id=paper.user_id, kind="translation", cache_key=f"saved:{page_index}", model_id="vision-model",
                source_version=source_version, created_at=now, data={"block_id": block_id, "page_index": page_index,
                    "source": paragraph, "target_language": "zh-CN", "translation": translations[page_index]}))
    if translations:
        paper.metadata_json = {**paper.metadata_json, "guide": {"source_version": source_version, "status": "ready",
            "target_language": "zh-CN", "pages": list(range(len(body))),
            "sections": [{"title": "Overview", "content": "Published overview"}]}}
    db.query(models.LibraryJob).filter_by(paper_id=paper.id).delete()
    db.flush()
    return paper, document, source_version


async def publish_reader_paper(lab, http, paper_id, *, include_translations=True):
    act(lab, "alice")
    response = await http.post("/library/groups/lab/shares", json={
        "paper_id": paper_id, "include_translations": include_translations})
    assert response.status_code == 200, response.text
    return response.json()["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("first_open", ["group", "personal", "existing-group-entry"])
async def test_reader_reuses_published_vision_for_existing_native_pdf(lab, reader_pdf, first_open):
    async with client(lab) as http:
        act(lab, "alice")
        publisher = await upload(http, reader_pdf)
        linked = first_open == "existing-group-entry"
        personal = None
        if linked:
            with lab.db() as db:
                seed_reader_parse(db, publisher["id"], parse.PARSE_VERSION, NATIVE_BODY)
                db.commit()
            share_id = await publish_reader_paper(lab, http, publisher["id"])
            act(lab, "bob")
            opened = await http.post(f"/library/groups/shares/{share_id}/library")
            assert opened.status_code == 200, opened.text
            entry = opened.json()
            assert entry["parse_version"] == parse.PARSE_VERSION
            added = await http.post("/library/papers", params={"duplicate_policy": "add"},
                files={"file": ("personal.pdf", reader_pdf, "application/pdf")})
            assert added.status_code == 200, added.text
            personal = added.json()
            assert personal["id"] != entry["id"] and personal["document_id"] == entry["document_id"]
            with lab.db() as db:
                db.query(models.LibraryJob).filter_by(paper_id=entry["id"]).delete()
                db.commit()
        else:
            act(lab, "bob")
            entry = await upload(http, reader_pdf)
            with lab.db() as db:
                seed_reader_parse(db, entry["id"], parse.PARSE_VERSION, NATIVE_BODY)
                db.commit()

        path = f"/library/papers/{entry['id']}"
        params = {"kind": "translation", "reading": True}
        assert (await http.get(f"{path}/artifacts", params=params)).json()["items"] == []
        assert (await http.patch(path, json={"favorite": True, "read_progress": {"page": 2}})).status_code == 200
        note = await http.post(f"{path}/notes", json={"content": "Private reading note"})
        assert note.status_code == 200, note.text
        annotation = await http.post(f"{path}/annotations", json={
            "page_index": 0, "anchor": {"quote": PUBLISHED_BODY[0]}})
        assert annotation.status_code == 200, annotation.text
        bibliography = await http.put(f"{path}/bibliography", json={"bib": {"title": "My edited title"}})
        assert bibliography.status_code == 200, bibliography.text

        with lab.db() as db:
            paper, document, source_version = seed_reader_parse(db, publisher["id"], VISION_VERSION,
                PUBLISHED_BODY, translations=PUBLISHED_TRANSLATIONS)
            for index in range(len(PUBLISHED_BODY)):
                block = parse.block_id(document.id, index, 0, VISION_VERSION)
                db.add(models.LibraryEmbedding(id=f"published-{block}", user_id=paper.user_id, document_id=document.id,
                    block_id=block, source_version=source_version, model_id=semantic.EMBED_MODEL,
                    model_revision=semantic.EMBED_REVISION, dimension=semantic.DIMENSION,
                    vector=[1.] + [0.] * (semantic.DIMENSION - 1), created_at=1))
            if linked:
                now = int(time.time())
                db.add(models.LibraryArtifact(id="publisher-guide", paper_id=paper.id, document_id=document.id,
                    user_id="alice", kind="guide_paper", cache_key="guide", source_version=source_version,
                    data={"guide": paper.metadata_json["guide"]["sections"]}, created_at=now))
                db.add(models.LibraryJob(id="publisher-guide", paper_id=paper.id, user_id="alice", kind="guide",
                    status="running", options={"_guide_group_id": "lab", "_source_revision": document.sha256},
                    lease_token="active", lease_until=now + 300, created_at=now, updated_at=now))
            db.commit()
        if linked:
            assert service.finish_job("publisher-guide", "alice", "active", "completed",
                {"paper_key": "guide", "source_version": source_version})
        else:
            share_id = await publish_reader_paper(lab, http, publisher["id"])

        act(lab, "bob")
        shared_path = f"/library/groups/shares/{share_id}/library"
        if first_open == "personal":
            opened = await http.get(path, params={"reader": True})
        else:
            opened = await http.post(shared_path)
        assert opened.status_code == 200, opened.text
        assert opened.json()["id"] == entry["id"]
        assert opened.json()["source_version"] == source_version
        assert opened.json()["favorite"] is True
        assert opened.json()["read_progress"]["page"] == 2
        assert opened.json()["document_id"] == entry["document_id"]

        reader = (await http.get(path, params={"reader": True})).json()
        if linked:
            assert reader["metadata"]["guide"]["source_version"] == source_version
            assert reader["metadata"]["guide"]["parse_version"] == VISION_VERSION
        else:
            assert "group_share_id" not in reader["metadata"]
        blocks = (await http.get(f"{path}/blocks")).json()
        assert blocks["parse_version"] == VISION_VERSION
        assert [block["text"] for block in blocks["items"]] == list(PUBLISHED_BODY)
        saved = await http.get(f"{path}/artifacts", params=params)
        assert saved.status_code == 200, saved.text
        items = saved.json()["items"]
        assert {item["data"]["block_id"]: item["data"]["translation"] for item in items} == {
            block["id"]: PUBLISHED_TRANSLATIONS[block["page_index"]] for block in blocks["items"]}
        assert {item["source_version"] for item in items} == {source_version}
        with lab.db() as db:
            indexed = db.query(models.LibraryEmbedding.block_id).filter_by(user_id="bob",
                document_id=entry["document_id"], source_version=source_version)
            assert {row.block_id for row in indexed} == {block["id"] for block in blocks["items"]}

        if not linked:
            selected = items[0]
            edit = await http.patch(f"{path}/artifacts/{selected['id']}", json={
                "revision": selected["data"]["revision"], "translation": "My private translation"})
            assert edit.status_code == 200, edit.text
            items[0] = edit.json()

        for _ in range(2):
            reopened = await http.post(shared_path, params={"identity_only": True})
            assert reopened.status_code == 200, reopened.text
            assert reopened.json() == {"id": entry["id"]}
            reading = (await http.get(f"{path}/artifacts", params=params)).json()
            assert reading["total"] == 2
            assert {item["id"]: item["data"] for item in reading["items"]} == {item["id"]: item["data"] for item in items}

        assert (await http.get(path)).json()["metadata"]["bib"]["title"] == "My edited title"
        assert (await http.get(f"{path}/notes")).json()["items"] == [note.json()]
        assert (await http.get(f"{path}/annotations")).json()["items"] == [annotation.json()]
        pdf = await http.get(f"{path}/content")
        assert pdf.status_code == 200 and pdf.content == reader_pdf
        if personal is not None:
            personal_path = f"/library/papers/{personal['id']}"
            personal_reader = await http.get(personal_path, params={"reader": True})
            assert personal_reader.status_code == 200, personal_reader.text
            assert personal_reader.json()["source_version"] == source_version
            personal_artefacts = await http.get(f"{personal_path}/artifacts", params=params)
            assert personal_artefacts.status_code == 200, personal_artefacts.text
            assert {item["data"]["translation"] for item in personal_artefacts.json()["items"]} == set(PUBLISHED_TRANSLATIONS)
        with lab.db() as db:
            assert db.query(models.LibraryPaper).filter_by(user_id="bob").count() == (2 if linked else 1)
            assert db.query(models.LibraryJob).filter_by(user_id="bob").count() == 0
            share = db.get(models.LibraryGroupShare, share_id)
            assert "My edited title" not in str(share.data)
            assert {item["data"]["translation"] for item in share.published["published_artifacts"]
                    if item["kind"] == "translation"} == set(PUBLISHED_TRANSLATIONS)


@pytest.mark.asyncio
async def test_reopening_upgraded_group_reader_keeps_historical_evidence(lab, reader_pdf, monkeypatch):
    from open_webui.routers import library_groups
    from open_webui.utils.library.model_gateway import cache_key

    @contextmanager
    def group_db():
        with lab.db() as db, db.no_autoflush:
            yield db

    kinds = ("materials", "references", "graph")
    async with client(lab) as http:
        act(lab, "alice")
        publisher = await upload(http, reader_pdf)
        with lab.db() as db:
            _, source, current_version = seed_reader_parse(db, publisher["id"], VISION_VERSION,
                PUBLISHED_BODY, translations=PUBLISHED_TRANSLATIONS)
            source_block = parse.block_id(source.id, 0, 0, VISION_VERSION)
            evidence = {
                "materials": {"items": [{"label": "Figure 1", "page_index": 0}]},
                "references": {"items": [{"number": 1, "title": "Workload and attention"}]},
                "graph": {"user_id": "alice", "document_id": source.id, "parse_version": VISION_VERSION,
                          "entities": [{"id": "attention", "label": "Attention", "type": "concept",
                                        "block_ids": [source_block]}]},
            }
            for kind, data in evidence.items():
                db.add(models.LibraryArtifact(id=f"published-{kind}", user_id="alice", paper_id=publisher["id"],
                    document_id=source.id, kind=kind, cache_key=kind, source_version=current_version, data=data,
                    created_at=2))
            db.commit()
        share_id = await publish_reader_paper(lab, http, publisher["id"])

        act(lab, "bob")
        entry = await upload(http, reader_pdf)
        with lab.db() as db:
            paper, target, old_version = seed_reader_parse(db, entry["id"], parse.PARSE_VERSION, NATIVE_BODY)
            paper.metadata_json = {**paper.metadata_json, "group_share_id": share_id}
            for kind in kinds:
                db.add(models.LibraryArtifact(id=f"historical-{kind}", user_id="bob", paper_id=paper.id,
                    document_id=target.id, kind=kind, cache_key=cache_key("group-evidence", share_id, f"published-{kind}"),
                    source_version=old_version, data={"parse_version": target.parse_version}, created_at=1))
            db.commit()

        monkeypatch.setattr(library_groups, "get_db", group_db)
        shared_path = f"/library/groups/shares/{share_id}/library"
        opened = await http.post(shared_path)
        assert opened.status_code == 200, opened.text
        assert opened.json()["id"] == entry["id"]
        assert opened.json()["source_version"] == current_version

        reopened = await http.post(shared_path, params={"identity_only": True})
        assert reopened.status_code == 200, reopened.text
        assert reopened.json() == {"id": entry["id"]}

        with lab.db() as db:
            rows = db.query(models.LibraryArtifact).filter_by(user_id="bob", paper_id=entry["id"]).filter(
                models.LibraryArtifact.kind.in_(kinds)).all()
            assert len(rows) == 2 * len(kinds)
            by_version = {(row.kind, row.source_version): row for row in rows}
            for kind in kinds:
                historical = by_version[kind, old_version]
                assert historical.id == f"historical-{kind}"
                assert historical.data == {"parse_version": parse.PARSE_VERSION}
            for kind in ("materials", "references"):
                assert by_version[kind, current_version].data == evidence[kind]
            graph = by_version["graph", current_version].data
            assert graph["user_id"] == "bob" and graph["document_id"] == entry["document_id"]
            assert graph["entities"][0]["block_ids"] == [parse.block_id(entry["document_id"], 0, 0, VISION_VERSION)]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["non-member", "opt-out", "private-vision", "edited-native"])
async def test_reader_respects_publication_scope_and_preserves_private_processing(lab, reader_pdf, scope):
    async with client(lab) as http:
        act(lab, "alice")
        publisher = await upload(http, reader_pdf)
        member = "carol" if scope == "non-member" else "bob"
        act(lab, member)
        entry = await upload(http, reader_pdf)
        own_version = "vision-6d31af92e83550151776e930" if scope == "private-vision" else parse.PARSE_VERSION
        own_body = PUBLISHED_BODY if scope == "private-vision" else NATIVE_BODY
        own_translations = ("My private translation",) if scope == "edited-native" else ()
        with lab.db() as db:
            seed_reader_parse(db, publisher["id"], VISION_VERSION, PUBLISHED_BODY, translations=PUBLISHED_TRANSLATIONS)
            _, _, source_version = seed_reader_parse(db, entry["id"], own_version, own_body, translations=own_translations)
            if own_translations:
                edited = db.get(models.LibraryArtifact, f"{entry['id']}:0")
                edited.data = {**edited.data, "manually_edited": True, "revision": 2}
            db.commit()
        share_id = await publish_reader_paper(lab, http, publisher["id"], include_translations=scope != "opt-out")

        act(lab, member)
        path = f"/library/papers/{entry['id']}"
        reader = await http.get(path, params={"reader": True})
        assert reader.status_code == 200, reader.text
        assert reader.json()["source_version"] == source_version
        opened = await http.post(f"/library/groups/shares/{share_id}/library")
        if scope == "non-member":
            assert opened.status_code == 404
        else:
            assert opened.status_code == 200, opened.text
            assert opened.json()["source_version"] == source_version
        translations = await http.get(f"{path}/artifacts", params={"kind": "translation", "reading": True})
        assert translations.status_code == 200, translations.text
        assert [item["data"]["translation"] for item in translations.json()["items"]] == list(own_translations)
        with lab.db() as db:
            assert db.query(models.LibraryJob).filter_by(user_id=member).count() == 0


@pytest.mark.asyncio
async def test_reader_fills_missing_same_version_translation_without_replacing_private_edit(lab, reader_pdf):
    async with client(lab) as http:
        act(lab, "alice")
        publisher = await upload(http, reader_pdf)
        act(lab, "bob")
        entry = await upload(http, reader_pdf)
        with lab.db() as db:
            seed_reader_parse(db, publisher["id"], VISION_VERSION, PUBLISHED_BODY, translations=PUBLISHED_TRANSLATIONS)
            seed_reader_parse(db, entry["id"], VISION_VERSION, PUBLISHED_BODY, translations=("Previous private draft",))
            db.commit()
        path = f"/library/papers/{entry['id']}"
        edited = await http.patch(f"{path}/artifacts/{entry['id']}:0", json={
            "revision": 1, "translation": "My private translation"})
        assert edited.status_code == 200, edited.text
        share_id = await publish_reader_paper(lab, http, publisher["id"])

        act(lab, "bob")
        for _ in range(2):
            opened = await http.post(f"/library/groups/shares/{share_id}/library")
            assert opened.status_code == 200, opened.text
            assert opened.json()["id"] == entry["id"]
            saved = await http.get(f"{path}/artifacts", params={"kind": "translation", "reading": True})
            assert saved.status_code == 200, saved.text
            assert saved.json()["total"] == 2
            own, published = sorted(saved.json()["items"], key=lambda item: item["data"]["page_index"])
            assert own == edited.json()
            assert published["data"]["translation"] == PUBLISHED_TRANSLATIONS[1]
        with lab.db() as db:
            assert db.query(models.LibraryJob).filter_by(user_id="bob").count() == 0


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
async def test_shared_reader_jobs_and_guide_quote_use_pi_and_saved_copy_uses_reader(lab, reader_pdf, monkeypatch):
    from open_webui.internal import db as internal_db
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis, groups, jobs, model_gateway
    from open_webui.utils.library.funding import GROUP_PAYER_UNAVAILABLE
    from open_webui.utils.local_agent_dispatch import _local_request

    monkeypatch.setattr(internal_db, "get_db", lab.db)
    monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_: {"reading-model": {}})
    monkeypatch.setattr(library_metadata, "_estimate", lambda *_args, **_kwargs: {"available": True, "high": 1.5})
    accounts = []
    model_payers = []

    def complete(_request, payer, **_):
        model_payers.append(payer.id)

        async def translate(*_args):
            return {"text": '{"translation":"注意与负荷"}', "usage": {}}

        return translate

    def balance(user_id):
        accounts.append(user_id)
        return {"root": 0.5, "bob": 100.0}[user_id]

    monkeypatch.setattr(group_analysis, "balance", balance)
    monkeypatch.setattr(jobs, "openwebui_complete", complete)
    quote_form = {"model_id": "reading-model", "target_language": "zh-CN"}
    task_form = {"model_id": "reading-model", "options": {"_payer_id": "alice"}}
    async with client(lab) as http:
        paper = await parsed_paper(lab, http, translated=False)
        share_id = await publish_reader_paper(lab, http, paper["id"], include_translations=False)
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share_id}/library")).json()
        path = f"/library/papers/{entry['id']}"
        for route, form in (("/guide/estimate", quote_form), ("/jobs", {**task_form, "kind": "guide"})):
            missing = await http.post(path + route, json=form)
            assert missing.status_code == 409 and missing.json()["detail"] == GROUP_PAYER_UNAVAILABLE
        assert not accounts
        with lab.db() as db:
            groups.set_main_manager(db, "lab", "root", "root")
            db.commit()
        quote = await http.post(path + "/guide/estimate", json=quote_form)
        assert quote.status_code == 200, quote.text
        assert quote.json()["paid_by_name"] == "Root" and quote.json()["balance"] is None
        assert quote.json()["over_budget"] and accounts == ["root"]
        for kind in ("guide", "translate", "recognize"):
            response = await http.post(path + "/jobs", json={**task_form, "kind": kind})
            assert response.status_code == 200, response.text
            job = response.json()
            assert job["user_id"] == "bob" and job["options"]["_payer_id"] == "root"
            assert job["options"]["_guide_group_id"] == "lab"
            # A queued reading task written before the change acquires the same payer at execution.
            legacy = {**job, "options": {key: value for key, value in job["options"].items()
                                         if key not in ("_payer_id", "_guide_group_id")}}
            jobs._source(legacy)
            assert legacy["options"]["_payer_id"] == "root"
            if kind == "translate":
                with lab.db() as db:
                    db.get(models.LibraryJob, job["id"]).options = {
                        key: value for key, value in job["options"].items() if key not in ("_payer_id", "_guide_group_id")
                    }
                    db.commit()
                await jobs.run_job(_local_request(lab.app, "shared-reader"), lab.user, job["id"])
                with lab.db() as db:
                    translated = db.get(models.LibraryJob, job["id"])
                    assert translated.status == "completed", translated.error
                assert model_payers == ["root"]
        with lab.db() as db:
            db.query(models.LibraryJob).filter_by(user_id="bob").update({"status": "completed"})
            db.commit()
        saved = await http.post(f"/library/groups/shares/{share_id}/save", json={})
        assert saved.status_code == 200, saved.text
        personal = f"/library/papers/{saved.json()['id']}"
        quote = (await http.post(personal + "/guide/estimate", json=quote_form)).json()
        assert quote["balance"] == 100.0 and "paid_by_name" not in quote and accounts == ["root", "bob"]
        for kind in ("guide", "translate", "recognize"):
            response = await http.post(personal + "/jobs", json={**task_form, "kind": kind})
            assert response.status_code == 200, response.text
            assert "_payer_id" not in response.json()["options"]
            if kind == "translate":
                await jobs.run_job(_local_request(lab.app, "personal-reader"), lab.user, response.json()["id"])
                assert model_payers == ["root", "bob"]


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
            source.meta = {**source.meta, "title": "IEEE ROBIO 2017 Conference Paper"}
            owner = db.get(models.LibraryPaper, paper["id"])
            owner.title = source.meta["title"]
            owner.metadata_json = {**owner.metadata_json, "bib": {"title": owner.title}}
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
                source_version=f"{source.sha256}:v1", data={"bib": {"summary": "Generated source summary",
                    "title": "The printed headline"},
                    "guide": [{"title": "Overview", "content": "Generated source guide"}]}, created_at=1))
            db.commit()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert entry["status"] == "ready"
        assert entry["metadata"]["bib"]["summary"] == "Generated source summary"
        assert entry["metadata"]["guide"]["sections"][0]["content"] == "Generated source guide"
        with lab.db() as db:
            published = db.get(models.LibraryGroupShare, share["id"])
            assert published.data["published_complete"] is True
            assert published.title == published.data["bib"]["title"] == "The printed headline"
            assert db.query(models.LibraryJob).filter(models.LibraryJob.user_id == "bob",
                models.LibraryJob.kind.in_(("guide", "translate", "recognize"))).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("edited", [True, False])
async def test_existing_guide_publishes_author_roles_with_explicit_output_selection(lab, edited):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        authors = [{"name": "Other Author"}, {"name": "Alex Rivera"}]
        evidence = {"page_index": 0, "region_id": "author-note",
                    "text": "Corresponding author: Alex Rivera", "role": "corresponding"}
        enriched = {**authors[1], "corresponding": True, "evidence": [evidence]}
        with lab.db() as db:
            owner = db.get(models.LibraryPaper, paper["id"])
            doc = db.get(models.LibraryDocument, owner.document_id)
            owner.metadata_json = {**owner.metadata_json, "bib": {
                "authors": authors, "edited": ["authors"] if edited else []}}
            db.add(models.LibraryArtifact(id="existing-guide", user_id="alice", paper_id=owner.id, document_id=doc.id,
                kind="guide_paper", cache_key="existing-guide", source_version=f"{doc.sha256}:{doc.parse_version}",
                data={"bib": {"authors": [authors[0], enriched]}}, created_at=int(time.time())))
            db.commit()

        response = await http.post("/library/groups/lab/outputs", json={
            "paper_id": paper["id"], "member_authors": [1], "role": "participated"})
        assert response.status_code == 200, response.text
        output = response.json()
        assert output["role"] == "participated"
        assert [(author["index"], author["name"], author["corresponding"]) for author in output["member_authors"]] == [
            (1, "Alex Rivera", not edited)]
        with lab.db() as db:
            published = db.get(models.LibraryGroupShare, output["id"]).data
            assert published["bib"]["authors"] == (authors if edited else [authors[0], enriched])


@pytest.mark.asyncio
@pytest.mark.parametrize("edited", [True, False])
async def test_finished_group_guide_publishes_a_frozen_snapshot_without_a_reader(lab, edited):
    from open_webui.models.groups import Group, GroupMember
    from open_webui.utils.library import service

    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        author = {"name": "Alex Rivera"}
        quote = {"page_index": 0, "region_id": "byline", "text": "Alex Rivera contributed equally.", "role": "co_first"}
        with lab.db() as db:
            now = int(time.time())
            db.add(Group(id="neighbor", user_id="root", name="Neighbor Lab", description="",
                         data={"library": {"enabled": True}}, permissions={}, created_at=now, updated_at=now))
            db.add(GroupMember(id="m-neighbor-alice", group_id="neighbor", user_id="alice", created_at=now, updated_at=now))
            db.add(GroupMember(id="m-neighbor-root", group_id="neighbor", user_id="root", created_at=now, updated_at=now))
            db.add(models.LibraryGroupMember(id="r-neighbor-root", group_id="neighbor", user_id="root",
                                             role="manager", profile={}, created_at=now, updated_at=now))
            owner = db.get(models.LibraryPaper, paper["id"])
            owner.metadata_json = {**(owner.metadata_json or {}), "bib": {
                "authors": [author], "edited": ["authors"] if edited else []}}
            db.commit()
        response = await http.post("/library/groups/lab/outputs", json={
            "paper_id": paper["id"], "role": "participated", "tags": ["Our tag"]})
        assert response.status_code == 200, response.text
        share = response.json()
        other = await http.post("/library/groups/neighbor/outputs", json={
            "paper_id": paper["id"], "role": "led", "member_authors": [0]})
        assert other.status_code == 200, other.text
        other_id = other.json()["id"]
        with lab.db() as db:
            publication = db.get(models.LibraryGroupShare, share["id"])
            assert publication.data["published_complete"]
            other_snapshot = dict(db.get(models.LibraryGroupShare, other_id).data)
            doc = db.get(models.LibraryDocument, publication.document_id)
            version = f"{doc.sha256}:{doc.parse_version}"
            now = int(time.time())
            db.add(models.LibraryJob(id="recovery", user_id="alice", paper_id=paper["id"], kind="guide",
                status="running", options={"_guide_group_id": "lab", "_source_revision": doc.sha256},
                lease_token="active", lease_until=now + 300, created_at=now, updated_at=now))
            for kind, data in (("guide_paper", {"bib": {"summary": "From the PDF",
                                                        "authors": [{"name": "Alex Rivera", "co_first": True, "evidence": [quote]}]},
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
            assert published["role"] == "participated" and published["member_authors"] == []
            assert db.get(models.LibraryGroupShare, other_id).data == other_snapshot
            assert published["bib"]["summary"] == "From the PDF"
            assert published["bib"]["authors"] == [author if edited else {**author, "co_first": True, "evidence": [quote]}]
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


@pytest.mark.parametrize("automatic", [True, False])
def test_finished_guide_fills_only_automatic_short_tags_on_the_same_frozen_publication(lab, monkeypatch, automatic):
    from open_webui.utils.library import groups

    monkeypatch.setattr(groups, "_notify_published_paper", lambda *args: None)
    with lab.db() as db:
        document = models.LibraryDocument(id="tag-doc", user_id="alice", sha256="tag-hash", storage_key="unused",
            filename="DNA.pdf", size=1, parse_version="v1", status="ready", meta={}, created_at=1)
        paper = models.LibraryPaper(id="tag-paper", user_id="alice", document_id=document.id, title="DNA polycubes",
            metadata_json={}, tags=[], created_at=1, updated_at=1)
        version = "tag-hash:v1"
        old = {"kind": "guide_paper", "source_version": version, "data": {"bib": {}, "guide": [{"title": "Result", "content": "Preserve this guide"}]}}
        snapshot = {"published_artifacts": [old, {"kind": "graph", "source_version": version, "data": {}}]}
        share = models.LibraryGroupShare(id="tag-share", group_id="lab", user_id="alice", paper_id=paper.id,
            document_id=document.id, sha256=document.sha256, title=paper.title, note="", created_at=1, updated_at=1,
            published=snapshot, data={"published_complete": True, "parse_version": "v1", "tags": [], "bib": {},
                                      **({"guide_tag_base": []} if automatic else {})})
        generated = models.LibraryArtifact(id="tag-artifact", user_id="alice", paper_id=paper.id, document_id=document.id,
            kind="guide_paper", source_version=version, cache_key="tag-result", created_at=2,
            data={"bib": {"categories": ["DNA自组装", "逆向设计"]}, "category_evidence": {
                "DNA自组装": {"text": "DNA polycubes"}, "逆向设计": {"text": "inverse design"}}})
        job = models.LibraryJob(id="tag-job", user_id="alice", paper_id=paper.id, kind="guide", status="completed",
            created_at=2, updated_at=2, options={"_source_revision": "tag-hash"}, result={"paper_key": "tag-result", "source_version": version})
        db.add_all([document, paper, share, generated, job])
        db.flush()
        groups.publish_finished_guide(db, "lab", paper, job)
        groups.publish_finished_guide(db, "lab", paper, job)
        expected = ["DNA自组装", "逆向设计"] if automatic else []
        assert groups.share_tags(share) == expected
        assert share.published["published_artifacts"][0]["data"]["guide"] == old["data"]["guide"]
        db.flush()
        filtered = groups.filter_shares(db, db.query(models.LibraryGroupShare), "lab", tags=["DNA自组装"])
        assert filtered.count() == int(automatic)


@pytest.mark.asyncio
@pytest.mark.parametrize("existing_translation", [False, True])
@pytest.mark.parametrize("publication_scope", ["owner", "archive", "historical", "unattributed-shared", "other-group-archive", "opt-out", "old-version", "other-owner"])
async def test_verified_translation_projects_only_into_its_publication(lab, publication_scope, existing_translation):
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
                                   **({"group_upload": "lab"} if publication_scope in {"archive", "historical", "unattributed-shared"} else {}),
                                   **({"group_upload": "another-lab"} if publication_scope == "other-group-archive" else {})}
            doc.meta = {**doc.meta, "pages": [{"page_index": 0}, {"page_index": 1, "guide": {
                "target_language": "zh-CN", "quality": {"citation_issues": [{"region_id": "region-b1", "status": "source_unconfirmed"}]}}}]}
            block = db.get(models.LibraryBlock, "b1")
            block.meta = {"region_id": "region-b1"}
            if existing_translation:
                db.add(models.LibraryArtifact(id="old-translation", paper_id=owner.id, document_id=doc.id,
                    user_id=owner.user_id, kind="translation", cache_key="old-translation", model_id="m",
                    source_version=version, created_at=1, data={"block_id": "b1", "page_index": 1,
                        "source": block.text, "target_language": "zh-CN", "translation": "Incorrect automatic translation"}))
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
            if publication_scope in {"historical", "other-group-archive"}:
                share.user_id = "bob"
                share.data = {**share.data, "sharer_name": "Historical sharer"}
            if publication_scope == "unattributed-shared":
                share.user_id = None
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
            if publication_scope in {"owner", "archive", "historical", "unattributed-shared"}:
                assert share.data["guide"]["status"] == "ready"
                published_id = "old-translation" if existing_translation else repaired.id
                assert [item["id"] for item in share.published["published_artifacts"]] == ["t0", published_id]
                groups.refresh_shared_guide_evidence(db, owner, doc, job, repaired)
                assert [item["id"] for item in share.published["published_artifacts"]] == ["t0", published_id]
            else:
                assert share.published == before
            db.commit()
        if publication_scope not in {"owner", "archive", "historical", "unattributed-shared"}:
            return
        act(lab, "bob")
        assert (await http.post(f"/library/groups/shares/{share_id}/library")).json()["id"] == entry_id
        with lab.db() as db:
            entry = db.get(models.LibraryPaper, entry_id)
            copied = db.query(models.LibraryArtifact).filter_by(paper_id=entry.id, kind="translation").filter(
                models.LibraryArtifact.data["native_repair"].as_boolean().is_(True)).one()
            assert copied.data["block_id"] != "b1"
            assert copied.data["source_block_text"] == "Situation awareness"
            assert copied.data["translation"] == "Awareness translation [12]"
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


@pytest.mark.asyncio
@pytest.mark.parametrize("rerecognize,task_group", [(True, "lab"), (False, "lab"), (True, "other-lab")])
async def test_group_page_correction_updates_frozen_publication_and_existing_reader(
    lab, reader_pdf, rerecognize, task_group
):
    from open_webui.utils.library import groups

    async with client(lab) as http:
        act(lab, "alice")
        uploaded = await upload(http, reader_pdf)
        with lab.db() as db:
            owner, source, old_version = seed_reader_parse(db, uploaded["id"], VISION_VERSION,
                PUBLISHED_BODY, translations=PUBLISHED_TRANSLATIONS)
            db.add(models.LibraryArtifact(id="old-published-guide", paper_id=owner.id, document_id=source.id,
                user_id=owner.user_id, kind="guide_paper", cache_key="old-published-guide",
                source_version=old_version, data={"guide": owner.metadata_json["guide"]["sections"]}, created_at=1))
            db.commit()
        share_id = await publish_reader_paper(lab, http, uploaded["id"])
        act(lab, "bob")
        response = await http.post(f"/library/groups/shares/{share_id}/library")
        assert response.status_code == 200, response.text
        entry = response.json()
        with lab.db() as db:
            share = db.get(models.LibraryGroupShare, share_id)
            share.data = {**{key: value for key, value in share.data.items() if key != "guide_tag_base"},
                          "tags": ["Selected tag"], "bib": {"title": "Edited shared title"},
                          "bib_edited": ["title"], "sharer_name": "Original sharer"}
            share.published = {**share.published, "reading_notes": [{"content": "Shared note"}],
                "published_artifacts": [{**item, "data": {**item["data"], "translation": "Shared manual correction", "corrected_at": 4}}
                    if item["kind"] == "translation" and item["data"]["page_index"] == 0 else item
                    for item in share.published["published_artifacts"]]}
            private = db.query(models.LibraryArtifact).filter_by(paper_id=entry["id"], kind="translation").filter(
                models.LibraryArtifact.data["page_index"].as_integer() == 0).one()
            private.data = {**private.data, "translation": "Reader manual correction", "manually_edited": True}
            old_share = dict(share.data)
            old_frozen = dict(share.published)
            owner = db.get(models.LibraryPaper, uploaded["id"])
            source = db.get(models.LibraryDocument, owner.document_id)
            new_parse = "vision-corrected-page"
            new_version = f"{source.sha256}:{new_parse}"
            new_body = (PUBLISHED_BODY[0], "Corrected situation awareness")
            source.parse_version = new_parse
            state = {"job_id": "corrected-guide", "source_version": new_version, "target_language": "zh-CN",
                     "status": "ready", "sections": [{"title": "Overview", "content": "Corrected overview"}]}
            owner.metadata_json = {**owner.metadata_json, "guide": state}
            for i, paragraph in enumerate(new_body):
                identity = parse.block_id(source.id, i, 0, new_parse)
                db.add(models.LibraryBlock(id=identity, document_id=source.id, user_id=owner.user_id,
                    page_index=i, block_index=0, text=paragraph, kind="paragraph", bbox=[.08,.16,.65,.20],
                    meta={}, parse_version=new_parse))
                db.add(models.LibraryArtifact(id=f"corrected-translation-{i}", paper_id=owner.id,
                    document_id=source.id, user_id=owner.user_id, kind="translation", cache_key=f"corrected-translation-{i}",
                    model_id="vision-model", source_version=new_version, created_at=5,
                    data={"block_id": identity, "page_index": i, "source": paragraph,
                          "target_language": "zh-CN", "translation": f"Corrected translation {i}"}))
            db.add(models.LibraryArtifact(id="corrected-guide", paper_id=owner.id, document_id=source.id,
                user_id=owner.user_id, kind="guide_paper", cache_key="corrected-guide", source_version=new_version,
                created_at=5, data={"guide": state["sections"]}))
            job = models.LibraryJob(id="corrected-guide", user_id=owner.user_id, paper_id=owner.id,
                kind="guide", status="completed", created_at=5, updated_at=5,
                options={"_source_revision": source.sha256, "_guide_group_id": task_group,
                         "rerecognize_source": rerecognize, "page_indices": [1]},
                result={"source_version": new_version, "paper_key": "corrected-guide"})
            db.add(job)
            db.flush()
            groups.publish_finished_guide(db, "lab", owner, job)
            groups.publish_finished_guide(db, "lab", owner, job)
            corrected = rerecognize and task_group == "lab"
            assert share.data["parse_version"] == (new_parse if corrected else VISION_VERSION)
            for key in ("tags", "bib", "bib_edited", "sharer_name"):
                assert share.data[key] == old_share[key]
            assert share.published["reading_notes"] == old_frozen["reading_notes"]
            if not corrected:
                assert share.published == old_frozen
                return
            translations = [item for item in share.published["published_artifacts"] if item["kind"] == "translation"]
            assert {item["source_version"] for item in translations} == {new_version}
            assert {item["data"]["translation"] for item in translations} == {"Shared manual correction", "Corrected translation 1"}
            db.commit()
        for _ in range(2):
            response = await http.post(f"/library/groups/shares/{share_id}/library")
            assert response.status_code == 200, response.text
            assert response.json()["id"] == entry["id"]
            assert response.json()["source_version"] == new_version
        with lab.db() as db:
            reader = db.get(models.LibraryPaper, entry["id"])
            document = service.require_document(db, reader)
            assert document.parse_version == new_parse
            translations = db.query(models.LibraryArtifact).filter_by(paper_id=reader.id, kind="translation",
                source_version=new_version).all()
            assert {row.data["translation"] for row in translations} == {"Reader manual correction", "Corrected translation 1"}
            assert reader.metadata_json["guide"]["source_version"] == new_version
