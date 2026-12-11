import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from open_webui.models import chats as chat_models
from open_webui.models.agents import AgentSession
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.models.files import File
from open_webui.models.folders import Folder
from open_webui.routers import dsh_web

INVOICES_ROOT = "/home/user/workspace/.folders/invoices"


@pytest.fixture
def database():
    engine = create_engine("sqlite://")
    Chat.__table__.create(engine)
    File.__table__.create(engine)
    ChatFile.__table__.create(engine)
    AgentSession.__table__.create(engine)
    Folder.__table__.create(engine)
    with Session(engine) as session:
        session.add(Folder(id="invoices", user_id="owner", name="Invoices",
            meta={"workspace_root": INVOICES_ROOT}, created_at=1, updated_at=1))
        session.add(Chat(
            id="source", user_id="owner", title="Invoice total",
            chat={"wangh_surface": "dsh", "params": {"temperature": 0.3}},
            folder_id="invoices", project_id=7,
            created_at=1, updated_at=1,
        ))
        session.add(AgentSession(
            id="parent", user_id="owner", chat_id="source",
            harness_session_id="session-parent", model_id="model-alias",
            protocol="openai-responses", project_id=7,
            status="running", current_run_id="old-run",
            context_state={
                "workspace_root": "/workspace/invoices",
                "agent_preset": "standard", "workspace_folder_id": "invoices",
                "harness": {"worker_url": "http://worker-a", "run_token": "not-inherited"},
            },
            created_at=1, updated_at=1,
        ))
        session.commit()
        yield session
    engine.dispose()


def fork(database, **overrides):
    return Chats.insert_dsh_fork(**{
        "user_id": "owner", "source_chat_id": "source",
        "harness_session_id": "session-child", "harness_worker_url": "http://worker-a",
        "workspace_root": "/workspace/invoices", "db": database,
        **overrides,
    })


def test_archive_all_moves_chats_out_of_folders_so_folder_delete_keeps_them(database, monkeypatch):
    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    assert Chats.archive_all_chats_by_user_id("owner", db=database) is True
    database.expire_all()
    chat = database.get(Chat, "source")
    assert (chat.archived, chat.folder_id) == (True, None)
    assert database.query(Chat.id).filter_by(user_id="owner", folder_id="invoices").all() == []
    # The session leaves the folder too; a stale folder id would keep the
    # archived chat running in, and deleting "its" files from, the shared root.
    state = database.get(AgentSession, "parent").context_state
    assert state["workspace_folder_selected"] is True and "workspace_folder_id" not in state
    assert state["workspace_roots"] == [INVOICES_ROOT]
    assert state["agent_preset"] == "standard"


def test_folder_release_never_leaves_a_stale_session_folder(database, monkeypatch):
    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    parent = database.get(AgentSession, "parent")
    # Chat.folder_id is authoritative; an older session may name another folder.
    parent.context_state = {**parent.context_state, "workspace_folder_id": "elsewhere"}
    database.commit()
    assert Chats.move_chats_by_user_id_and_folder_id(
        "owner", "invoices", None, db=database, released_root=INVOICES_ROOT)
    database.expire_all()
    state = database.get(AgentSession, "parent").context_state
    assert database.get(Chat, "source").folder_id is None
    assert "workspace_folder_id" not in state and state["workspace_roots"] == [INVOICES_ROOT]


def test_deleting_a_subfolder_runs_its_chats_in_the_parent_folder(database, monkeypatch):
    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    assert Chats.move_chats_by_user_id_and_folder_id(
        "owner", "invoices", "finance", db=database, released_root=INVOICES_ROOT)
    database.expire_all()
    state = database.get(AgentSession, "parent").context_state
    assert database.get(Chat, "source").folder_id == "finance"
    assert state["workspace_folder_id"] == "finance" and state["workspace_folder_selected"] is True
    assert state["workspace_roots"] == [INVOICES_ROOT]


