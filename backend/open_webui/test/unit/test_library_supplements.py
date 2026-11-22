import hashlib
import os

import pytest

from open_webui.models import library as models
from open_webui.test.unit.test_library_api import PDF, setup, upload  # noqa: F401  (fixture reuse)
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper  # noqa: F401
from open_webui.utils.library import groups, supplements

VIDEO = bytes(range(256)) * 40


async def attach(http, path, content, name, mime="application/octet-stream"):
    response = await http.post(path, params={"name": name}, content=content, headers={"Content-Type": mime})
    assert response.status_code == 200, response.text
    return response.json()


def blob(content):
    return supplements.blob_path(hashlib.sha256(content).hexdigest())


@pytest.mark.asyncio
async def test_paper_supplements_stream_with_ranges_and_keep_metadata(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        video = await attach(http, base, VIDEO, "trial run.MOV", "video/quicktime")
        data = await attach(http, base, b"a,b\n1,2\n", "results.csv")
        assert (video["kind"], video["preview"], video["size"]) == ("video", "video", len(VIDEO))
        assert (data["kind"], data["preview"]) == ("data", None)
        assert "sha256" not in video and blob(VIDEO).is_file()

        content = f"{base}/{video['id']}/content"
        head = await http.head(content)
        assert head.status_code == 200 and head.headers["accept-ranges"] == "bytes"
        assert head.headers["content-type"] == "video/mp4" and head.headers["content-disposition"].startswith("inline")
        partial = await http.get(content, headers={"Range": "bytes=100-199"})
        assert partial.status_code == 206 and partial.content == VIDEO[100:200]
        assert partial.headers["content-range"] == f"bytes 100-199/{len(VIDEO)}"
        original = await http.get(content, params={"download": True})
        assert original.headers["content-disposition"].startswith("attachment") and original.content == VIDEO
        download = await http.get(f"{base}/{data['id']}/content")
        assert download.headers["content-disposition"].startswith("attachment") and download.content == b"a,b\n1,2\n"
        assert download.headers["content-security-policy"] == "sandbox"

        renamed = (await http.patch(f"{base}/{data['id']}", json={"name": "table S1.csv", "note": "Raw scores"})).json()
        assert (renamed["name"], renamed["note"]) == ("table S1.csv", "Raw scores")
        assert (await http.patch(f"{base}/{data['id']}", json={"name": "table.xlsx"})).status_code == 422
        # Editing the paper's metadata never drops the list.
        assert (await http.patch(f"/library/papers/{paper['id']}", json={"metadata": {"supplements": []}})).status_code == 422
        listed = (await http.get(base)).json()
        assert listed["can_edit"] and [item["name"] for item in listed["items"]] == ["video1.mov", "table S1.csv"]

        assert (await http.delete(f"{base}/{data['id']}")).status_code == 200
        assert not blob(b"a,b\n1,2\n").exists()
        act(lab, "bob")
        assert (await http.get(base)).status_code == 404
        assert (await http.get(content)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(("extension", "media_type"), [
    ("mp4", "video/mp4"), ("m4v", "video/mp4"), ("mov", "video/mp4"),
    ("webm", "video/webm"), ("ogv", "video/ogg"),
])
async def test_known_video_containers_keep_inline_types(lab, monkeypatch, extension, media_type):
    monkeypatch.setattr(supplements.mimetypes, "guess_type", lambda _name: (None, None))
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        video = await attach(http, base, VIDEO, f"clip.{extension.upper()}")
        assert video["preview"] == "video"
        head = await http.head(f"{base}/{video['id']}/content")
        assert head.status_code == 200 and head.headers["content-type"] == media_type


@pytest.mark.asyncio
async def test_attachment_numbers_are_independent_and_survive_rename(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        first = await attach(http, base, VIDEO, "Original recording.MOV")
        renamed = await http.patch(f"{base}/{first['id']}", json={"name": "Conference recording.mov"})
        assert renamed.status_code == 200 and renamed.json()["name"] == "Conference recording.mov"
        second = await attach(http, base, VIDEO, "Another recording.mp4")
        pdf = b"%PDF-1.7\ncertificate\n%%EOF"
        ordinary = await http.post(base, params={"name": "WeChat certificate.pdf"}, content=pdf)
        assert ordinary.status_code == 200
        assert (ordinary.json()["name"], ordinary.json()["category"], ordinary.json()["processing"]) == (
            "supplement1.pdf", None, "archive")
        invalid = await http.post(base, params={"name": "clip.mp4", "category": "wechat"}, content=VIDEO)
        assert invalid.status_code == 422
        assert first["name"] == "video1.mov" and second["name"] == "video2.mp4"
        assert [item["name"] for item in (await http.get(base)).json()["items"]] == [
            "Conference recording.mov", "video2.mp4", "supplement1.pdf"
        ]
        third = await attach(http, base, VIDEO, "camera take.mp4")
        assert (await http.patch(f"{base}/{third['id']}", json={"name": "Video2.MP4"})).status_code == 409
        assert (await http.delete(f"{base}/{third['id']}")).status_code == 200
        assert (await attach(http, base, VIDEO, "new take.mov"))["name"] == "video4.mov"


@pytest.mark.asyncio
async def test_legacy_attachment_names_and_wechat_category_remain_visible(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        first = await attach(http, base, VIDEO, "clip.MOV")
        content = b"%PDF-1.7\nArchived article\n%%EOF"
        legacy_pdf = await http.post(base, params={"name": "article.pdf", "processing": "archive"}, content=content)
        assert legacy_pdf.status_code == 200
        with lab.db() as db:
            record = db.get(models.LibraryPaper, paper["id"])
            video, article = [{key: value for key, value in item.items()
                               if key not in ("category", "original_name", "sequence", "processing")}
                              for item in supplements.items_of(record)]
            record.metadata_json = {**record.metadata_json, "supplements": [
                {**video, "name": "Legacy export.MOV"},
                {**article, "name": "WeChat archive.pdf"},
            ]}
            db.commit()
        items = (await http.get(base)).json()["items"]
        assert [(item["name"], item["category"]) for item in items] == [
            ("Legacy export.MOV", None), ("WeChat archive.pdf", "wechat")
        ]
        assert (await http.get(f"{base}/{first['id']}/content")).content == VIDEO
        next_video = await attach(http, base, VIDEO, "Next.mp4")
        assert next_video["name"] == "video2.mp4"


@pytest.mark.asyncio
async def test_supplement_upload_limits(lab, monkeypatch):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        declared = await http.post(base, params={"name": "big.mp4"}, content=b"x",
                                   headers={"X-File-Size": str(2 * 1024 ** 3)})
        assert declared.status_code == 413
        monkeypatch.setattr(supplements, "MAX_SUPPLEMENT_BYTES", 10)
        async def chunks():
            yield b"0123456789"
            yield b"x"

        streamed = await http.post(base, params={"name": "big.bin"}, content=chunks())
        assert streamed.status_code == 413
        assert (await http.post(base, params={"name": "empty.txt"}, content=b"")).status_code == 400
        assert not list((lab.tmp_path / "library" / "staging").iterdir())
        assert (await http.get(base)).json()["items"] == []


@pytest.mark.asyncio
async def test_share_publishes_selected_supplements_and_editors_change_them(lab):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http, translated=False, guided=True)
        base = f"/library/papers/{paper['id']}/supplements"
        video = await attach(http, base, VIDEO, "clip.mp4", "video/mp4")
        private = await attach(http, base, b"draft notes", "draft.txt")
        share = (await http.post("/library/groups/lab/shares", json={
            "paper_id": paper["id"], "supplement_ids": [video["id"]]})).json()
        assert (share["supplement_count"], share["supplement_kinds"]) == (1, ["video"])
        shared = f"/library/groups/shares/{share['id']}/supplements"
        # Later private changes leave the publication as it was.
        await http.patch(f"{base}/{video['id']}", json={"name": "renamed.mp4"})

        act(lab, "bob")
        listed = (await http.get(shared)).json()
        # Every member adds supplementary materials; only managers remove them.
        assert listed["can_edit"] and not listed["can_remove"] and [item["name"] for item in listed["items"]] == ["video1.mp4"]
        assert listed["items"][0]["added_by_name"] == "Alice"
        partial = await http.get(f"{shared}/{video['id']}/content", headers={"Range": "bytes=0-9"})
        assert partial.status_code == 206 and partial.content == VIDEO[:10]
        mine = await attach(http, shared, b"bob", "mine.txt")
        assert (await http.patch(f"{shared}/{video['id']}", json={"name": "not-mine.mp4"})).status_code == 403
        assert (await http.patch(f"{shared}/{mine['id']}", json={"name": "invalid.csv"})).status_code == 422
        renamed = await http.patch(f"{shared}/{mine['id']}", json={"name": "Member notes.txt"})
        assert renamed.status_code == 200 and renamed.json()["name"] == "Member notes.txt"
        assert (await http.delete(f"{shared}/{video['id']}")).status_code == 403
        assert not (await http.get(f"/library/groups/shares/{share['id']}/comments")).json()["items"]

        act(lab, "alice")
        assert (await http.delete(f"{shared}/{mine['id']}")).status_code == 403
        assert (await http.patch(f"{shared}/{mine['id']}", json={"name": "not-mine.txt"})).status_code == 403
        act(lab, "root")
        added = await attach(http, shared, b"slides", "slides.pptx")
        assert added["kind"] == "document" and (await http.get(shared)).json()["can_remove"]
        renamed = await http.patch(f"{shared}/{added['id']}", json={"name": "Lab slides.pptx"})
        assert renamed.status_code == 200 and renamed.json()["name"] == "Lab slides.pptx"
        assert (await http.patch(f"{shared}/{video['id']}", json={"name": "Published clip.mp4"})).status_code == 200
        assert (await http.get(f"{shared}/{video['id']}/content", params={"download": True})).content == VIDEO
        assert (await http.delete(f"{shared}/{added['id']}")).status_code == 200
        assert (await http.delete(f"{shared}/{mine['id']}")).status_code == 200
        assert not blob(b"slides").exists()

        log = (await http.get("/library/groups/lab/log", params={"share_id": share["id"]})).json()["items"]
        events = [(item["action"], item.get("supplement"), item["user_name"]) for item in log if "supplement" in item["action"]]
        assert events == [("supplement_removed", {"name": "Member notes.txt", "size": 3, "kind": "document"}, "Root"),
                          ("supplement_removed", {"name": "Lab slides.pptx", "size": 6, "kind": "document"}, "Root"),
                          ("supplement_added", {"name": "document2.pptx", "size": 6, "kind": "document"}, "Root"),
                          ("supplement_added", {"name": "document1.txt", "size": 3, "kind": "document"}, "Bob")]
        with lab.db() as db:
            assert not db.query(models.LibraryGroupNotification).filter_by(kind="supplement").count()
            notices = db.query(models.LibraryGroupNotification).all()
            assert len(notices) == 2
            assert {(notice.user_id, notice.kind, notice.share_id) for notice in notices} == {
                ("bob", "share", share["id"]), ("root", "share", share["id"]),
            }

        # Removing the private copy keeps the published file; revoking the share releases it.
        act(lab, "alice")
        assert (await http.delete(f"{base}/{video['id']}")).status_code == 200
        assert blob(VIDEO).is_file() and blob(b"draft notes").is_file()
        act(lab, "root")
        assert (await http.delete(f"/library/groups/shares/{share['id']}")).status_code == 200
        assert not blob(VIDEO).exists()
        act(lab, "alice")
        assert [item["id"] for item in (await http.get(base)).json()["items"]] == [private["id"]]


@pytest.mark.asyncio
async def test_group_quota_counts_distinct_files(lab, monkeypatch):
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        await attach(http, base, VIDEO, "clip.mp4")
        await attach(http, base, VIDEO, "same clip.mp4")
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        assert share["supplement_count"] == 2
        [group] = (await http.get("/library/groups")).json()["items"]
        assert group["storage_used"] == len(PDF) + len(VIDEO) and group["storage_limit"] == 20 * 1024 ** 3

        shared = f"/library/groups/shares/{share['id']}/supplements"
        monkeypatch.setattr(groups, "SHARE_QUOTA_BYTES", len(PDF) + len(VIDEO) + 5)
        async def same_bytes():
            yield VIDEO

        # Identical bytes take no new space (a declared size is checked before reading the body).
        assert (await http.post(shared, params={"name": "again.mp4"}, content=same_bytes())).status_code == 200
        full = await http.post(shared, params={"name": "more.bin"}, content=b"0123456789")
        assert full.status_code == 413 and "20 GB" in full.json()["detail"]
        declared = await http.post(shared, params={"name": "more.bin"}, content=b"0", headers={"X-File-Size": "100"})
        assert declared.status_code == 413
        assert not list((lab.tmp_path / "library" / "staging").iterdir())
        with lab.db() as db:
            assert groups.storage_used(db, "lab") == len(PDF) + len(VIDEO)


@pytest.mark.asyncio
async def test_pdf_supplement_opens_as_a_paper_without_copying(lab, monkeypatch):
    from open_webui.utils.library import workspace

    async def mirrored(*_args):
        return {}

    monkeypatch.setattr(workspace, "publish_pdf", mirrored)
    appendix = b"%PDF-1.7\nappendix" + b"9" * 300 + b"\n%%EOF"
    async with client(lab) as http:
        act(lab, "alice")
        paper = await upload(http)
        base = f"/library/papers/{paper['id']}/supplements"
        # An archived PDF opens as a paper only on request.
        item = (await http.post(base, params={"name": "Appendix S1.pdf", "processing": "archive"}, content=appendix,
                                headers={"Content-Type": "application/pdf"})).json()
        assert (item["processing"], item["paper_id"]) == ("archive", None)
        video = await attach(http, base, VIDEO, "clip.webm")
        assert (await http.post(f"{base}/{video['id']}/paper")).status_code == 415
        opened = (await http.post(f"{base}/{item['id']}/paper")).json()
        assert opened["title"] == "supplement1" and opened["folder_id"] == paper["folder_id"]
        assert opened["metadata"]["supplement_of"] == {"paper_id": paper["id"], "supplement_id": item["id"],
                                                       "title": paper["title"]}
        assert opened["job"]["kind"] == "parse"
        again = (await http.post(f"{base}/{item['id']}/paper")).json()
        assert again["id"] == opened["id"] and again["job"] is None
        assert (await http.get(base)).json()["items"][0]["paper_id"] is None
        with lab.db() as db:
            document = db.get(models.LibraryDocument, opened["document_id"])
            from open_webui.utils.library import storage
            assert os.stat(storage.get_document_path(document)).st_ino == os.stat(blob(appendix)).st_ino
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()

        act(lab, "bob")
        shared = f"/library/groups/shares/{share['id']}/supplements"
        assert (await http.get(shared)).json()["items"][0]["paper_id"] is None
        mine = (await http.post(f"{shared}/{item['id']}/paper")).json()
        assert mine["id"] != opened["id"] and mine["metadata"]["supplement_of"]["share_id"] == share["id"]
        assert (await http.get(shared)).json()["items"][0]["paper_id"] is None
        assert (await http.get(f"/library/papers/{mine['id']}/content")).content == appendix
        with lab.db() as db:
            assert db.get(models.LibraryDocument, mine["document_id"]).storage_key == document.storage_key

        act(lab, "alice")
        assert (await http.delete(f"{base}/{item['id']}")).status_code == 200
        assert blob(appendix).is_file()  # still published in the share
        assert (await http.get(f"/library/papers/{opened['id']}/content")).content == appendix
