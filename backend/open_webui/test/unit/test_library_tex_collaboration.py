import asyncio
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pycrdt as Y
import pytest
from fastapi import HTTPException
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from open_webui.models.groups import Group, GroupMember
from open_webui.models.library import LibraryGroupMember, LibraryGroupSetting, LibrarySetting, WRITING_DICTIONARY_KEY
from open_webui.models.users import User
from open_webui.routers import library_tex_collaboration as collaboration, library_tex_tools, library_writing
from open_webui.test.unit.test_library_writing import INVITATIONS, act, lab, setup, writing  # noqa: F401
from open_webui.utils.library import writing_proofreading, writing_tools


def accept_invitation(client, project_id):
    items = client.get(INVITATIONS).json()["items"]
    invitation = next(item for item in items if item["project_id"] == project_id)
    assert client.post(f"{INVITATIONS}/{invitation['id']}/accept").is_success


@pytest.fixture
def project(writing, monkeypatch):
    async def authenticate(token, redis):
        if token in {"alice", "bob", "carol"}:
            return SimpleNamespace(id=token, role="user")

    monkeypatch.setattr(collaboration, "get_verified_user_by_token", authenticate)
    with TestClient(writing.app) as client:
        p = client.post("/library/tex/projects", json={"title": "Draft", "group_id": "lab"}).json()
        url = "/library/tex/projects/" + p["id"]
        assert client.put(url + "/members", json={"user_ids": ["bob"]}).is_success
        act(writing, "bob")
        accept_invitation(client, p["id"])
        act(writing, "alice")
        assert client.put(url + "/files", json={"path": "chapter.tex", "revision": 0, "content": "ab"}).is_success
        yield client, url


def open_doc(ws, token, *, proofreading=None):
    ws.send_json({"token": token})
    ready = ws.receive_json()
    assert ready["type"] == "ready"
    doc = Y.Doc({"source": Y.Text()})
    doc.apply_update(ws.receive_bytes())
    if ready["path"].endswith(".tex"):
        assert ws.receive_json() == {"type": "proofreading", "path": ready["path"],
                                     "revision": ready["revision"], "items": proofreading}
    return doc, ready


def insert(doc, index, value):
    state = doc.get_state()
    doc["source"].insert(index, value)
    return doc.get_update(state)


def test_collaborators_merge_save_and_revoke(project, monkeypatch):
    http, base = project
    later, now = [0], library_writing.time.time
    monkeypatch.setattr(library_writing.time, "time", lambda: now() + later[0])
    socket = base + "/collaboration?path=chapter.tex"
    with http.websocket_connect(socket) as alice, http.websocket_connect(socket) as bob:
        first, saved = open_doc(alice, "alice")
        second, joined = open_doc(bob, "bob")
        assert joined["epoch"] == saved["epoch"] and joined["content"] == "ab"
        alice.send_bytes(insert(first, 0, "甲"))
        bob.send_bytes(insert(second, 2, "乙"))
        first.apply_update(alice.receive_bytes())
        second.apply_update(bob.receive_bytes())
        assert str(first["source"]) == str(second["source"]) == "甲ab乙"
        alice.send_json({"type": "save", "requestId": "first", "revision": 1})
        result = alice.receive_json()
        assert result == bob.receive_json() and result["content"] == "甲ab乙" and result["revision"] == 2
        assert alice.receive_json() == bob.receive_json() == {"type": "proofreading", "path": "chapter.tex",
                                                               "revision": 2, "items": None}
        bob.send_json({"type": "save", "requestId": "late", "revision": 1})
        assert bob.receive_json()["revision"] == 2
        assert len(http.get(base + "/history?path=chapter.tex").json()["items"]) == 2
        change = http.get(base + "/changes", params={"limit": 1}).json()["items"][0]
        assert change["actors"] == [{"id": "alice", "name": "Alice"}, {"id": "bob", "name": "Bob"}]
        update = insert(first, 0, "one")
        alice.send_bytes(update)
        second.apply_update(bob.receive_bytes())
        bob.send_bytes(update)
        first.apply_update(alice.receive_bytes())
        # A later ten-minute bucket keeps this save's entry apart from the merged one before it.
        later[0] = 600
        bob.send_json({"type": "save", "requestId": "save-alices-edit"})
        assert alice.receive_json() == bob.receive_json()
        assert alice.receive_json() == bob.receive_json()
        change = http.get(base + "/changes", params={"limit": 1}).json()["items"][0]
        assert change["actors"] == [{"id": "alice", "name": "Alice"}]
        assert http.put(base + "/members", json={"user_ids": []}).is_success
        with pytest.raises(WebSocketDisconnect) as revoked:
            bob.receive_bytes()
        assert revoked.value.code == 4403
        alice.send_bytes(insert(first, 0, "new"))
        alice.send_json({"type": "save", "requestId": "second", "revision": 3})
        assert alice.receive_json()["revision"] == 4
    assert http.get(base + "/files?path=chapter.tex").json()["content"] == "newone甲ab乙"