@pytest.mark.parametrize("archived", [False, True])
def test_archive_toggle_releases_the_folder_binding_once(database, monkeypatch, archived):
    from open_webui.utils.agent_workspace import conversation_execution_root, conversation_workspace_path

    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    if archived:
        # Already archived chats have no folder; unarchiving changes nothing else.
        database.get(Chat, "source").folder_id = None
        database.get(Chat, "source").archived = True
        database.commit()
    version = database.get(AgentSession, "parent").context_version
    toggled = Chats.toggle_chat_archive_by_id("source", db=database)
    assert (toggled.archived, toggled.folder_id) == (not archived, None)
    database.expire_all()
    session = database.get(AgentSession, "parent")
    if archived:
        assert session.context_version == version
        assert session.context_state["workspace_folder_id"] == "invoices"
        return
    assert session.context_version == version + 1
    assert "workspace_folder_id" not in session.context_state
    assert conversation_execution_root(7, "owner", "source", session.context_state) == (
        conversation_workspace_path(None, "owner", "source"))
    assert Chats.toggle_chat_archive_by_id("missing", db=database) is None


def test_fork_persists_independent_chat_with_source_workspace_and_worker(database):
    result = fork(database)
    child = database.query(AgentSession).filter_by(chat_id=result.id).one()
    assert result.id == "session-child"
    assert result.title == result.chat["title"] == "Invoice total - (1)"
    assert result.folder_id == "invoices"
    assert result.meta == {"fork_source_chat_id": "source"}
    assert result.chat["history"] == {"messages": {}, "currentId": None}
    assert child.harness_session_id == result.id
    assert child.model_id == "model-alias"
    assert child.protocol == "openai-responses"
    assert child.context_state["workspace_root"] == "/workspace/invoices"
    assert child.context_state["harness"] == {"worker_url": "http://worker-a"}
    assert child.current_run_id is None
    assert child.status == "idle"
    assert database.get(AgentSession, "parent").current_run_id == "old-run"
    assert fork(database).id == result.id
    assert database.query(Chat).count() == 2


def test_branch_titles_increment_across_repeated_and_nested_forks(database):
    first = fork(database)
    second = fork(database, harness_session_id="session-second")
    nested = fork(database, source_chat_id=first.id, harness_session_id="session-nested")
    assert [first.title, second.title, nested.title] == [
        "Invoice total - (1)", "Invoice total - (2)", "Invoice total - (3)",
    ]
    assert fork(database).title == first.title


@pytest.mark.parametrize("context_key,scope,link", [
    ("library", {"paper_ids": ["paper-a"]}, {"paper_id": "paper-a"}),
    ("writing", {"project_id": "writing-a"}, {"project_id": "writing-a"}),
])
def test_library_chat_fork_keeps_its_scope(database, context_key, scope, link):
    parent = database.get(AgentSession, "parent")
    parent.context_state = {**parent.context_state, context_key: scope}
    database.get(Chat, "source").meta = {"library": link}
    database.commit()
    result = fork(database)
    child = database.query(AgentSession).filter_by(chat_id=result.id).one()
    assert result.meta["library"] == link
    assert child.context_state[context_key] == scope
    assert child.context_state[context_key] is not parent.context_state[context_key]


def test_opening_old_writing_branch_restores_missing_project_context_once(database, monkeypatch):
    from open_webui.models.agents import Agents
    from open_webui.utils.library import writing_tools

    database.get(Chat, "source").meta = {"library": {"project_id": "writing-a"}}
    database.commit()
    branch = fork(database)
    get_session = Agents.get_session_by_chat
    update_context = Agents.update_context
    monkeypatch.setattr(Agents, "get_session_by_chat", lambda chat_id, user_id: get_session(chat_id, user_id, db=database))
    monkeypatch.setattr(Agents, "update_context", lambda *args, **kwargs: update_context(*args, **kwargs, db=database))
    monkeypatch.setattr(writing_tools, "get_db", lambda: nullcontext(database))
    monkeypatch.setattr(dsh_web, "ENABLE_LIBRARY", True)
    user = SimpleNamespace(id="owner")
    context = dsh_web._resolve_chat_context(user, branch.id, metadata=branch)
    assert context.session.context_state["writing"] == {"project_id": "writing-a"}
    assert context.session.context_version == 1
    reopened = dsh_web._resolve_chat_context(user, branch.id, metadata=branch)
    assert reopened.session.context_version == 1


