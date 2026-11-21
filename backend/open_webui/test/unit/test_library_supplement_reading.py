import time
from types import SimpleNamespace

import pytest

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import setup, upload  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.test.unit.test_library_group_upload import direct_upload, fund, guided, pdf_bytes  # noqa: F401
from open_webui.utils.library import supplements, tools


def process(lab, paper_id, *, translations=("补充方法",), guide=True):
    """Finish the group's processing of a supplement paper: text, translations and the AI guide."""
    with lab.db() as db:
        paper = db.get(models.LibraryPaper, paper_id)
        document = db.get(models.LibraryDocument, paper.document_id)
        document.status, document.parse_version, document.page_count = "ready", "v1", 2
        version = f"{document.sha256}:v1"
        if not db.query(models.LibraryBlock).filter_by(document_id=document.id).count():
            for index, text in enumerate(["Supplementary methods describe the workload task.", "Table S1 lists scores."]):
                db.add(models.LibraryBlock(id=f"{paper_id}-b{index}", document_id=document.id, user_id=paper.user_id,
                                           page_index=index, block_index=0, text=text, kind="text", meta={},
                                           parse_version="v1"))
        for index, text in enumerate(translations):
            db.add(models.LibraryArtifact(id=f"{paper_id}-t{index}-{time.time_ns()}", paper_id=paper_id,
                document_id=document.id, user_id=paper.user_id, kind="translation", cache_key=f"k{index}{time.time_ns()}",
                model_id="vision-model", source_version=version,
                data={"block_id": f"{paper_id}-b{index}", "page_index": index, "translation": text,
                      "target_language": "zh-CN"}, created_at=int(time.time())))
        if guide:
            paper.metadata_json = {**{k: v for k, v in paper.metadata_json.items() if k != "auto_guide"},
                "bib": {"summary": "Methods and scores behind the main results."},
                "guide": {"sections": [{"title": "Methods", "content": "Workload task."}], "source_version": version,
                          "status": "ready", "complete": True, "created_at": 1}}
        db.query(models.LibraryJob).filter_by(paper_id=paper_id).update({"status": "completed"})
        db.commit()


def jobs_of(lab, user_id):
    with lab.db() as db:
        return db.query(models.LibraryJob).filter_by(user_id=user_id).count()


@pytest.mark.asyncio
async def test_members_read_the_groups_processed_supplement_without_processing_it_again(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes(), collection="output", role="led")).json()
        base = f"/library/groups/shares/{share['id']}/supplements"
        item = (await http.post(base, params={"name": "Supplementary Information.pdf", "processing": "index"},
                                content=pdf_bytes("Supplementary methods."))).json()
        with lab.db() as db:
            processed = db.query(models.LibraryPaper).filter(models.LibraryPaper.user_id == "root",
                models.LibraryPaper.title == "supplement1").one().id
        process(lab, processed)

        act(lab, "bob")
        [listed] = (await http.get(base)).json()["items"]
        assert listed["paper_id"] is None
        assert "summary" not in listed
        before, scheduled = jobs_of(lab, "bob"), len(lab.scheduled)
        opened = (await http.post(f"{base}/{item['id']}/paper")).json()
        assert opened["job"] is None and "guide" not in opened["metadata"]
        assert opened["metadata"]["supplement_of"]["share_id"] == share["id"]
        assert opened["status"] == "ready" and opened["parse_version"] == "v1"
        translations = (await http.get(f"/library/papers/{opened['id']}/artifacts", params={"kind": "translation"})).json()
        assert translations["items"] == []
        assert jobs_of(lab, "bob") == before and len(lab.scheduled) == scheduled
        # Not on a bookshelf; my reading shows in the list.
        assert (await http.get("/library/papers")).json()["items"] == []
        assert (await http.get(base)).json()["items"][0]["paper_id"] == opened["id"]

        # Opening again reuses the copy and leaves legacy translations out of it.
        again = (await http.post(f"{base}/{item['id']}/paper")).json()
        assert again["id"] == opened["id"]
        process(lab, processed, translations=("补充方法", "表 S1 列出得分"), guide=False)
        (await http.post(f"{base}/{item['id']}/paper")).json()
        (await http.post(f"{base}/{item['id']}/paper")).json()
        translations = (await http.get(f"/library/papers/{opened['id']}/artifacts", params={"kind": "translation"})).json()
        assert translations["items"] == []
        assert jobs_of(lab, "bob") == before and len(lab.scheduled) == scheduled

        # The manager who processes it reads their own paper.
        act(lab, "root")
        assert (await http.post(f"{base}/{item['id']}/paper")).json()["id"] == processed


