import time
from types import SimpleNamespace

import pytest

from open_webui.models import library as models
from open_webui.models.groups import Group
from open_webui.test.unit.test_library_api import setup  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab  # noqa: F401
from open_webui.utils.library import groups, service, storage, supplements


def pdf_bytes(text="Group results on workload and attention."):
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page(width=500, height=700)
        page.insert_textbox(pymupdf.Rect(40, 70, 460, 150), text, fontsize=12)
        return pdf.tobytes()


@pytest.fixture
def guided(lab, monkeypatch):
    """A guide model in the settings and enough credit; workspace mirroring is not needed."""
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis, workspace

    async def mirrored(*_args):
        return {}

    monkeypatch.setattr(workspace, "publish_pdf", mirrored)
    monkeypatch.setattr(group_analysis, "balance", lambda _user_id: 100.0)
    monkeypatch.setattr(library_metadata, "_estimate", lambda *args, **kwargs: {"available": True, "low": 0.8, "high": 1.3})
    monkeypatch.setattr("open_webui.internal.db.get_db", lab.db)
    with lab.db() as db:
        # The site administrator designated root as the group's main manager (the PI), who pays.
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {**group.data["library"], "main_manager_id": "root"}}
        db.commit()
    return lab


async def fund(lab, http):
    """The group's papers are processed on the manager's account, with the manager's AI guide model."""
    act(lab, "root")
    await http.put("/library/settings", json={"translation_model_id": "vision-model", "target_language": "zh-CN"})
    act(lab, "alice")


async def direct_upload(http, content, name="s41586-paper.pdf", **params):
    return await http.post("/library/groups/lab/upload", params=params, files={"file": (name, content, "application/pdf")})


async def run_parse(lab, job):
    from starlette.requests import Request
    from open_webui.utils.library import jobs

    request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": lab.app, "state": {}})
    await jobs.run_job(request, SimpleNamespace(id=job["user_id"], role="user"), job["id"])


def guide_jobs(lab, paper_id):
    with lab.db() as db:
        return db.query(models.LibraryJob).filter_by(paper_id=paper_id, kind="guide").all()


@pytest.mark.asyncio
@pytest.mark.parametrize("collection", ["output", "shared"])
async def test_direct_upload_stays_in_the_group_and_starts_the_guide_once(guided, collection):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        params = {"collection": collection, "tags": ["Workload"], "note": "Our study"}
        if collection == "output":
            assert (await direct_upload(http, pdf_bytes(), **params)).status_code == 422  # the role is required
            params["role"] = "led"
        response = await direct_upload(http, pdf_bytes(), **params)
        assert response.status_code == 200, response.text
        share = response.json()
        assert share["guide"] == "started" and share["collection"] == collection and share["tags"] == ["Workload"]
        assert not share["in_library"] and share["published"] is None
        if collection == "output":
            assert share["role"] == "led"
        else:
            assert share["sharer_name"] == "Alice"

        with lab.db() as db:
            paper = db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, share["id"]).paper_id)
            assert paper.user_id == "root" and paper.metadata_json["group_upload"] == "lab"
            assert paper.metadata_json["auto_guide"]["model_id"] == "vision-model"
            paper_id = paper.id
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]

        # Not on any bookshelf: list, search, tags and folder counts.
        assert (await http.get("/library/papers")).json()["items"] == []
        assert (await http.get("/library/tags")).json()["items"] == []
        assert all(folder["paper_count"] == 0 for folder in (await http.get("/library/folders")).json()["items"])
        # The group lists it for every member.
        act(lab, "bob")
        assert [item["id"] for item in (await http.get("/library/groups/lab/shares")).json()["items"]] == [share["id"]]

        act(lab, "alice")
        await run_parse(lab, parse)
        assert (await http.post("/library/search", json={"query": "workload attention"})).json()["items"] == []
        [guide] = guide_jobs(lab, paper_id)
        assert (guide.model_id, guide.options["target_language"], guide.status) == ("vision-model", "zh-CN", "queued")
        assert guide.user_id == "root"  # billed to the group's manager
        assert service.start_auto_guides("root", paper.document_id) == []
        assert len(guide_jobs(lab, paper_id)) == 1
        with lab.db() as db:
            assert "auto_guide" not in db.get(models.LibraryPaper, paper_id).metadata_json
            assert not db.get(models.LibraryGroupShare, share["id"]).data["published_complete"]

        # Saving it to my library adds my own entry over the same stored PDF; the group's paper stays.
        saved = (await http.post(f"/library/groups/shares/{share['id']}/save", json={})).json()
        assert saved["id"] != paper_id and not saved["already"]
        assert [item["id"] for item in (await http.get("/library/papers")).json()["items"]] == [saved["id"]]
        with lab.db() as db:
            mine = db.get(models.LibraryDocument, db.get(models.LibraryPaper, saved["id"]).document_id)
            group_copy = db.get(models.LibraryDocument, paper.document_id)
            assert storage.get_document_path(mine).stat().st_ino == storage.get_document_path(group_copy).stat().st_ino