def test_fork_rejects_other_user_without_publishing_a_chat(database):
    with pytest.raises(ValueError, match="source is unavailable"):
        fork(database, user_id="other")
    assert database.get(Chat, "session-child") is None


def test_fork_chat_and_session_commit_together(database):
    def refuse_child(_mapper, _connection, item):
        if item.chat_id == "session-child":
            raise RuntimeError("binding failed")

    event.listen(AgentSession, "before_insert", refuse_child)
    try:
        with pytest.raises(RuntimeError, match="binding failed"):
            fork(database)
    finally:
        event.remove(AgentSession, "before_insert", refuse_child)
        database.rollback()
    assert database.get(Chat, "session-child") is None
    assert database.query(AgentSession).count() == 1


def test_proxy_surfaces_branch_persistence_failure(monkeypatch):
    save = Mock(side_effect=RuntimeError("database unavailable"))
    monkeypatch.setattr(Chats, "insert_dsh_fork", save)
    context = dsh_web.DshChatContext(
        chat_id="source", chat={},
        session={"harness_session_id": "parent", "user_id": "owner", "context_state": {"workspace_root": "/home/user/workspace/invoices"}},
    )
    target = dsh_web.DshProxyTarget("http://worker-a/agent", {}, {}, "shared-dsh", "default", False)
    response = dsh_web._persist_forked_chat(
        json.dumps({"rpcId": "fork-1", "result": {"ok": True, "value": {"sessionId": "child"}}}).encode(),
        context, SimpleNamespace(id="owner"), target,
    )
    assert response is not None
    assert json.loads(response.body)["result"]["ok"] is False
    assert save.call_args.kwargs["harness_worker_url"] == "http://worker-a"


@pytest.fixture
def edit_route(monkeypatch):
    context = dsh_web.DshChatContext(
        chat_id="source", chat={},
        session={"user_id": "owner", "harness_session_id": "parent"},
    )
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web.Agents, "get_session_by_harness_id", Mock(
        return_value=SimpleNamespace(current_run_id="run-a"),
    ))
    active = Mock(return_value=None)
    monkeypatch.setattr(dsh_web.Agents, "get_run", active)
    monkeypatch.setattr(dsh_web.Agents, "get_event_by_dedupe_key", Mock(return_value=None))
    monkeypatch.setattr(dsh_web.Agents, "current_turn_has_ended", Mock(return_value=False))
    handoff = AsyncMock(return_value=dsh_web._rpc_ok("edit-request", {"accepted": True}))
    monkeypatch.setattr(dsh_web, "_handoff_scoped_prompt", handoff)
    return context, active, handoff


@pytest.mark.asyncio
async def test_edit_returns_the_same_chat_with_its_admitted_native_history(edit_route, monkeypatch):
    context, _active, handoff = edit_route
    updated = dsh_web.DshChatContext(
        chat_id="source", chat={}, session={"user_id": "owner", "harness_session_id": "edited"},
    )
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=updated))
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda user, value: {
        "chatId": value.chat_id, "sessionId": value.harness_session_id,
    })
    remember = Mock()
    monkeypatch.setattr(dsh_web, "_remember_dsh_session", remember)
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request",
        content=[{"type": "text", "text": "Edited"}], clientTimeZone="Asia/Shanghai",
    )
    result = await dsh_web.edit_dsh_chat_message(SimpleNamespace(), "source", form, SimpleNamespace(id="owner"))
    assert result["workspace"] == {"chatId": "source", "sessionId": "edited"}
    assert handoff.call_args.kwargs == {"edit_before_seq": 3}
    assert handoff.call_args.args[3]["payload"]["clientTimeZone"] == "Asia/Shanghai"
    remember.assert_called_once_with(context, "edited")