@pytest.mark.asyncio
async def test_group_search_finds_supplements_by_name_and_processed_text(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes(), name="main.pdf")).json()
        other = (await direct_upload(http, pdf_bytes("Unrelated study."), name="other.pdf")).json()
        base = f"/library/groups/shares/{share['id']}/supplements"
        item = (await http.post(base, params={"name": "Appendix.pdf", "processing": "index"}, content=pdf_bytes("Appendix text."))).json()
        video = (await http.post(base, params={"name": "Movie S1 treadmill.mp4"}, content=b"v" * 64)).json()
        with lab.db() as db:
            processed = db.query(models.LibraryPaper).filter(models.LibraryPaper.user_id == "root",
                models.LibraryPaper.title == "supplement1").one().id
        process(lab, processed)

        act(lab, "bob")
        found = (await http.get("/library/groups/lab/shares", params={"query": "workload task"})).json()["items"]
        assert [entry["id"] for entry in found] == [share["id"]]
        assert found[0]["supplement_hit"] == {"supplement_id": item["id"], "name": "supplement1.pdf", "page": 1,
                                              "text": "Supplementary methods describe the workload task."}
        named = (await http.post("/library/groups/lab/shares/search", json={"query": "TREADMILL"})).json()["items"]
        assert [(entry["id"], entry["supplement_hit"]["supplement_id"]) for entry in named] == [(share["id"], video["id"])]
        assert named[0]["supplement_hit"]["name"] == "video1.mp4"
        parent = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        args = {"query": "workload task"}
        conversation = SimpleNamespace(context_state={"library": {"paper_ids": [parent["id"]]}})
        before = jobs_of(lab, "bob")
        results = (await tools.execute_library_search("bob", conversation, args))["results"]
        [hit] = [row for row in results if "Supplementary methods" in row["text"]]
        assert hit["paper_id"] != parent["id"]
        assert hit["viewer_url"] == f"/library/papers/{parent['id']}?supplement={item['id']}&supplementPage=1&share={share['id']}"
        assert "supplement1" in hit["title"] and jobs_of(lab, "bob") == before
        result = (await http.post("/library/search", json={**args, "paper_ids": [parent["id"]]})).json()
        assert hit["citation_id"] in {row["source_id"] for row in result["items"]}
        generated = (await http.get("/library/groups/lab/shares", params={"query": "video1.mp4"})).json()["items"]
        assert [entry["supplement_hit"]["supplement_id"] for entry in generated] == [video["id"]]
        everything = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert all("supplement_hit" not in entry for entry in everything)
        summary = next(entry for entry in everything if entry["id"] == share["id"])["supplement_summary"]
        assert summary == {"count": 2, "size": item["size"] + 64, "kinds": {"video": 1, "pdf": 1},
                           "tabs": {"data": 1, "videos": 1, "wechat": 0}}
        assert next(entry for entry in everything if entry["id"] == other["id"])["supplement_summary"] is None