def test_room_save_records_who_wrote_each_changed_line(project):
    room = collaboration.Room()
    room.doc = Y.Doc({"source": Y.Text("one\ntwo\nthree\nfour")})
    room.authorship = [(str(room.doc["source"]).encode(), None, None)]
    source, alice, bob = room.doc["source"], SimpleNamespace(id="alice"), SimpleNamespace(id="bob")

    def remove_three():
        start = str(source).index("three")
        del source[start:start + len("three\n")]

    collaboration._edit(room, alice, lambda: source.insert(len("one\ntw"), "X"))
    collaboration._edit(room, bob, lambda: source.insert(len(str(source)), "\nfive"))
    collaboration._edit(room, bob, remove_three)
    collaboration._edit(room, alice, lambda: source.insert(0, "zero\n"))
    assert str(source) == "zero\none\ntwXo\nfour\nfive"
    assert collaboration._line_authors(room.authorship) == {
        "before": [[1, 2, "alice"], [3, 4, "bob"]], "after": [[1, 3, "alice"], [4, 5, "bob"]]}

    http, base = project
    socket = base + "/collaboration?path=chapter.tex"
    with http.websocket_connect(socket) as first_socket, http.websocket_connect(socket) as second_socket:
        first, _ = open_doc(first_socket, "alice")
        second, _ = open_doc(second_socket, "bob")
        first_socket.send_bytes(insert(first, 0, "甲\n"))
        second.apply_update(second_socket.receive_bytes())
        second_socket.send_bytes(insert(second, len("甲\nab".encode()), "\n乙"))
        first.apply_update(first_socket.receive_bytes())
        first_socket.send_json({"type": "save", "requestId": "both", "revision": 1})
        assert first_socket.receive_json()["content"] == "甲\nab\n乙"
    change = http.get(base + "/changes", params={"limit": 1}).json()["items"][0]
    after = http.get(base + "/changes/" + change["id"]).json()["context"]["line_authors"]["after"]
    assert [next(user for first, last, user in after if first <= line <= last) for line in (1, 3)] == ["alice", "bob"]


def test_three_editors_resume_after_all_sockets_disconnect(project, writing):
    http, base = project
    project_id = base.rsplit("/", 1)[-1]
    with writing.db() as db:
        db.add(GroupMember(id="m-carol", group_id="lab", user_id="carol", created_at=1, updated_at=1))
        db.commit()
    assert http.put(base + "/members", json={"user_ids": ["bob", "carol"]}).is_success
    act(writing, "carol")
    accept_invitation(http, project_id)
    act(writing, "alice")
    endpoint = base + "/collaboration?path=chapter.tex"
    with ExitStack() as stack:
        peers = [stack.enter_context(http.websocket_connect(endpoint)) for _ in range(3)]
        sessions = [open_doc(peer, token) for peer, token in zip(peers, ("alice", "bob", "carol"))]
        for index, (peer, (doc, _)) in enumerate(zip(peers, sessions)):
            peer.send_bytes(insert(doc, index, str(index)))
        for peer, (doc, _) in zip(peers, sessions):
            for _ in range(2):
                doc.apply_update(peer.receive_bytes())
            assert str(doc["source"]) == "0a1b2"
        peers[0].send_json({"type": "save", "requestId": "all-three"})
        for peer in peers:
            assert peer.receive_json()["content"] == "0a1b2"
            assert peer.receive_json()["type"] == "proofreading"
    offline, original = sessions[2]
    update = insert(offline, 0, "offline ")
    with http.websocket_connect(endpoint) as reconnected:
        _, ready = open_doc(reconnected, "carol")
        assert ready["epoch"] == original["epoch"]
        reconnected.send_bytes(update)
        reconnected.send_json({"type": "save", "requestId": "catch-up"})
        assert reconnected.receive_json()["content"] == "offline 0a1b2"
        assert reconnected.receive_json()["type"] == "proofreading"
    assert http.get(base + "/files?path=chapter.tex").json()["content"] == "offline 0a1b2"


def test_two_editors_accept_the_same_correction_once(project):
    http, base = project
    path = "chapter.tex"
    assert http.put(base + "/files", json={"path": path, "revision": 1, "content": "😀ab"}).is_success
    socket = f"{base}/collaboration?path={path}"
    correction = {"type": "correct", "content": "😀ab", "start": 1, "end": 2, "replacement": "甲"}
    with http.websocket_connect(socket) as alice, http.websocket_connect(socket) as bob:
        first, initial = open_doc(alice, "alice")
        second, _ = open_doc(bob, "bob")
        alice.send_json({**correction, "requestId": "one"})
        bob.send_json({**correction, "requestId": "two"})
        for peer, doc in ((alice, first), (bob, second)):
            doc.apply_update(peer.receive_bytes())
            assert str(doc["source"]) == "😀甲b"
        saved = alice.receive_json()
        assert saved == bob.receive_json() and saved["content"] == "😀甲b"
        assert alice.receive_json()["type"] == bob.receive_json()["type"] == "proofreading"
        second_peer, request_id = (bob, "two") if saved["requestId"] == "one" else (alice, "one")
        acknowledged = second_peer.receive_json()
        assert acknowledged["requestId"] == request_id and acknowledged["revision"] == saved["revision"]
        assert http.get(base + "/files?path=chapter.tex").json()["revision"] == initial["revision"] + 1