@pytest.mark.asyncio
async def test_edit_admission_carries_the_submit_time_model_choice(edit_route):
    _context, _active, handoff = edit_route
    handoff.return_value = dsh_web._rpc_error("edit-request", code="internal", message="Worker unavailable", details={})
    selection = {"provider": "OpenAI", "model": "current-model", "reasoningEffort": "high"}
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request",
        content=[{"type": "text", "text": "Edited"}], selection=selection,
    )
    await dsh_web.edit_dsh_chat_message(SimpleNamespace(), "source", form, SimpleNamespace(id="owner"))
    assert handoff.call_args.kwargs == {"edit_before_seq": 3, "edit_selection": selection}


@pytest.mark.asyncio
async def test_edit_admission_carries_submit_time_tool_and_skill_choices(edit_route, monkeypatch):
    _context, _active, handoff = edit_route
    updated = dsh_web.DshChatContext(
        chat_id="source", chat={}, session={"user_id": "owner", "harness_session_id": "edited"},
    )
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=updated))
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", lambda _user, value: {
        "chatId": value.chat_id, "sessionId": value.harness_session_id,
    })
    monkeypatch.setattr(dsh_web, "_remember_dsh_session", Mock())
    selection = {"tools": ["read", "web_search"], "subagentsEnabled": False}
    skills = {"skills": []}
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request",
        content=[{"type": "text", "text": "Edited"}],
        enabledTools=selection, enabledSkills=skills,
    )
    await dsh_web.edit_dsh_chat_message(SimpleNamespace(), "source", form, SimpleNamespace(id="owner"))
    assert handoff.call_args.kwargs == {
        "edit_before_seq": 3,
        "edit_capabilities": {"enabledTools": selection, "enabledSkills": skills},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", [False, True])
async def test_edit_refuses_running_or_stale_messages_before_handoff(edit_route, stale):
    _context, active, handoff = edit_route
    active.return_value = SimpleNamespace(id="run-a", status="running", cancel_requested=False)
    form = dsh_web.DshMessageEdit(
        sessionId="old" if stale else "parent", beforeSeq=0,
        requestId="edit-request", content=[{"type": "text", "text": "Edited"}],
    )
    result = await dsh_web.edit_dsh_chat_message(SimpleNamespace(), "source", form, SimpleNamespace(id="owner"))
    assert json.loads(result.body)["result"]["error"]["code"] == ("session-not-found" if stale else "agent-busy")
    handoff.assert_not_awaited()


@pytest.mark.asyncio
async def test_edit_keeps_the_current_binding_when_admission_fails(edit_route, monkeypatch):
    _context, _active, handoff = edit_route
    handoff.return_value = dsh_web._rpc_error("edit-request", code="internal", message="Worker unavailable", details={})
    refresh = Mock()
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", refresh)
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=0, requestId="edit-request", content=[{"type": "text", "text": "Edited"}],
    )
    result = await dsh_web.edit_dsh_chat_message(SimpleNamespace(), "source", form, SimpleNamespace(id="owner"))
    assert result is handoff.return_value
    refresh.assert_not_called()


@pytest.mark.asyncio
async def test_edit_routes_retained_file_cards_into_the_same_chat(edit_route, monkeypatch):
    context, _active, handoff = edit_route
    ref = {"attachmentId": "sha256:" + "a" * 64, "name": "paste.txt", "bytes": 33_000}
    retained = {"wangh-edit:0:file-a": {"file_id": "file-a", "attachment": ref}}
    content = [{"type": "file", "receiptId": "wangh-edit:0:file-a"}, {"type": "text", "text": "Edited"}]
    resolve = AsyncMock(return_value=(content, retained))
    monkeypatch.setattr(dsh_web, "_retained_edit_content", resolve)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=context))
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", Mock(return_value={"chatId": "source"}))
    monkeypatch.setattr(dsh_web, "_remember_dsh_session", Mock())
    form = dsh_web.DshMessageEdit(sessionId="parent", beforeSeq=3, requestId="edit-request",
                                  content=[{"type": "file", "attachment": ref}, {"type": "text", "text": "Edited"}])
    result = await dsh_web.edit_dsh_chat_message(SimpleNamespace(), "source", form, SimpleNamespace(id="owner"))
    assert result["workspace"]["chatId"] == "source"
    assert handoff.call_args.kwargs == {"edit_before_seq": 3, "retained_files": retained}
    assert handoff.call_args.args[3]["payload"]["content"] == content