@pytest.mark.asyncio
async def test_direct_upload_skips_the_guide_without_a_model_or_credit(guided, monkeypatch):
    from open_webui.routers import library_metadata
    from open_webui.utils.library import group_analysis

    lab = guided
    async with client(lab) as http:
        act(lab, "alice")
        skipped = (await direct_upload(http, pdf_bytes("First"), collection="output", role="participated")).json()
        assert (skipped["guide"], skipped["guide_reason"]) == ("skipped", "no_model")

        await fund(lab, http)
        monkeypatch.setattr(group_analysis, "balance", lambda _user_id: 1.0)
        monkeypatch.setattr(library_metadata, "_estimate", lambda *args, **kwargs: {"available": True, "low": 4, "high": 5})
        short = (await direct_upload(http, pdf_bytes("Second"), name="second.pdf")).json()
        assert (short["guide"], short["guide_reason"]) == ("skipped", "insufficient_balance")
        third = pdf_bytes("Third")
        off = (await direct_upload(http, third, name="third.pdf", auto_guide="false")).json()
        assert "guide" not in off
        with lab.db() as db:
            assert not any("auto_guide" in (paper.metadata_json or {}) for paper in db.query(models.LibraryPaper))
        # The same PDF again in the same collection asks first, and reuses the group's paper.
        again = await direct_upload(http, third, name="third.pdf")
        assert again.status_code == 409 and again.json()["detail"]["code"] == "library_group_duplicate"
        assert (await direct_upload(http, third, name="third.pdf", duplicate_policy="add")).status_code == 200
        with lab.db() as db:
            assert db.query(models.LibraryPaper).filter(models.LibraryPaper.deleted_at.is_(None)).count() == 3


@pytest.mark.asyncio
async def test_group_paper_dates_by_its_bibliography_and_publishes_the_finished_guide(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes(), name="upload.pdf", collection="output", role="led")).json()
        with lab.db() as db:
            row = db.get(models.LibraryGroupShare, share["id"])
            assert row.data["published"] is None and row.data["dated_at"] is None and row.title == "upload"
            paper = db.get(models.LibraryPaper, row.paper_id)
            document = db.get(models.LibraryDocument, paper.document_id)
            # The guide finished on the group's paper, under the paying manager.
            document.status, document.parse_version, document.page_count = "ready", "v1", 1
            version = f"{document.sha256}:v1"
            paper.metadata_json = {key: value for key, value in paper.metadata_json.items() if key != "auto_guide"}
            db.add(models.LibraryBlock(id="b0", document_id=document.id, user_id="root", page_index=0, block_index=0,
                                       text="Workload", kind="text", meta={}, parse_version="v1"))
            for kind, data in (("guide_paper", {"bib": {"title": "Workload and attention", "year": 2024, "month": 3},
                                                "guide": [{"title": "Findings", "content": "Attention drops."}]}),
                               ("translation", {"block_id": "b0", "translation": "负荷", "target_language": "zh-CN"})):
                db.add(models.LibraryArtifact(id=kind, paper_id=paper.id, document_id=document.id, user_id="root",
                                              kind=kind, cache_key=kind, model_id="vision-model", source_version=version,
                                              data=data, created_at=int(time.time())))
            db.query(models.LibraryJob).update({"status": "completed"})
            db.commit()

        act(lab, "bob")
        [listed] = (await http.get("/library/groups/lab/shares")).json()["items"]
        assert listed["title"] == "Workload and attention" and listed["shared_day"] == "2024-03-01"
        assert listed["bib"]["year"] == 2024
        opened = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        assert opened["metadata"]["guide"]["sections"] == [{"title": "Findings", "content": "Attention drops."}]
        translations = (await http.get(f"/library/papers/{opened['id']}/artifacts", params={"kind": "translation"})).json()
        assert [item["data"]["translation"] for item in translations["items"]] == ["负荷"]
        with lab.db() as db:
            assert groups.output_stats(db, "lab")["years"] == [2024]