def test_shared_proofreading_updates_both_collaborators_and_reconnects(project, writing, monkeypatch):
    http, base = project
    path = "chapter.tex"
    socket = f"{base}/collaboration?path={path}"
    lint = {"rule": "Example", "kind": "Grammar", "message": "Example message", "line": 1, "column": 1,
            "matched_text": "a", "span": {"char_start": 0, "char_end": 1}, "suggestions": ["A"]}

    async def delayed(*_):
        await asyncio.sleep(0.1)
        return {"items": [lint]}

    lint_runner = AsyncMock(side_effect=delayed)
    monkeypatch.setattr(library_tex_tools, "run_lint", lint_runner)
    endpoint = base + "/tools/lint"
    body = {"entry": path, "revisions": {path: 1}}
    params = {"path": path, "revision": 1}
    skip = {**params, "rule": lint["rule"], "span": lint["span"]}
    with http.websocket_connect(socket) as alice, http.websocket_connect(socket) as bob:
        doc, _ = open_doc(alice, "alice")
        open_doc(bob, "bob")
        with ThreadPoolExecutor(max_workers=2) as workers:
            requests = [workers.submit(http.post, endpoint, json=body) for _ in range(2)]
            assert [request.result().json() for request in requests] == [{"items": [lint]}] * 2
        lint_runner.assert_awaited_once_with("ab", path)
        assert alice.receive_json() == bob.receive_json() == {"type": "proofreading", **params, "items": [lint]}

        act(writing, "root", "admin")
        assert http.get(endpoint, params=params).json() == {"items": [lint]}
        assert http.post(endpoint + "/skip", json=skip).status_code == 403
        act(writing, "bob")
        assert http.post(endpoint + "/skip", json=skip).json() == {"items": []}
        assert alice.receive_json() == bob.receive_json() == {"type": "proofreading", **params, "items": []}
        assert http.post(endpoint, json=body).json() == {"items": []}
        assert lint_runner.await_count == 1

        with http.websocket_connect(socket) as reconnected:
            open_doc(reconnected, "bob", proofreading=[])
        alice.send_bytes(insert(doc, 0, "c"))
        bob.receive_bytes()
        alice.send_json({"type": "save", "requestId": "after-lint", "revision": 1})
        assert alice.receive_json() == bob.receive_json()
        assert alice.receive_json() == bob.receive_json() == {"type": "proofreading", "path": path,
                                                               "revision": 2, "items": None}
        assert http.post(endpoint + "/skip", json=skip).status_code == 409
        assert http.get(endpoint, params=params).status_code == 409
        assert http.get(endpoint, params={**params, "revision": 2}).json() == {"items": None}
        act(writing, "carol")
        assert http.get(endpoint, params={**params, "revision": 2}).status_code == 404


def test_correction_updates_the_room_only_after_the_source_is_saved(project, monkeypatch):
    http, base = project
    socket = base + "/collaboration?path=chapter.tex"
    save = library_writing.save_source_content

    def reject_save(*args, **kwargs):
        raise HTTPException(403, "You have read-only access to this project")

    with http.websocket_connect(socket) as alice, http.websocket_connect(socket) as bob:
        first, ready = open_doc(alice, "alice")
        second, _ = open_doc(bob, "bob")
        command = {"type": "correct", "requestId": "correct", "content": "ab", "replacement": "A", "start": 0, "end": 1}
        monkeypatch.setattr(library_writing, "save_source_content", reject_save)
        alice.send_json(command)
        assert alice.receive_json()["status"] == 403
        bob.send_json({"type": "save", "requestId": "current"})
        saved = bob.receive_json()
        assert (saved["revision"], saved["content"]) == (ready["revision"], "ab")

        monkeypatch.setattr(library_writing, "save_source_content", save)
        alice.send_json(command)
        first.apply_update(alice.receive_bytes())
        second.apply_update(bob.receive_bytes())
        assert str(first["source"]) == str(second["source"]) == "Ab"
        saved = alice.receive_json()
        assert saved == bob.receive_json() and saved["revision"] == ready["revision"] + 1
        assert http.get(base + "/files?path=chapter.tex").json()["content"] == "Ab"