@pytest.mark.asyncio
async def test_bookshelf_lists_a_supplement_summary_and_media_durations(lab, monkeypatch):
    measured = []

    def probe(path):
        measured.append(path)
        return 83.4

    monkeypatch.setattr(supplements, "probe_duration", probe)
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        await http.post(base, params={"name": "clip.mp4"}, content=b"v" * 100)
        await http.post(base, params={"name": "data.csv"}, content=b"a,b\n")
        scheduled = len(lab.scheduled)
        item = (await http.post(base, params={"name": "SI.pdf", "processing": "translate"},
                                content=b"%PDF-1.7\nsi\n%%EOF")).json()
        assert (item["processing"], item["paper_id"], item["state"]) == ("archive", None, "none")
        assert len(lab.scheduled) == scheduled
        [listed] = (await http.get("/library/papers")).json()["items"]
        assert listed["supplement_summary"] == {"count": 3, "size": 100 + 4 + 17,
                                                "kinds": {"video": 1, "pdf": 1, "data": 1},
                                                "tabs": {"data": 2, "videos": 1, "wechat": 0}}
        items = (await http.get(base)).json()["items"]
        assert [entry["duration"] for entry in items] == [83.4, None, None]
        (await http.get(base)).json()
        assert len(measured) == 1  # measured once, when added


@pytest.mark.asyncio
async def test_archived_supplement_with_legacy_text_is_only_readable_as_original(lab, monkeypatch):
    from open_webui.internal import db

    monkeypatch.setattr(db, "get_db", lab.db)
    async with client(lab) as http:
        act(lab, "alice")
        parent = await upload(http)
        base = f"/library/papers/{parent['id']}/supplements"
        pdf = pdf_bytes("Archived supplementary methods.")
        item = (await http.post(base, params={"name": "Archived appendix.pdf"}, content=pdf)).json()
        opened = (await http.post(f"{base}/{item['id']}/paper")).json()
        process(lab, opened["id"])
        assert (await http.get(f"/library/papers/{opened['id']}/content")).content == pdf

        for paper_ids in (None, [parent["id"]], [opened["id"]]):
            args = {"query": "workload task"}
            response = await http.post("/library/search", json={**args, "paper_ids": paper_ids})
            assert response.status_code == 200 and response.json()["items"] == []
            scope = {"paper_ids": paper_ids} if paper_ids else {}
            result = await tools.execute_library_search("alice", SimpleNamespace(context_state={"library": scope}), args)
            assert result["results"] == []

@pytest.mark.asyncio
async def test_files_only_lists_use_authorized_metadata_without_index_or_media_work(guided, monkeypatch):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes())).json()
        shared = f"/library/groups/shares/{share['id']}/supplements"
        act(lab, "alice")
        paper = await upload(http)
        private = f"/library/papers/{paper['id']}/supplements"
        for endpoint in (shared, private):
            uploaded = await http.post(endpoint, params={"name": "Methods.pdf", "category": "wechat", "processing": "index"},
                                       content=pdf_bytes("WeChat summary."))
            assert uploaded.status_code == 200, uploaded.text
        summary = (await http.get("/library/papers")).json()["items"][0]["supplement_summary"]
        assert summary["tabs"] == {"wechat": 1, "videos": 0, "data": 0}

        def unexpected(*args, **kwargs):
            pytest.fail("An attachment list should only read file metadata")

        for operation in ("processing_states", "measure", "blob_path"):
            monkeypatch.setattr(supplements, operation, unexpected)
        params = {"files_only": True}
        personal = (await http.get("/library/papers")).json()["items"]
        assert personal[0]["supplement_summary"]["tabs"]["wechat"] == 1
        assert "supplements" not in personal[0]["metadata"]
        shared_list = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert shared_list[0]["supplement_summary"]["tabs"]["wechat"] == 1
        for endpoint in (shared, private):
            result = (await http.get(endpoint, params=params)).json()
            assert result["can_edit"]
            [row] = result["items"]
            assert row["category"] == "wechat" and row["preview"] == "pdf" and "state" not in row
        act(lab, "bob")
        assert not (await http.get(shared, params=params)).json()["can_remove"]
        assert (await http.get(private, params=params)).status_code == 404
        act(lab, "carol")
        assert (await http.get(shared, params=params)).status_code == 404


def test_category_counts_agree_with_legacy_wechat_and_audio_entries():
    entries = [{"kind": "audio", "name": "a.ogg"}, {"kind": "pdf", "name": "公众号.pdf"},
               {"kind": "pdf", "name": "公众号.pdf", "sequence": 2}, {"kind": "pdf", "name": "methods.pdf"}]
    assert supplements.composition(entries)["tabs"] == {"data": 2, "videos": 1, "wechat": 1}