def test_supplement_classes():
    cases = {
        ("Biosafety Certificate.pdf", "pdf"): "archive", ("IRB_approval_2023.pdf", "pdf"): "archive",
        ("Animal protocol.pdf", "pdf"): "archive", ("ethics statement.pdf", "pdf"): "archive",
        ("Informed consent form.pdf", "pdf"): "archive", ("Software license.pdf", "pdf"): "archive",
        ("伦理批件.pdf", "pdf"): "archive", ("知情同意书.pdf", "pdf"): "archive", ("生物安全许可证书.pdf", "pdf"): "archive",
        ("实验动物备案.pdf", "pdf"): "archive", ("技术服务合同.pdf", "pdf"): "archive",
        ("Supplementary Information.pdf", "pdf"): "translate", ("mmc1.pdf", "pdf"): "translate",
        ("Methods appendix (third version).pdf", "pdf"): "translate",
        ("Movie S1.mp4", "video"): "archive", ("Data S1.xlsx", "data"): "archive", ("code.zip", "archive"): "archive",
        ("figure.png", "image"): "archive",
    }
    assert {key: supplements.default_processing(*key) for key in cases} == cases


@pytest.mark.asyncio
async def test_translated_supplements_get_a_hidden_processed_paper_and_archives_nothing(guided):
    lab = guided
    appendix = pdf_bytes("Supplementary methods describe the workload task.")
    permit = pdf_bytes("Ethics committee approval letter.")
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes(), collection="output", role="led")).json()
        base = f"/library/groups/shares/{share['id']}/supplements"
        lab.scheduled.clear()
        item = (await http.post(base, params={"name": "Supplementary Information.pdf"}, content=appendix)).json()
        archived = (await http.post(base, params={"name": "Ethics approval.pdf"}, content=permit)).json()
        video = (await http.post(base, params={"name": "Movie S1.mp4", "processing": "translate"}, content=b"v" * 64)).json()
        assert (item["processing"], item["guide"], item["state"]) == ("translate", "started", "running")
        assert (archived["processing"], archived["paper_id"]) == ("archive", None) and "guide" not in archived
        assert (video["processing"], video["paper_id"]) == ("archive", None)
        with lab.db() as db:
            linked = db.get(models.LibraryPaper, item["paper_id"]) if item["paper_id"] else db.query(models.LibraryPaper).filter(
                models.LibraryPaper.user_id == "root", models.LibraryPaper.title == "Supplementary Information").one()
            assert linked.user_id == "root" and linked.metadata_json["supplement_of"]["share_id"] == share["id"]
            linked_id = linked.id
            assert linked.metadata_json["auto_guide"]["model_id"] == "vision-model"
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]
        assert parse["paper_id"] == linked_id
        assert (await http.get("/library/papers")).json()["items"] == []

        # Parsed and indexed for search, labelled as the parent's supplementary material; then the guide.
        await run_parse(lab, parse)
        with lab.db() as db:
            kinds = {job.kind for job in db.query(models.LibraryJob).filter_by(paper_id=linked_id)}
        assert kinds == {"parse", "embed", "guide"}
        act(lab, "root")
        found = (await http.post("/library/search", json={"query": "supplementary methods workload"})).json()["items"]
        act(lab, "alice")
        assert found and {hit["title"] for hit in found} == {"s41586-paper（补充材料：Supplementary Information）"}

        # Whoever added it, or a manager, chooses the class; switching back keeps the results.
        act(lab, "bob")
        assert (await http.patch(f"{base}/{item['id']}", json={"processing": "archive"})).status_code == 403
        act(lab, "alice")
        kept = (await http.patch(f"{base}/{item['id']}", json={"processing": "archive"})).json()
        assert kept["processing"] == "archive"
        assert (await http.patch(f"{base}/{video['id']}", json={"processing": "translate"})).status_code == 422
        act(lab, "root")
        lab.scheduled.clear()
        switched = (await http.patch(f"{base}/{archived['id']}", json={"processing": "translate"})).json()
        assert switched["processing"] == "translate" and switched["guide"] == "started"
        assert [job["kind"] for job in lab.scheduled] == ["parse"]


