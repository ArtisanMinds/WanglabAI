"""Replacing a paper's PDF with a new version keeps the paper and its personal records."""

from types import SimpleNamespace

import pytest

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import PDF
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper, setup  # noqa: F401
from open_webui.utils.library import jobs, service, storage


def version(number: int) -> bytes:
    return b"%PDF-1.7\n" + f"version {number} ".encode() * 40 + b"\n%%EOF"


async def replace(http, paper_id, content, policy=None, filename="paper-v2.pdf"):
    return await http.post(f"/library/papers/{paper_id}/replace", params={"duplicate_policy": policy} if policy else None,
                           files={"file": (filename, content, "application/pdf")})


def finish_jobs(lab):
    with lab.db() as db:
        db.query(models.LibraryJob).update({"status": "completed"})
        db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("saved_version", [
    "pymupdf-2.2-doclayout-v4",
    "pymupdf-2.2-doclayout-v4+page-vision-v1-saved+ai-guide-v8",
])
async def test_native_parser_update_keeps_saved_reader_source_and_translations(lab, saved_version):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, guided=True)
        path = f"/library/papers/{paper['id']}"
        with lab.db() as db:
            document = db.get(models.LibraryDocument, paper["document_id"])
            document.parse_version = saved_version
            source_version = f"{document.sha256}:{saved_version}"
            db.query(models.LibraryBlock).filter_by(document_id=document.id).update({"parse_version": saved_version})
            db.get(models.LibraryArtifact, "t0").source_version = source_version
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "guide": {
                **row.metadata_json["guide"], "source_version": source_version}}
            db.commit()

        opened = await http.get(path)
        assert opened.status_code == 200, opened.text
        assert opened.json()["source_version"] == source_version
        assert opened.json()["parse_version"] == saved_version
        blocks = await http.get(f"{path}/blocks")
        assert blocks.status_code == 200, blocks.text
        assert blocks.json()["parse_version"] == saved_version
        assert [item["id"] for item in blocks.json()["items"]] == ["b0", "b1"]
        translations = await http.get(f"{path}/artifacts", params={"kind": "translation", "reading": True})
        assert translations.status_code == 200, translations.text
        assert [item["data"]["translation"] for item in translations.json()["items"]] == ["注意与负荷"]
        with lab.db() as db:
            assert db.get(models.LibraryDocument, paper["document_id"]).parse_version == saved_version
            assert db.query(models.LibraryJob).filter_by(paper_id=paper["id"]).count() == 0