@pytest.mark.asyncio
async def test_edit_waits_for_stop_cleanup_then_resends_in_the_same_chat(edit_route, monkeypatch):
    context, active, handoff = edit_route
    active.side_effect = [
        SimpleNamespace(id="run-a", status="cancelling", cancel_requested=True),
        SimpleNamespace(id="run-a", status="cancelled", cancel_requested=True),
    ]
    wait = AsyncMock()
    monkeypatch.setattr(dsh_web, "wait_for_agent_event", wait)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=context))
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", Mock(return_value={"chatId": "source"}))
    monkeypatch.setattr(dsh_web, "_remember_dsh_session", Mock())
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request",
        content=[{"type": "text", "text": "Edited after stop"}],
    )
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    result = await dsh_web.edit_dsh_chat_message(request, "source", form, SimpleNamespace(id="owner"))
    assert result["workspace"]["chatId"] == "source"
    wait.assert_awaited_once_with("run-a", timeout=0.25)
    handoff.assert_awaited_once()
    assert handoff.call_args.kwargs == {"edit_before_seq": 3}
    assert active.call_args.kwargs == {"user_id": "owner"}


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [False, True])
async def test_disconnected_edit_does_not_resend_during_cleanup(edit_route, monkeypatch, cancelled):
    _context, active, handoff = edit_route
    active.return_value = SimpleNamespace(id="run-a", status="cancelling" if cancelled else "running", cancel_requested=cancelled)
    monkeypatch.setattr(dsh_web.Agents, "current_turn_has_ended", Mock(return_value=True))
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request",
        content=[{"type": "text", "text": "Edited after stop"}],
    )
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=True))
    result = await dsh_web.edit_dsh_chat_message(request, "source", form, SimpleNamespace(id="owner"))
    assert result.status_code == 499
    handoff.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", [None, "response", "turn"])
async def test_edit_refreshes_completed_run_and_waits_only_for_terminal_evidence(
    edit_route, monkeypatch, evidence,
):
    context, active, handoff = edit_route
    running = SimpleNamespace(id="run-a", status="running", cancel_requested=False)
    completed = SimpleNamespace(id="run-a", status="completed", cancel_requested=False)
    active.side_effect = [running, *([running] if evidence else []), completed]
    receipt = Mock(return_value=SimpleNamespace(type="response.completed") if evidence == "response" else None)
    monkeypatch.setattr(dsh_web.Agents, "get_event_by_dedupe_key", receipt)
    ended = Mock(return_value=evidence == "turn")
    monkeypatch.setattr(dsh_web.Agents, "current_turn_has_ended", ended)
    wait = AsyncMock()
    monkeypatch.setattr(dsh_web, "wait_for_agent_event", wait)
    monkeypatch.setattr(dsh_web, "_resolve_chat_context", Mock(return_value=context))
    monkeypatch.setattr(dsh_web, "_workspace_binding_payload", Mock(return_value={"chatId": "source"}))
    monkeypatch.setattr(dsh_web, "_remember_dsh_session", Mock())
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request",
        content=[{"type": "text", "text": "Edited after completion"}],
    )
    result = await dsh_web.edit_dsh_chat_message(request, "source", form, SimpleNamespace(id="owner"))
    assert result["workspace"]["chatId"] == "source"
    receipt.assert_called_once_with("run-a", "response:completed", user_id="owner")
    assert wait.await_count == int(evidence is not None)
    if evidence == "turn":
        ended.assert_called_once_with("run-a", user_id="owner")
    handoff.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", ["response", "turn"])