def test_writing_tools_recheck_access_for_the_bound_conversation(project, writing, monkeypatch):
    http, base = project
    project_id = base.rsplit("/", 1)[-1]
    monkeypatch.setattr(writing_tools, "get_db", writing.db)
    session = SimpleNamespace(context_state={"writing": {"project_id": project_id}})
    app_request = SimpleNamespace(app=writing.app)
    path = "chapter.tex"
    socket = f"{base}/collaboration?path={path}"

    def call(name, user_id, **arguments):
        return http.portal.call(writing_tools.execute_writing_tool, app_request, name,
                                SimpleNamespace(id=user_id, role="user"), session, arguments)

    with http.websocket_connect(socket) as alice, http.websocket_connect(socket) as bob:
        first, _ = open_doc(alice, "alice")
        second, _ = open_doc(bob, "bob")
        alice.send_bytes(insert(first, 0, "Draft "))
        second.apply_update(bob.receive_bytes())
        assert call("writing_read", "bob", path=path)["content"] == "1\tDraft ab"
        assert call("writing_files", "bob")["editable"]
        result = call("writing_edit", "bob", path=path, old_text="ab", new_text="AB")
        assert result["revision"] == 2
        first.apply_update(alice.receive_bytes())
        second.apply_update(bob.receive_bytes())
        assert str(first["source"]) == str(second["source"]) == "Draft AB"
        assert alice.receive_json() == bob.receive_json()
        assert alice.receive_json() == bob.receive_json()

        assert http.put(base + "/members", json={"user_ids": ["bob"], "viewer_ids": ["bob"]}).is_success
        with pytest.raises(WebSocketDisconnect) as closed:
            bob.receive_json()
        assert closed.value.code == 4403
        alice.send_bytes(insert(first, 0, "Unsaved "))
        assert call("writing_read", "bob", path=path)["content"] == "1\tDraft AB"
        assert call("writing_files", "bob")["editable"] is False
        with pytest.raises(HTTPException) as denied:
            call("writing_edit", "bob", path=path, old_text="AB", new_text="EF")
        assert denied.value.status_code == 403
        with writing.db() as db:
            db.delete(db.get(GroupMember, "m-bob"))
            db.commit()
        for name, arguments in (
            ("writing_files", {}),
            ("writing_read", {"path": path}),
            ("writing_edit", {"path": path, "old_text": "AB", "new_text": "EF"}),
        ):
            with pytest.raises(HTTPException) as denied:
                call(name, "bob", **arguments)
            assert denied.value.status_code == 404