@pytest.mark.asyncio
async def test_personal_supplement_class_switch_starts_processing(guided):
    lab = guided
    async with client(lab) as http:
        act(lab, "alice")
        await http.put("/library/settings", json={"translation_model_id": "vision-model"})
        paper = (await http.post("/library/papers", files={"file": ("mine.pdf", pdf_bytes(), "application/pdf")})).json()
        base = f"/library/papers/{paper['id']}/supplements"
        item = (await http.post(base, params={"name": "伦理批件.pdf"}, content=pdf_bytes("Approval"))).json()
        assert (item["processing"], item["paper_id"]) == ("archive", None)
        switched = (await http.patch(f"{base}/{item['id']}", json={"processing": "translate"})).json()
        assert switched["guide"] == "started" and switched["paper_id"]
        # The supplement's paper sits beside its paper, not on the bookshelf.
        assert [entry["id"] for entry in (await http.get("/library/papers")).json()["items"]] == [paper["id"]]
        act(lab, "bob")
        assert (await http.patch(f"{base}/{item['id']}", json={"processing": "archive"})).status_code == 404


@pytest.mark.asyncio
async def test_removing_a_direct_upload_clears_the_groups_hidden_copies(guided):
    lab = guided
    async with client(lab) as http:
        await fund(lab, http)
        share = (await direct_upload(http, pdf_bytes())).json()
        item = (await http.post(f"/library/groups/shares/{share['id']}/supplements", params={"name": "SI.pdf"},
                                content=pdf_bytes("Supplementary methods."))).json()
        kept = (await direct_upload(http, pdf_bytes("Another study on attention."), name="kept.pdf")).json()
        on_shelf = (await http.post(f"/library/groups/shares/{kept['id']}/save", json={})).json()["id"]
        with lab.db() as db:
            hidden = db.get(models.LibraryGroupShare, share["id"]).paper_id
            linked = db.query(models.LibraryPaper).filter(models.LibraryPaper.user_id == "root",
                                                          models.LibraryPaper.title == "SI").one().id

        act(lab, "root")
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 200
        assert (await http.delete(f"/library/groups/shares/{kept['id']}")).status_code == 200
        with lab.db() as db:
            assert db.get(models.LibraryPaper, hidden).deleted_at is not None
            assert db.get(models.LibraryPaper, linked).deleted_at is not None
            # A paper the uploader saved to their bookshelf is theirs to keep.
            assert db.get(models.LibraryPaper, on_shelf).deleted_at is None


@pytest.mark.asyncio
async def test_without_a_main_manager_the_uploader_pays(guided):
    lab = guided
    with lab.db() as db:
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {key: value for key, value in group.data["library"].items() if key != "main_manager_id"}}
        db.commit()
    async with client(lab) as http:
        act(lab, "alice")
        share = (await direct_upload(http, pdf_bytes())).json()
        with lab.db() as db:
            assert db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, share["id"]).paper_id).user_id == "alice"