async def test_edit_does_not_admit_while_ended_turn_run_is_still_active(edit_route, monkeypatch, evidence):
    _context, active, handoff = edit_route
    active.return_value = SimpleNamespace(id="run-a", status="running", cancel_requested=False)
    monkeypatch.setattr(dsh_web.Agents, "get_event_by_dedupe_key", Mock(
        return_value=SimpleNamespace(type="response.completed") if evidence == "response" else None,
    ))
    monkeypatch.setattr(dsh_web.Agents, "current_turn_has_ended", Mock(return_value=evidence == "turn"))
    clock = SimpleNamespace(time=Mock(side_effect=[0.0, 6.0]))
    monkeypatch.setattr(dsh_web.asyncio, "get_running_loop", Mock(return_value=clock))
    wait = AsyncMock()
    monkeypatch.setattr(dsh_web, "wait_for_agent_event", wait)
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    form = dsh_web.DshMessageEdit(
        sessionId="parent", beforeSeq=3, requestId="edit-request", content=[],
    )
    result = await dsh_web.edit_dsh_chat_message(request, "source", form, SimpleNamespace(id="owner"))
    assert json.loads(result.body)["result"]["error"]["code"] == "agent-busy"
    wait.assert_not_awaited()
    handoff.assert_not_awaited()


def _standalone_source(database):
    source = database.get(Chat, "source")
    source.folder_id, source.project_id = None, None
    parent = database.get(AgentSession, "parent")
    parent.project_id = None
    parent.context_state = {**parent.context_state, "workspace_root": "/workspace/.wangh/chats/parent",
        "workspace_folder_id": None, "workspace_roots": ["/workspace/.folders/old"]}
    database.commit()


def test_branch_of_standalone_chat_runs_in_its_own_directory(database):
    _standalone_source(database)
    child = fork(database, workspace_root="/workspace/.wangh/chats/parent", independent_workspace=True)
    state = database.query(AgentSession).filter_by(chat_id=child.id).one().context_state
    from open_webui.utils.agent_workspace import conversation_execution_root, conversation_workspace_path
    # The native cwd stays the parent's; execution moves to the branch's own root.
    assert state["workspace_root"] == "/workspace/.wangh/chats/parent"
    assert state["workspace_folder_selected"] is True
    assert state["workspace_private_root"] == conversation_workspace_path(None, "owner", child.id)
    assert "workspace_folder_id" not in state and "workspace_roots" not in state
    assert conversation_execution_root(None, "owner", child.id, state) == conversation_workspace_path(
        None, "owner", child.id)
    assert child.folder_id is None


def test_branch_in_folder_keeps_sharing_the_folder_even_if_asked_to_split(database):
    child = fork(database, independent_workspace=True)
    state = database.query(AgentSession).filter_by(chat_id=child.id).one().context_state
    assert child.folder_id == "invoices"
    assert state["workspace_folder_id"] == "invoices"
    assert state.get("workspace_folder_selected") is not True


def test_folder_branch_never_inherits_the_parent_private_directory(database):
    parent_root = "/home/user/workspace/.wangh/chats/parent"
    moves = [{"from": parent_root + "/a.md", "to": INVOICES_ROOT + "/a.md", "root": INVOICES_ROOT}]
    parent = database.query(AgentSession).filter_by(chat_id="source").one()
    parent.context_state = {**parent.context_state, "workspace_private_root": parent_root,
        "workspace_moves": moves}
    database.commit()
    child = fork(database)
    state = database.query(AgentSession).filter_by(chat_id=child.id).one().context_state
    # Before 0.9 the branch kept the parent's private root, so leaving the
    # folder later made both chats write into one directory.
    assert "workspace_private_root" not in state
    assert state["workspace_files_migrated"] is True
    # Links the parent's history held into its old directory still resolve.
    assert state["workspace_moves"] == moves
    assert child.folder_id == "invoices"


def _fork_body(child="child"):
    return json.dumps({"rpcId": "fork-1", "result": {"ok": True, "value": {"sessionId": child}}}).encode()


def _fork_context(folder_id=None, project_id=None, state=None):
    return dsh_web.DshChatContext(
        chat_id="source", chat={"folder_id": folder_id, "project_id": project_id},
        session={"harness_session_id": "source", "user_id": "owner",
            "context_state": state or {"workspace_root": "/home/user/workspace/.wangh/chats/source"}},
    )