@pytest.mark.asyncio
async def test_replacing_the_pdf_keeps_the_paper_and_lists_the_previous_version(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        path = f"/library/papers/{paper['id']}"
        await http.patch(path, json={"tags": ["Workload"], "favorite": True})
        await http.post(f"{path}/notes", json={"content": "My reading notes"})
        with lab.db() as db:
            row = db.get(models.LibraryPaper, paper["id"])
            row.metadata_json = {**row.metadata_json, "bib": {"title": "Corrected title", "edited": ["title"]}}
            db.commit()

        same = await replace(http, paper["id"], PDF)
        assert same.status_code == 409 and same.json()["detail"] == "This is the same PDF"

        replaced = await replace(http, paper["id"], version(2))
        assert replaced.status_code == 200, replaced.text
        result = replaced.json()
        assert (result["id"], result["title"], result["tags"], result["favorite"]) == (
            paper["id"], paper["title"], ["Workload"], True)
        assert result["document_id"] != paper["document_id"] and result["filename"] == "paper-v2.pdf"
        assert result["metadata"]["bib"] == {"title": "Corrected title", "edited": ["title"]}
        assert result["job"]["kind"] == "parse" and result["shared_previous_version"] is False
        [previous] = result["metadata"]["versions"]
        assert {key: previous[key] for key in ("document_id", "filename", "size", "page_count")} == {
            "document_id": paper["document_id"], "filename": "paper.pdf", "size": len(PDF), "page_count": 2}
        assert [note["content"] for note in (await http.get(f"{path}/notes")).json()["items"]] == ["My reading notes"]
        assert (await http.get(f"{path}/content")).content == version(2)

        # The parse task is free; the AI guide waits for the reader to confirm its cost.
        assert (await replace(http, paper["id"], version(3))).status_code == 409
        with lab.db() as db:
            assert [job.kind for job in db.query(models.LibraryJob).filter_by(paper_id=paper["id"])] == ["parse"]

        old = await http.get(f"{path}/versions/{paper['document_id']}/content")
        assert old.status_code == 200 and old.content == PDF
        assert old.headers["content-disposition"].startswith("attachment")
        assert (await http.get(f"{path}/versions/{result['document_id']}/content")).status_code == 404
        act(lab, "bob")
        assert (await http.get(f"{path}/versions/{paper['document_id']}/content")).status_code == 404


@pytest.mark.asyncio
async def test_version_history_is_capped_and_deleting_keeps_stored_originals_like_current_ones(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        documents = [paper["document_id"]]
        for number in range(2, 9):
            finish_jobs(lab)
            result = (await replace(http, paper["id"], version(number), filename=f"v{number}.pdf")).json()
            documents.append(result["document_id"])
        history = result["metadata"]["versions"]
        assert [item["document_id"] for item in history] == documents[2:7]
        assert [item["filename"] for item in history] == ["v3.pdf", "v4.pdf", "v5.pdf", "v6.pdf", "v7.pdf"]

        # Going back to a listed version makes it current and drops it from the history.
        finish_jobs(lab)
        back = (await replace(http, paper["id"], version(4), filename="again.pdf")).json()
        assert back["document_id"] == documents[3]
        assert [item["document_id"] for item in back["metadata"]["versions"]] == [*documents[2:3], *documents[4:8]]

        objects = storage.library_root() / "objects"
        assert len(list(objects.glob("*.pdf"))) == 8
        assert (await http.delete(f"/library/papers/{paper['id']}")).status_code == 200
        assert len(list(objects.glob("*.pdf"))) == 8
        with lab.db() as db:
            for document_id in documents:
                assert storage.object_references(db, db.get(models.LibraryDocument, document_id).storage_key) == 1
        assert (await http.get(f"/library/papers/{paper['id']}/versions/{documents[2]}/content")).status_code == 404
        # As after deleting any paper, adding the same PDF again reuses its stored document.
        assert (await http.post("/library/papers", files={"file": ("v3.pdf", version(3), "application/pdf")})).json()[
            "document_id"] == documents[2]


@pytest.mark.asyncio
async def test_a_pdf_already_in_the_library_needs_confirmation(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        other = (await http.post("/library/papers", files={"file": ("other.pdf", version(2), "application/pdf")})).json()
        rejected = await replace(http, paper["id"], version(2))
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == {"code": "library_duplicate", "own": True, "groups": []}
        assert len(list((storage.library_root() / "objects").glob("*.pdf"))) == 2
        allowed = await replace(http, paper["id"], version(2), policy="add")
        assert allowed.status_code == 200 and allowed.json()["document_id"] == other["document_id"]
        assert allowed.json()["id"] == paper["id"]


@pytest.mark.asyncio
async def test_group_shares_keep_their_published_version_and_readings_cannot_be_replaced(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        rejected = await replace(http, entry["id"], version(2))
        assert rejected.status_code == 409 and rejected.json()["detail"] == "A group reading follows the group's version"

        act(lab, "alice")
        replaced = (await replace(http, paper["id"], version(2))).json()
        assert replaced["shared_previous_version"] is True
        with lab.db() as db:
            row = db.get(models.LibraryGroupShare, share["id"])
            assert (row.document_id, row.paper_id) == (paper["document_id"], paper["id"])
        act(lab, "bob")
        listed = (await http.get("/library/groups/lab/shares")).json()["items"][0]
        assert (listed["filename"], listed["version"]) == ("paper.pdf", 1)
        assert (await http.get(f"/library/papers/{entry['id']}/content")).content == PDF


@pytest.mark.asyncio
async def test_annotations_follow_text_still_at_the_same_place_and_others_stay_from_the_old_version(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False)
        with lab.db() as db:
            for block in db.query(models.LibraryBlock).filter_by(document_id=paper["document_id"]):
                block.bbox = [.1, .2, .9, .3]
            db.commit()
        path = f"/library/papers/{paper['id']}/annotations"
        quotes = [(0, "Attention and\nworkload"), (1, "Situation awareness"), (0, "A sentence that was removed")]
        for page, quote in quotes:
            response = await http.post(path, json={"page_index": page, "anchor": {"quote": quote, "rects": []}})
            assert response.status_code == 200, response.text
        replaced = (await replace(http, paper["id"], version(2))).json()
        assert {item["document_id"] for item in (await http.get(path)).json()["items"]} == {paper["document_id"]}

        new = replaced["document_id"]
        blocks = [{"id": f"n{page}", "document_id": new, "user_id": "alice", "page_index": page, "block_index": 0,
                   "text": text, "kind": "text", "bbox": bbox, "meta": {}, "parse_version": "v2"}
                  for page, text, bbox in ((0, "Attention and workload.", [.1, .2, .9, .31]),
                                           (1, "Situation awareness", [.1, .6, .9, .7]))]
        with lab.db() as db:
            sha256 = db.get(models.LibraryDocument, new).sha256
            jobs._save_parse({"id": replaced["job"]["id"], "user_id": "alice", "paper_id": paper["id"], "options": {}}, {"id": new}, {
                "revision_sha256": sha256, "parse_version": "v2", "blocks": blocks, "page_count": 2, "status": "ready",
                "metadata": {}, "pages": [{"page_index": 0}, {"page_index": 1}], "outline": []})(db, SimpleNamespace())
            db.commit()
        items = {item["anchor"]["quote"]: item for item in (await http.get(path)).json()["items"]}
        assert items["Attention and\nworkload"]["document_id"] == new
        assert items["Attention and\nworkload"]["anchor"]["source_revision"] == sha256
        # Moved to another place on the page, or no longer in the PDF: listed as from the previous version.
        assert items["Situation awareness"]["document_id"] == paper["document_id"]
        assert items["A sentence that was removed"]["document_id"] == paper["document_id"]

        share = (await http.post("/library/groups/lab/shares", json={
            "paper_id": paper["id"], "include_annotations": True})).json()
        with lab.db() as db:
            published = db.get(models.LibraryGroupShare, share["id"]).data["annotations"]
        assert [item["quote"] for item in published] == ["Attention and\nworkload"]