@pytest.mark.parametrize("filename", ["figures/result.png", "figures/renamed.jpg", "figures/result.pdf"])
def test_writing_tool_reads_project_images_and_preserves_viewer_access(project, writing, monkeypatch, filename):
    import base64
    from io import BytesIO
    from PIL import Image
    import pymupdf

    http, base = project
    monkeypatch.setattr(writing_tools, "get_db", writing.db)
    session = SimpleNamespace(context_state={"writing": {"project_id": base.rsplit("/", 1)[-1]}})
    user = SimpleNamespace(id="bob", role="user")
    request = SimpleNamespace(app=writing.app)
    raw = BytesIO()
    Image.new("RGB", (40, 30), "red").save(raw, "PNG")
    data = raw.getvalue()
    if filename.endswith(".pdf"):
        with pymupdf.open() as pdf:
            pdf.new_page(width=40, height=30).draw_rect((0, 0, 40, 30), color=(1, 0, 0), fill=(1, 0, 0))
            data = pdf.tobytes()
    assert http.put(base + "/figures", data={"path": filename, "revision": "0"},
                    files={"file": (filename, data)}).is_success
    assert http.put(base + "/members", json={"user_ids": ["bob"], "viewer_ids": ["bob"]}).is_success
    files = http.portal.call(writing_tools.execute_writing_tool, request, "writing_files", user, session, {})
    assert next(f for f in files["files"] if f["path"] == filename)["image"] is True
    result = http.portal.call(writing_tools.execute_writing_tool, request, "writing_read", user, session, {"path": filename})
    assert result["path"] == filename and "image_data" not in result
    [image] = http.portal.call(writing_tools.read_image_data, user, session, result)
    with Image.open(BytesIO(base64.b64decode(image["data"]))) as loaded:
        assert loaded.getpixel((loaded.width // 2, loaded.height // 2)) == (255, 0, 0)
    assert image["media_type"] == "image/png"
    with pytest.raises(HTTPException) as denied:
        http.portal.call(writing_tools.execute_writing_tool, request, "writing_edit", user, session,
                         {"path": "chapter.tex", "old_text": "ab", "new_text": "changed"})
    assert denied.value.status_code == 403
    assert http.delete(base + "/figures", params={"path": filename, "revision": 1}).is_success
    with pytest.raises(HTTPException) as removed:
        http.portal.call(writing_tools.read_image_data, user, session, result)
    assert removed.value.status_code == 404


def test_project_dictionary_persists_and_updates_other_open_files(project, writing, monkeypatch):
    http, base = project
    endpoint = base + "/tools/lint"
    words = ["Microrobotix", "OctoMag"]
    text = " ".join(words)
    findings = [
        {"rule": "SpellCheck", "kind": "Spelling", "matched_text": word,
         "span": {"char_start": text.index(word), "char_end": text.index(word) + len(word)}}
        for word in words
    ]
    grammar = {**findings[0], "kind": "Grammar", "rule": "Grammar"}
    lint = AsyncMock(return_value={"items": findings + [grammar]})
    monkeypatch.setattr(library_tex_tools, "run_lint", lint)

    def check(path, url=base):
        return http.post(url + "/tools/lint", json={"entry": path, "revisions": {path: 2}}).json()

    files = ["main.tex", "chapter.tex"]
    for path in files:
        assert http.put(base + "/files", json={"path": path, "revision": 1, "content": text}).is_success
        assert check(path) == {"items": findings + [grammar]}
    def add(item):
        return http.post(endpoint + "/dictionary", json={"path": files[0], "revision": 2,
                                                         "span": item["span"], "rule": item["rule"]})
    act(writing, "root", "admin")
    assert add(findings[0]).status_code == 403
    act(writing, "bob")
    assert add(grammar).status_code == 422
    with http.websocket_connect(base + "/collaboration?path=main.tex") as alice, \
         http.websocket_connect(base + "/collaboration?path=chapter.tex") as bob:
        open_doc(alice, "alice", proofreading=findings + [grammar])
        open_doc(bob, "bob", proofreading=findings + [grammar])
        assert add(findings[0]).json() == {"items": [findings[1], grammar]}
        for socket in (alice, bob):
            assert socket.receive_json()["items"] == [findings[1], grammar]
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert all(response.is_success for response in workers.map(add, findings))
    assert http.get(base + "/tools/dictionaries/project").json()["words"] == words
    assert check("chapter.tex") == {"items": [grammar]}
    assert lint.await_count == 2
    act(writing, "alice")
    other = http.post("/library/tex/projects", json={"title": "Separate dictionary"}).json()["id"]
    other = "/library/tex/projects/" + other
    assert http.put(other + "/files", json={"path": "main.tex", "revision": 1, "content": text}).is_success
    assert check("main.tex", other) == {"items": findings + [grammar]}
    assert http.put(base + "/files", json={"path": "new.tex", "revision": 0, "content": text}).is_success
    assert http.post(endpoint, json={"entry": "new.tex", "revisions": {"new.tex": 1}}).json() == {"items": [grammar]}
    archive = http.get(base + "/source.zip")
    imported = http.post("/library/tex/projects/import", files={"file": ("Draft.zip", archive.content)})
    assert imported.is_success, imported.text
    copy = "/library/tex/projects/" + imported.json()["id"]
    assert http.post(copy + "/tools/lint", json={"entry": "main.tex", "revisions": {"main.tex": 1}}).json() == {"items": [grammar]}


def test_project_dictionary_permissions_legacy_settings_and_parallel_updates(project, writing):
    http, base = project
    endpoint = base + "/tools/dictionaries/"
    dictionary = endpoint + "project"
    personal_settings = {WRITING_DICTIONARY_KEY: ["servo"], "glossary": {"sensor": "传感器"}}
    group_settings = {
        WRITING_DICTIONARY_KEY: ["turbine"],
        "glossaries": [{"id": "terms", "name": "Terms", "terms": {"sensor": "传感器"}}],
        "guide_vocabulary": ["机器人"],
    }
    with writing.db() as db:
        db.add(LibrarySetting(user_id="alice", data=personal_settings, updated_at=1))
        db.add(LibraryGroupSetting(group_id="lab", data=group_settings, updated_at=1))
        db.commit()

    assert http.get(dictionary).json() == {"words": [], "editable": True}
    assert http.post(dictionary, json={"word": "two words"}).status_code == 422
    for scope in ("group", "personal", "translation"):
        assert http.get(endpoint + scope).status_code == 404
        assert http.post(endpoint + scope, json={"word": "gyro"}).status_code == 404
        assert http.request("DELETE", endpoint + scope, json={"word": "gyro"}).status_code == 404
    act(writing, "carol")
    assert http.get(dictionary).status_code == 404
    assert http.post(dictionary, json={"word": "gyro"}).status_code == 404
    act(writing, "root", "admin")
    assert http.get(dictionary).json() == {"words": [], "editable": False}
    assert http.post(dictionary, json={"word": "gyro"}).status_code == 403

    act(writing, "alice")
    words = {"gimbal", "gyroscope"}
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = workers.map(lambda word: http.post(dictionary, json={"word": word}), words)
        assert all(response.is_success for response in responses)
    assert set(http.get(dictionary).json()["words"]) == words
    act(writing, "bob")
    assert set(http.post(dictionary, json={"word": "GIMBAL"}).json()["words"]) == words
    assert http.request("DELETE", dictionary, json={"word": "GIMBAL"}).json() == {"words": ["gyroscope"], "editable": True}
    act(writing, "alice")
    assert http.get(dictionary).json() == {"words": ["gyroscope"], "editable": True}
    with writing.db() as db:
        assert db.get(LibrarySetting, "alice").data == personal_settings
        assert db.get(LibraryGroupSetting, "lab").data == group_settings


def test_project_dictionary_spelling_updates_all_collaborators_in_the_same_project(project, writing, monkeypatch):
    http, base = project
    other_id = http.post("/library/tex/projects", json={"title": "Another draft", "group_id": "lab"}).json()["id"]
    other = "/library/tex/projects/" + other_id
    assert http.put(other + "/members", json={"user_ids": ["bob"]}).is_success
    act(writing, "bob")
    accept_invitation(http, other_id)
    act(writing, "alice")
    lint = {"rule": "SpellCheck", "kind": "Spelling", "matched_text": "gimbal", "span": {"char_start": 0, "char_end": 6}}
    grammar = {**lint, "rule": "Grammar", "kind": "Grammar"}
    runner = AsyncMock(return_value={"items": [lint, grammar]})
    monkeypatch.setattr(library_tex_tools, "run_lint", runner)
    for url in (base, other):
        assert http.put(url + "/files", json={"path": "main.tex", "revision": 1, "content": "gimbal"}).is_success
        form = {"entry": "main.tex", "revisions": {"main.tex": 2}}
        assert http.post(url + "/tools/lint", json=form).json() == {"items": [lint, grammar]}

    params = {"path": "main.tex", "revision": 2}
    first_socket = base + "/collaboration?path=main.tex"
    second_socket = other + "/collaboration?path=main.tex"
    dictionary = base + "/tools/dictionaries/project"
    other_dictionary = other + "/tools/dictionaries/project"
    with http.websocket_connect(first_socket) as alice, http.websocket_connect(first_socket) as bob, \
         http.websocket_connect(second_socket) as alice_other:
        open_doc(alice, "alice", proofreading=[lint, grammar])
        open_doc(bob, "bob", proofreading=[lint, grammar])
        open_doc(alice_other, "alice", proofreading=[lint, grammar])
        assert http.post(dictionary, json={"word": "Gimbal"}).json()["words"] == ["Gimbal"]
        assert alice.receive_json()["items"] == bob.receive_json()["items"] == [grammar]
        assert http.get(base + "/tools/lint", params=params).json()["items"] == [grammar]
        assert http.get(other + "/tools/lint", params=params).json()["items"] == [lint, grammar]
        assert http.get(other_dictionary).json()["words"] == []
        alice_other.send_json({"type": "save", "requestId": "separate-project"})
        assert alice_other.receive_json()["requestId"] == "separate-project"
        act(writing, "bob")
        assert http.get(dictionary).json()["words"] == ["Gimbal"]
        assert http.get(base + "/tools/lint", params=params).json()["items"] == [grammar]
        assert http.request("DELETE", dictionary, json={"word": "gimbal"}).json()["words"] == []
        assert alice.receive_json()["items"] == bob.receive_json()["items"] == [lint, grammar]
        alice_other.send_json({"type": "save", "requestId": "separate-project-after-delete"})
        assert alice_other.receive_json()["requestId"] == "separate-project-after-delete"
    assert runner.await_count == 2
    assert writing_proofreading.read(other_id, "main.tex", 2) == [lint, grammar]


def test_disk_restore_invalidates_session_and_protects_saved_source(project):
    http, base = project
    socket = base + "/collaboration?path=chapter.tex"
    with http.websocket_connect(socket) as alice:
        doc, joined = open_doc(alice, "alice")
        assert http.put(base + "/files", json={"path": "chapter.tex", "revision": 1, "content": "restored"}).is_success
        alice.send_bytes(insert(doc, 0, "old"))
        with pytest.raises(WebSocketDisconnect) as stale:
            alice.receive_json()
        assert stale.value.code == 4409
    with http.websocket_connect(socket) as ws:
        doc, ready = open_doc(ws, "alice")
        assert ready["epoch"] != joined["epoch"] and str(doc["source"]) == "restored"
    for token, expected in (("unknown", 4401), ("carol", 4404)):
        with http.websocket_connect(socket) as ws:
            ws.send_json({"token": token})
            with pytest.raises(WebSocketDisconnect) as denied:
                ws.receive_json()
            assert denied.value.code == expected


def test_restoring_history_rebuilds_open_room_without_saving_stale_edits(project, monkeypatch):
    http, base = project
    socket = base + "/collaboration?path=chapter.tex"
    monkeypatch.setattr(collaboration, "PRESENCE_ACCESS_INTERVAL", .2)
    assert http.put(base + "/files", json={"path": "chapter.tex", "revision": 1, "content": "abc"}).is_success
    with http.websocket_connect(socket) as bob:
        doc, joined = open_doc(bob, "bob")
        bob.send_bytes(insert(doc, 0, "unsaved "))
        restored = http.post(base + "/history/1/restore", json={"path": "chapter.tex", "revision": 2})
        assert restored.is_success, restored.text
        with pytest.raises(WebSocketDisconnect) as stale:
            bob.receive_json()
        assert stale.value.code == 4409
    current = http.get(base + "/files?path=chapter.tex").json()
    assert (current["content"], current["revision"]) == ("ab", 3)
    with http.websocket_connect(socket) as bob:
        doc, ready = open_doc(bob, "bob")
        assert ready["epoch"] != joined["epoch"] and ready["revision"] == 3 and str(doc["source"]) == "ab"


def test_renaming_source_invalidates_the_old_room(project):
    http, base = project
    socket = base + "/collaboration?path=chapter.tex"
    with http.websocket_connect(socket) as alice, http.websocket_connect(socket) as bob:
        doc, ready = open_doc(alice, "alice")
        open_doc(bob, "bob")
        alice.send_bytes(insert(doc, 0, "unsaved"))
        bob.receive_bytes()
        moved = http.patch(base + "/files", json={"path": "chapter.tex", "new_path": "renamed.tex",
                                                 "revisions": {"chapter.tex": ready["revision"]}})
        assert moved.is_success, moved.text
        alice.send_json({"type": "save", "requestId": "stale"})
        with pytest.raises(WebSocketDisconnect) as stale:
            alice.receive_json()
        assert stale.value.code == 4409
    assert http.get(base + "/files?path=chapter.tex").status_code == 404
    with http.websocket_connect(base + "/collaboration?path=renamed.tex") as alice:
        doc, renamed = open_doc(alice, "alice")
        assert renamed["revision"] == ready["revision"] and str(doc["source"]) == "ab"


def test_project_presence_switches_files_and_removes_disconnected_peers(project, writing, monkeypatch):
    http, base = project
    socket = base + "/presence"
    monkeypatch.setattr(collaboration, "PRESENCE_ACCESS_INTERVAL", .5)

    def peers(ws):
        response = ws.receive_json()
        assert response["type"] == "presence"
        return {item["id"]: item for item in response["peers"]}

    with http.websocket_connect(socket) as denied:
        denied.send_json({"token": "carol"})
        with pytest.raises(WebSocketDisconnect) as exc:
            denied.receive_json()
        assert exc.value.code == 4403

    with http.websocket_connect(socket) as alice:
        alice.send_json({"token": "alice"})
        assert peers(alice)["alice"]["name"] == "Alice"
        with http.websocket_connect(socket) as bob:
            bob.send_json({"token": "bob"})
            connected = peers(alice)
            assert peers(bob) == connected
            assert connected["alice"]["color"] != connected["bob"]["color"]
            for path in ("chapter.tex", "main.tex", "absent.tex"):
                position = {"path": path, "line": 1, "column": 2}
                bob.send_json({"type": "position", **position, "name": "forged"})
                updated = peers(alice)
                assert peers(bob) == updated
                assert updated["bob"]["position"] == (None if path == "absent.tex" else position)
                assert updated["bob"]["name"] == "Bob" and updated["bob"]["color"] == connected["bob"]["color"]
            bob.close()
            assert set(peers(alice)) == {"alice"}
        with http.websocket_connect(socket) as bob:
            bob.send_json({"token": "bob"})
            assert set(peers(alice)) == set(peers(bob)) == {"alice", "bob"}
            assert http.put(base + "/members", json={"user_ids": []}).is_success
            position = {"path": "main.tex", "line": 1, "column": 0}
            bob.send_json({"type": "position", **position})
            assert peers(alice)["bob"]["position"] == peers(bob)["bob"]["position"] == position
            with writing.db() as db:
                db.delete(db.get(GroupMember, "m-bob"))
                db.commit()
            with pytest.raises(WebSocketDisconnect) as exc:
                bob.receive_json()
            assert exc.value.code == 4403
            assert set(peers(alice)) == {"alice"}


def test_private_project_owner_is_online_and_outsiders_are_denied(project):
    http, _ = project
    draft = http.post("/library/tex/projects", json={"title": "Private Draft"})
    assert draft.is_success, draft.text
    base = "/library/tex/projects/" + draft.json()["id"]
    with http.websocket_connect(base + "/presence") as alice:
        alice.send_json({"token": "alice"})
        assert alice.receive_json() == {"type": "presence", "peers": [
            {"id": "alice", "name": "Alice", "color": 0, "position": None},
        ]}
        with http.websocket_connect(base + "/presence") as bob:
            bob.send_json({"token": "bob"})
            with pytest.raises(WebSocketDisconnect) as exc:
                bob.receive_json()
            assert exc.value.code == 4403
        assert http.delete(base).is_success
        with pytest.raises(WebSocketDisconnect) as exc:
            alice.receive_json()
        assert exc.value.code == 4403


def test_presence_reserves_owner_color_and_cycles_through_member_colors(project, writing, monkeypatch):
    http, base = project
    members = [f"viewer-{index}" for index in range(15)]
    with writing.db() as db:
        for member in members:
            db.add(User(id=member, name=member, email=f"{member}@lab.test", role="user",
                        profile_image_url="", created_at=1, updated_at=1, last_active_at=1))
            db.add(GroupMember(id=f"m-{member}", group_id="lab", user_id=member, created_at=1, updated_at=1))
        db.commit()

    async def authenticate(token, redis):
        if token in ["alice", *members]:
            return SimpleNamespace(id=token, role="user")

    monkeypatch.setattr(collaboration, "get_verified_user_by_token", authenticate)
    with ExitStack() as sessions:
        def enter(user):
            ws = sessions.enter_context(http.websocket_connect(base + "/presence"))
            ws.send_json({"token": user})
            return {peer["id"]: peer["color"] for peer in ws.receive_json()["peers"]}

        assert enter(members[0]) == {members[0]: 1}
        assert enter(members[1]) == {members[0]: 1, members[1]: 2}
        assert enter("alice") == {members[0]: 1, members[1]: 2, "alice": 0}
        assert enter(members[0])[members[0]] == 1
        assert enter("alice")["alice"] == 0
        for member in members[2:]:
            colors = enter(member)
        assert [colors[member] for member in members] == [*range(1, 14), 1, 2]
        assert list(colors.values()).count(0) == 1


def test_account_invitee_can_edit_after_move_and_revocation_closes_idle_socket(project, writing, monkeypatch):
    http, _ = project
    project_id = http.post("/library/tex/projects", json={"title": "Shared personal"}).json()["id"]
    base = "/library/tex/projects/" + project_id
    assert http.put(base + "/sharing", json={"user_ids": ["bob"]}).is_success
    socket = base + "/collaboration?path=main.tex"
    with http.websocket_connect(socket) as bob:
        bob.send_json({"token": "bob"})
        with pytest.raises(WebSocketDisconnect) as denied:
            bob.receive_json()
        assert denied.value.code == 4404
    act(writing, "bob")
    accept_invitation(http, project_id)
    act(writing, "alice")
    with http.websocket_connect(socket) as bob:
        doc, ready = open_doc(bob, "bob")
        bob.send_bytes(insert(doc, 0, "% personal\n"))
        bob.send_json({"type": "save", "requestId": "before-move", "revision": ready["revision"]})
        assert bob.receive_json()["content"].startswith("% personal\n")
    assert http.patch(base + "/group", json={"group_id": "lab"}).is_success
    monkeypatch.setattr(collaboration, "PRESENCE_ACCESS_INTERVAL", 0.1)
    with http.websocket_connect(socket) as bob:
        doc, ready = open_doc(bob, "bob")
        bob.send_bytes(insert(doc, 0, "% moved\n"))
        bob.send_json({"type": "save", "requestId": "after-move", "revision": ready["revision"]})
        assert bob.receive_json()["content"].startswith("% moved\n% personal\n")
        assert bob.receive_json() == {"type": "proofreading", "path": "main.tex",
                                      "revision": ready["revision"] + 1, "items": None}
        assert http.put(base + "/sharing", json={"user_ids": []}).is_success
        with pytest.raises(WebSocketDisconnect) as revoked:
            bob.receive_json()
        assert revoked.value.code == 4403


def test_moving_a_shared_project_closes_connections_outside_the_destination_group(project, writing, monkeypatch):
    http, _ = project
    with writing.db() as db:
        db.add(Group(id="writing-target", user_id="root", name="Target", data={"library": {"enabled": True}}))
        for user_id in ("alice", "root"):
            db.add(GroupMember(id=f"target-{user_id}", user_id=user_id, group_id="writing-target",
                               created_at=10, updated_at=10))
        db.add(LibraryGroupMember(id="target-manager", user_id="root", group_id="writing-target", role="manager",
                                  profile={}, created_at=10, updated_at=10))
        db.commit()
    project_id = http.post("/library/tex/projects", json={"title": "Move shared project"}).json()["id"]
    base = "/library/tex/projects/" + project_id
    assert http.put(base + "/sharing", json={"user_ids": ["bob"]}).is_success
    act(writing, "bob")
    accept_invitation(http, project_id)
    act(writing, "alice")
    revalidate = AsyncMock(wraps=collaboration.revalidate_project)
    monkeypatch.setattr(collaboration, "revalidate_project", revalidate)

    with ExitStack() as sessions:
        source = base + "/collaboration?path=main.tex"
        alice = sessions.enter_context(http.websocket_connect(source))
        bob = sessions.enter_context(http.websocket_connect(source))
        alice_doc, ready = open_doc(alice, "alice")
        open_doc(bob, "bob")
        alice_presence = sessions.enter_context(http.websocket_connect(base + "/presence"))
        bob_presence = sessions.enter_context(http.websocket_connect(base + "/presence"))
        alice_presence.send_json({"token": "alice"})
        assert [peer["id"] for peer in alice_presence.receive_json()["peers"]] == ["alice"]
        bob_presence.send_json({"token": "bob"})
        assert alice_presence.receive_json() == bob_presence.receive_json()

        assert http.patch(base + "/group", json={"group_id": "writing-target"}).is_success
        revalidate.assert_awaited_once_with(project_id)
        for ws in (bob, bob_presence):
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4403
        assert [peer["id"] for peer in alice_presence.receive_json()["peers"]] == ["alice"]
        alice.send_bytes(insert(alice_doc, 0, "% moved\n"))
        alice.send_json({"type": "save", "requestId": "moved"})
        saved = alice.receive_json()
        assert saved["revision"] == ready["revision"] + 1 and saved["content"].startswith("% moved\n")