def _request():
    from starlette.requests import Request
    return Request({"type": "http", "method": "POST", "path": "/fork", "headers": [],
        "query_string": b"", "scheme": "http", "server": ("test", 80)})


@pytest.mark.asyncio
@pytest.mark.parametrize("folder_id", [None, "invoices"])
async def test_sidebar_clone_uses_native_fork_and_keeps_workspace_rules(database, monkeypatch, folder_id):
    from starlette.responses import Response
    from open_webui.routers import chats as chat_routes
    from open_webui.utils.dsh_wire import remote_request
    from open_webui.utils.dsh_wire_compat import DSH_WIRE_HEADER, DSH_WIRE_VERSION

    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    source = database.get(Chat, "source")
    source.folder_id = folder_id
    source.project_id = None
    database.commit()
    context = dsh_web.DshChatContext(
        chat_id="source", chat=source, session=database.get(AgentSession, "parent")
    )
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))

    async def proxy(request, path, user, **kwargs):
        envelope = await request.json()
        assert path == "api/session/fork" and path[4:] == envelope["method"]
        assert envelope == remote_request("session.fork", {"sessionId": "session-parent"}, envelope["rpcId"])
        assert request.headers[DSH_WIRE_HEADER] == DSH_WIRE_VERSION
        assert kwargs["context"] is context and user.id == "owner"
        fork(database, independent_workspace=folder_id is None)
        return Response(_fork_body("session-child"), media_type="application/json")

    monkeypatch.setattr(dsh_web, "_proxy_http", proxy)
    result = await chat_routes.clone_chat_by_id(
        chat_routes.CloneForm(title="Clone of Invoice total"), "source", _request(),
        SimpleNamespace(id="owner"), database,
    )
    assert result.id == "session-child" and result.folder_id == folder_id
    assert result.title == "Clone of Invoice total"
    assert result.chat["wangh_surface"] == "dsh"
    assert result.chat["history"] == {"messages": {}, "currentId": None}
    child = database.query(AgentSession).filter_by(chat_id=result.id).one()
    assert ("workspace_private_root" in child.context_state) is (folder_id is None)


@pytest.mark.asyncio
@pytest.mark.parametrize("code,status_code", [("session/fork-unavailable", 409), ("internal", 502)])
async def test_sidebar_clone_reports_native_or_file_copy_failure(database, monkeypatch, code, status_code):
    from fastapi import HTTPException
    from open_webui.routers import chats as chat_routes

    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    database.get(Chat, "source").project_id = None
    database.commit()
    context = SimpleNamespace(harness_session_id="session-parent")
    monkeypatch.setattr(dsh_web, "_resolve_scoped_surface_context", AsyncMock(return_value=context))
    monkeypatch.setattr(dsh_web, "_proxy_http", AsyncMock(return_value=dsh_web._rpc_error(
        "fork", code=code, message="Cannot copy source files", details={})))
    with pytest.raises(HTTPException) as error:
        await chat_routes.clone_chat_by_id(
            chat_routes.CloneForm(), "source", _request(), SimpleNamespace(id="owner"), database,
        )
    assert error.value.status_code == status_code
    assert error.value.detail == "Cannot copy source files"
    assert database.query(Chat).count() == 1


@pytest.mark.asyncio
async def test_sidebar_clone_cannot_fork_another_users_conversation(database, monkeypatch):
    from fastapi import HTTPException
    from open_webui.routers import chats as chat_routes

    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    proxy = AsyncMock()
    monkeypatch.setattr(dsh_web, "_proxy_http", proxy)
    with pytest.raises(HTTPException):
        await chat_routes.clone_chat_by_id(
            chat_routes.CloneForm(), "source", _request(), SimpleNamespace(id="someone-else"), database,
        )
    proxy.assert_not_awaited()


