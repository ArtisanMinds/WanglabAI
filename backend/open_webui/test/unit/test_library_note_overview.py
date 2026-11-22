import pytest

from open_webui.models.groups import Group, GroupMember
from open_webui.models.library import LibraryGroupMember
from open_webui.routers import library_note_overview
from open_webui.test.unit.test_library_api import setup, upload
from open_webui.test.unit.test_library_groups import act, client, lab, parsed_paper


@pytest.mark.asyncio
async def test_personal_and_published_notes_are_separate_snapshots(lab, monkeypatch):
    monkeypatch.setattr(library_note_overview, "get_db", lab.db)
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        base = f"/library/papers/{paper['id']}"
        original = f"Original [p. 2](/library/papers/{paper['id']}?page=2)"
        note = (await http.post(base + "/notes", json={"title": "Observation", "content": original})).json()
        private = (await http.post(base + "/notes", json={"title": "Unshared", "content": "Private"})).json()
        await http.post(base + "/annotations", json={"page_index": 1, "anchor": {"quote": "evidence"},
                                                      "kind": "note", "content": "See also"})
        share = (await http.post("/library/groups/lab/shares", json={
            "paper_id": paper["id"], "include_annotations": True})).json()
        group_notes = f"/library/groups/shares/{share['id']}/notes"
        public_copy = f"Original [p. 2](/library/shared/{share['id']}?group=lab&page=2)"
        assert [r["id"] for r in (await http.get("/library/notes?query=Orig")).json()["items"]] == [note["id"]]
        [annotation] = (await http.get("/library/notes?query=evidence")).json()["items"]
        assert annotation["kind"] == "annotation" and annotation["page"] == 2 and annotation["excerpt"] == "See also"
        assert (await http.get("/library/notes?limit=1")).json()["has_more"]
        assert (await http.get(f"/library/notes/{note['id']}/targets")).json()["items"][0]["id"] == share["id"]
        assert (await http.get("/library/notes?group_id=lab")).json()["items"][0]["annotations"] == 1
        assert (await http.get(group_notes)).json()["annotations"][0]["page"] == 2
        assert (await http.get(group_notes)).json()["notes"] == []
        publication = {"note_id": note["id"], "revision": 1}
        pid = (await http.post(group_notes, json=publication)).json()["id"]
        assert (await http.post(group_notes, json=publication)).json()["id"] == pid
        await http.patch(f"/library/notes/{note['id']}", json={"content": "Private revision", "revision": 1})
        assert (await http.post(group_notes, json=publication)).status_code == 409
        act(lab, "bob")
        assert (await http.get("/library/notes")).json()["items"] == []
        assert (await http.post(group_notes, json={"note_id": private["id"], "revision": 1})).status_code == 404
        [summary] = (await http.get(group_notes)).json()["notes"]
        assert summary["author"] == "Alice" and not summary["can_withdraw"]
        assert (await http.get(group_notes + "/" + pid)).json() == {"content": public_copy}
        assert (await http.delete(group_notes + "/" + pid)).status_code == 403
        act(lab, "carol")
        for url in ["/library/notes?group_id=lab", group_notes, group_notes + "/" + pid]:
            assert (await http.get(url)).status_code == 404
        act(lab, "alice")
        assert (await http.delete(f"/library/notes/{note['id']}")).status_code == 200
        assert (await http.get(group_notes + "/" + pid)).json()["content"] == public_copy
        act(lab, "root", "admin")
        assert (await http.delete(group_notes + "/" + pid)).status_code == 200
        assert (await http.get(group_notes + "/" + pid)).status_code == 404


@pytest.mark.asyncio
async def test_whole_share_revocation_hides_notes(lab, monkeypatch):
    monkeypatch.setattr(library_note_overview, "get_db", lab.db)
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        note = (await http.post(f"/library/papers/{paper['id']}/notes",
                                json={"content": f"Public [p. 1](/library/papers/{paper['id']}?page=1)"})).json()
        share = (await http.post("/library/groups/lab/shares", json={"paper_id": paper["id"]})).json()
        base = f"/library/groups/shares/{share['id']}"
        pid = (await http.post(base + "/notes", json={"note_id": note["id"], "revision": 1})).json()["id"]
        act(lab, "root", "admin")
        new_pdf = await upload(http, content=b"%PDF-1.4\n% changed PDF\n%%EOF\n", filename="updated.pdf")
        assert (await http.put(base + "/version", json={"paper_id": new_pdf["id"]})).status_code == 200
        [older] = (await http.get(base + "/notes")).json()["notes"]
        assert older["older_version"]
        assert (await http.get(base + "/notes/" + pid)).json() == {"content": "Public p. 1"}
        assert (await http.delete(base)).status_code == 200
        act(lab, "bob")
        assert (await http.get("/library/notes?group_id=lab")).json()["items"] == []
        assert (await http.get(base + "/notes/" + pid)).status_code == 404


@pytest.mark.asyncio
async def test_withdrawal_and_removed_membership_are_scoped_to_one_group(lab, monkeypatch):
    monkeypatch.setattr(library_note_overview, "get_db", lab.db)
    with lab.db() as db:
        db.add(Group(id="writers", user_id="root", name="Writers", description="",
                     data={"library": {"enabled": True}}, permissions={}, created_at=1, updated_at=1))
        for member in ("root", "alice", "bob"):
            db.add(GroupMember(id=f"writers-{member}", group_id="writers", user_id=member, created_at=1, updated_at=1))
        db.add(LibraryGroupMember(id="writers-pi", group_id="writers", user_id="root", role="manager",
                                  profile={}, created_at=1, updated_at=1))
        db.commit()
    async with client(lab) as http:
        act(lab, "alice")
        paper = await parsed_paper(lab, http)
        private_url = f"/library/papers/{paper['id']}/notes"
        note = (await http.post(private_url, json={"title": "Measurement", "content": "Tolerance"})).json()
        links = {}
        for group in ("lab", "writers"):
            share = (await http.post(f"/library/groups/{group}/shares", json={"paper_id": paper["id"]})).json()
            notes_url = f"/library/groups/shares/{share['id']}/notes"
            result = await http.post(notes_url, json={"note_id": note["id"], "revision": note["revision"]})
            links[group] = f"{notes_url}/{result.json()['id']}"
        assert links["lab"].split("/")[-1] != links["writers"].split("/")[-1]
        wrong_share = links["writers"].rsplit("/", 1)[0] + "/" + links["lab"].rsplit("/", 1)[-1]
        assert (await http.get(wrong_share)).status_code == 404
        removed = await http.delete(links["lab"])
        assert removed.status_code == 200 and removed.json()["notes"] == [] and removed.json()["annotations"] == []
        assert (await http.get("/library/notes?group_id=lab")).json()["items"] == []
        assert (await http.get(links["writers"])).json() == {"content": "Tolerance"}
        assert (await http.get(private_url)).json()["items"][0]["id"] == note["id"]
        act(lab, "root", "admin")
        assert (await http.delete("/library/groups/writers/members/bob")).status_code == 200
        act(lab, "bob")
        for url in ("/library/notes?group_id=writers", links["writers"], links["writers"].rsplit("/", 1)[0]):
            assert (await http.get(url)).status_code == 404
        assert (await http.delete(links["writers"])).status_code == 404