@pytest.mark.asyncio
async def test_conversations_about_a_shared_paper_are_paid_by_the_pi(guided, monkeypatch):
    from open_webui.utils.library import funding

    lab = guided
    monkeypatch.setattr(funding, "get_db", lab.db)
    monkeypatch.setattr(funding, "ENABLE_LIBRARY", True)
    async with client(lab) as http:
        act(lab, "alice")
        mine = (await http.post("/library/papers", files={"file": ("mine.pdf", pdf_bytes(), "application/pdf")})).json()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": mine["id"]})).json()
        act(lab, "bob")
        entry = (await http.post(f"/library/groups/shares/{share['id']}/library")).json()
        with lab.db() as db:
            for paper_id, chat in ((entry["id"], "chat-shared"), (mine["id"], "chat-own")):
                paper = db.get(models.LibraryPaper, paper_id)
                paper.metadata_json = {**paper.metadata_json, "library_chat_id": chat}
            db.commit()
    assert funding.chat_payer("chat-shared", "bob") == "root"
    # Reading in one's own library is paid by oneself; so is the PI's own conversation.
    assert funding.chat_payer("chat-own", "alice") is None
    assert funding.chat_payer("chat-shared", "root") is None
    with lab.db() as db:
        db.get(models.LibraryGroupShare, share["id"]).revoked_at = int(time.time())
        db.commit()
    assert funding.chat_payer("chat-shared", "bob") is None


@pytest.mark.asyncio
async def test_group_papers_keep_their_wechat_article_link(guided):
    lab = guided
    article = "https://mp.weixin.qq.com/s/group-news"
    async with client(lab) as http:
        act(lab, "alice")
        share = (await direct_upload(http, pdf_bytes(), collection="output", role="participated", links=[article])).json()
        assert share["links"] == [{"url": article, "kind": "wechat"}] and share["role"] == "participated"
        assert (await direct_upload(http, pdf_bytes("Other"), name="o.pdf", links=["ftp://x"])).status_code == 422
        act(lab, "root")
        edited = (await http.patch(f"/library/groups/shares/{share['id']}", json={"links": [article, "https://lab.example/news"]})).json()
        assert [item["kind"] for item in edited["links"]] == ["wechat", "web"]


async def lab_tables(lab, http):
    """Two group term tables; returns the second table's id."""
    act(lab, "root", "admin")
    saved = (await http.put("/library/groups/lab/settings", json={"glossaries": [
        {"id": "default", "name": "Methods", "instructions": "Keep abbreviations.", "terms": {"graph": "图谱"}},
        {"name": "Devices", "instructions": "Use model numbers as written.", "terms": {"eye tracker": "眼动仪"}},
    ]})).json()
    return saved["glossaries"][1]["id"]


@pytest.mark.asyncio
async def test_upload_guide_uses_the_uploaders_terms_and_language_not_the_payers(guided):
    lab = guided
    async with client(lab) as http:
        devices = await lab_tables(lab, http)
        await fund(lab, http)
        act(lab, "root")
        await http.put("/library/settings", json={"glossary": {"workload": "PI 负荷"}, "translation_instructions": "PI style"})
        act(lab, "alice")
        await http.put("/library/settings", json={"glossary": {"workload": "负荷"}, "target_language": "en",
                                                  "glossary_tables_off": [f"lab:{devices}"]})
        share = (await direct_upload(http, pdf_bytes())).json()
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, share["id"]).paper_id)
            options = paper.metadata_json["auto_guide"]
        assert options["glossary"] == {"graph": "图谱", "workload": "负荷"} and options["target_language"] == "en"
        assert "Keep abbreviations" in options["instructions"] and "model numbers" not in options["instructions"]
        assert "PI" not in options["instructions"]
        [parse] = [job for job in lab.scheduled if job["kind"] == "parse"]
        await run_parse(lab, parse)
        [guide] = guide_jobs(lab, paper.id)
        assert guide.user_id == "root" and guide.model_id == "vision-model"
        assert guide.options["glossary"] == {"graph": "图谱", "workload": "负荷"} and guide.options["target_language"] == "en"

        # Leaving out my own glossary is a saved choice the next upload follows.
        await http.put("/library/settings", json={"personal_glossary": False})
        assert (await http.get("/library/settings")).json()["personal_glossary"] is False
        second = (await direct_upload(http, pdf_bytes("Second"), name="second.pdf")).json()
        with lab.db() as db:
            paper = db.get(models.LibraryPaper, db.get(models.LibraryGroupShare, second["id"]).paper_id)
            assert paper.metadata_json["auto_guide"]["glossary"] == {"graph": "图谱"}