@pytest.mark.asyncio
async def test_standalone_branch_copies_the_parent_execution_root(monkeypatch):
    from open_webui.routers import agent_files
    from open_webui.utils.agent_workspace import conversation_workspace_path
    calls = []

    async def proxy(request, owner, method):
        calls.append((method, json.loads(await request.body()), owner.id))
        return {"copied": 2}, 200

    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    moved = {"workspace_root": "/home/user/workspace/.folders/old", "workspace_folder_selected": True}
    independent, error = await dsh_web._copy_branch_workspace(
        _request(), SimpleNamespace(id="owner"), _fork_context(state=moved), _fork_body())
    assert (independent, error) == (True, None)
    # A moved-out parent runs in its private root, not the folder it left.
    assert calls == [("files/import", {
        "source": conversation_workspace_path(None, "owner", "source"),
        "destination": conversation_workspace_path(None, "owner", "child"),
    }, "owner")]


@pytest.mark.asyncio
@pytest.mark.parametrize("folder_id,project_id,state", [
    ("work", None, None), (None, 7, None),
    (None, None, {"workspace_root": "/r", "workspace_folder_id": "work"}),
])
async def test_folder_and_project_branches_share_without_copying(monkeypatch, folder_id, project_id, state):
    # A folder's files belong to the folder: the branch stays in it and shares
    # them. Since 0.9 a chat's own files move into the folder when it joins,
    # so there is no private copy to make.
    from open_webui.routers import agent_files
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(side_effect=AssertionError("no copy")))
    assert await dsh_web._copy_branch_workspace(_request(), SimpleNamespace(id="owner"),
        _fork_context(folder_id, project_id, state), _fork_body()) == (False, None)


@pytest.mark.asyncio
async def test_failed_branch_copy_does_not_publish_and_reports_storage(monkeypatch):
    from fastapi import HTTPException
    from open_webui.routers import agent_files
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(side_effect=HTTPException(413, "quota")))
    independent, error = await dsh_web._copy_branch_workspace(
        _request(), SimpleNamespace(id="owner"), _fork_context(), _fork_body())
    assert independent is True
    payload = json.loads(error.body)
    assert payload["result"]["ok"] is False
    assert "storage" in payload["result"]["error"]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("foreign_record", ["chat", "session"])
async def test_branch_copy_rejects_another_users_chat_or_session(monkeypatch, foreign_record):
    from open_webui.routers import agent_files

    proxy = AsyncMock()
    monkeypatch.setattr(agent_files, "_proxy_json", proxy)
    context = _fork_context()
    getattr(context, foreign_record)["user_id"] = "other"
    independent, error = await dsh_web._copy_branch_workspace(
        _request(), SimpleNamespace(id="owner"), context, _fork_body())
    assert independent is True
    assert json.loads(error.body)["result"]["error"]["code"] == "forbidden"
    proxy.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_native_fork_is_not_copied(monkeypatch):
    from open_webui.routers import agent_files
    monkeypatch.setattr(agent_files, "_proxy_json", AsyncMock(side_effect=AssertionError("no copy")))
    body = json.dumps({"rpcId": "f", "result": {"ok": False, "error": {"code": "x"}}}).encode()
    assert await dsh_web._copy_branch_workspace(
        _request(), SimpleNamespace(id="owner"), _fork_context(), body) == (False, None)


def test_deleting_a_folder_releases_its_chats_to_their_own_directories(database, monkeypatch):
    monkeypatch.setattr(chat_models, "get_db_context", lambda _db=None: nullcontext(database))
    other = AgentSession(id="other", user_id="someone", chat_id="source",
        harness_session_id="other-session", model_id="m", protocol="p",
        context_state={"workspace_folder_id": "invoices"}, created_at=1, updated_at=1)
    database.add(other)
    database.commit()
    root = dsh_web.AGENT_WORKSPACE_ROOT + "/.folders/invoices"
    assert Chats.move_chats_by_user_id_and_folder_id(
        "owner", "invoices", None, db=database, released_root=root)
    database.expire_all()
    assert database.get(Chat, "source").folder_id is None
    state = database.get(AgentSession, "parent").context_state
    assert state["workspace_folder_selected"] is True
    assert "workspace_folder_id" not in state
    # The test native root is outside the workspace and is skipped, not fatal.
    assert state["workspace_roots"] == [root]
    # Another user's session with the same chat id is never touched.
    assert database.get(AgentSession, "other").context_state == {"workspace_folder_id": "invoices"}