async def shared_with_guide(lab, http):
    from open_webui.test.unit.test_library_groups import parsed_paper

    act(lab, "alice")
    await http.put("/library/settings", json={"translation_model_id": "vision-model", "glossary": {"workload": "负荷"}})
    paper = await parsed_paper(lab, http, translated=False)
    response = await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"], "auto_guide": True})
    assert response.status_code == 200, response.text
    return paper, response.json()


@pytest.mark.asyncio
async def test_member_guide_on_a_shared_paper_is_billed_to_the_pi(guided, monkeypatch):
    from starlette.requests import Request
    from open_webui.models.users import Users
    from open_webui.utils.library import group_analysis, jobs, model_gateway

    lab = guided
    checked = []
    monkeypatch.setattr(group_analysis, "balance", lambda user_id: checked.append(user_id) or (100.0 if user_id == "root" else 0.0))
    async with client(lab) as http:
        paper, share = await shared_with_guide(lab, http)
        assert share["guide"] == "started" and checked == ["root"]
        [guide] = guide_jobs(lab, paper["id"])
        # The job, its results and its terms stay the member's; only the payer is the PI.
        assert guide.user_id == "alice" and guide.options["_payer_id"] == "root"
        assert guide.options["glossary"] == {"workload": "负荷"}

        # A client cannot name a payer.
        monkeypatch.setattr(model_gateway, "library_model_catalog", lambda *_args: {"vision-model": {}})
        own = (await http.post(f"/library/papers/{paper['id']}/jobs", json={
            "kind": "guide", "model_id": "vision-model", "options": {"_payer_id": "root"}})).json()
        assert "_payer_id" not in own["options"]

        billed = []

        def gateway(_request, payer, **_kwargs):
            billed.append(payer.id)
            raise ValueError("payer_checked")

        monkeypatch.setattr(jobs, "openwebui_complete", gateway)
        monkeypatch.setattr(Users, "get_user_by_id", lambda user_id: SimpleNamespace(id=user_id) if user_id == "root" else None)
        request = Request({"type": "http", "method": "POST", "path": "/library", "headers": [], "app": lab.app, "state": {}})
        with lab.db() as db:
            translate = service.enqueue_job(db, "alice", paper["id"], "translate", "vision-model", {}, payer_id="root")
            orphan = service.enqueue_job(db, "alice", paper["id"], "translate", "vision-model", {"block_ids": ["b0"]},
                                         payer_id="gone")
            db.commit()
            translate_id, orphan_id = translate.id, orphan.id
        for job_id in (translate_id, orphan_id):
            await jobs.run_job(request, SimpleNamespace(id="alice", role="user"), job_id)
        assert billed == ["root"]
        with lab.db() as db:
            assert db.get(models.LibraryJob, translate_id).error == "payer_checked"
            # A payer who no longer exists fails the job instead of charging the member.
            assert db.get(models.LibraryJob, orphan_id).error == "group_payer_unavailable"


@pytest.mark.asyncio
async def test_member_pays_for_a_shared_paper_guide_without_a_main_manager(guided, monkeypatch):
    from open_webui.utils.library import group_analysis

    lab = guided
    with lab.db() as db:
        group = db.get(Group, "lab")
        group.data = {**group.data, "library": {key: value for key, value in group.data["library"].items()
                                                if key != "main_manager_id"}}
        db.commit()
    checked = []
    monkeypatch.setattr(group_analysis, "balance", lambda user_id: checked.append(user_id) or 100.0)
    async with client(lab) as http:
        paper, share = await shared_with_guide(lab, http)
    assert share["guide"] == "started" and checked == ["alice"]
    [guide] = guide_jobs(lab, paper["id"])
    assert guide.user_id == "alice" and "_payer_id" not in guide.options
