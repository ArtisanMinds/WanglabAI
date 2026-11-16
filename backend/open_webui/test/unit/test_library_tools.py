"""Personal Library retrieval uses the existing run capability and citation format."""
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from open_webui.utils.library import tools


def test_definition_keeps_credentials_out_of_model_schema():
    definition = tools.library_tool_definition({"token": "private", "runId": "run-a"})
    assert definition["executor"]["toolId"] == "builtin:library_search"
    assert "private" not in str(definition["parameters"])
    assert definition["name"] == "library_search"


def test_search_preserves_saved_paper_scope_and_adds_citable_reader_links(monkeypatch):
    from open_webui.internal import db
    from open_webui.utils.library import service

    monkeypatch.setattr(db, "get_db", lambda: nullcontext("db"))
    owned = Mock()
    search = Mock(return_value={"status": "ready", "results": [
        {"source_id": "library:paper-a:block-a", "paper_id": "paper-a", "page": 4, "text": "Evidence"},
    ]})
    monkeypatch.setattr(service, "require_paper", owned)
    monkeypatch.setattr(service, "search", search)
    result = asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
        context_state={"library": {"paper_ids": ["paper-a"]}}), {"query": "Evidence"}))
    owned.assert_called_once_with("db", "user-a", "paper-a")
    search.assert_called_once_with("db", "user-a", "Evidence", paper_ids=["paper-a"], limit=8)
    assert result["items"][0]["viewer_url"] == "/library/papers/paper-a?page=4"
    assert result["items"][0]["citation_id"] == "library:paper-a:block-a"


def test_reading_scope_cannot_expand_through_model_arguments():
    with pytest.raises(HTTPException) as failure:
        asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
            context_state={"library": {"paper_ids": ["paper-a"]}}),
            {"query": "Evidence", "paper_ids": ["paper-b"]}))
    assert failure.value.status_code == 403


def test_empty_scope_does_not_search_all_owned_papers():
    result = asyncio.run(tools.execute_library_search("user-a", SimpleNamespace(
        context_state={"library": {"paper_ids": []}}), {"query": "Evidence"}))
    assert result["status"] == "no_results"


def test_initial_scope_uses_saved_paper_link_and_preserves_workspace(monkeypatch):
    from open_webui.models.agents import Agents
    from open_webui.utils.library import service

    scope = Mock(return_value={"paper_ids": ["paper-a"]})
    monkeypatch.setattr(service, "paper_scope_for_chat", scope)
    session = SimpleNamespace(id="session-a", context_state={"workspace_root": "/workspace"},
                              context_source_seq=2, context_version=3)
    saved = object()
    update = Mock(return_value=saved)
    monkeypatch.setattr(Agents, "update_context", update)
    assert tools.initialize_library_session_context("user-a", "chat-a", session) is saved
    scope.assert_called_once_with("user-a", "chat-a")
    update.assert_called_once_with("session-a", state={"workspace_root": "/workspace",
        "library": {"paper_ids": ["paper-a"]}}, source_seq=2, expected_version=3)


def test_unlinked_chat_keeps_existing_context(monkeypatch):
    from open_webui.models.agents import Agents
    from open_webui.utils.library import service

    monkeypatch.setattr(service, "paper_scope_for_chat", lambda *_: {"paper_ids": []})
    update = Mock()
    monkeypatch.setattr(Agents, "update_context", update)
    session = SimpleNamespace(context_state={"workspace_root": "/workspace"})
    assert tools.initialize_library_session_context("user-a", "chat-a", session) is session
    update.assert_not_called()


def test_library_schema_is_installed_only_for_enabled_native_runs(monkeypatch):
    from open_webui.utils import harness_runtime

    monkeypatch.setattr(harness_runtime, "internal_runtime_token", lambda: "fixture-secret")
    executor = object.__new__(harness_runtime.HarnessRunExecutor)
    executor.run = SimpleNamespace(id="run-a")
    executor.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(enable_library=True)))
    executor.metadata = {"dsh_native": True}
    executor.form_data = {"tools": [{"name": "library_search", "parameters": {"type": "object"}}]}
    definitions = asyncio.run(executor._session_tool_definitions())
    assert len(definitions) == 1
    assert definitions[0]["executor"]["toolId"] == "builtin:library_search"
    assert executor.server_tool_names == {"library_search"}
    assert executor.caller_tool_names == set()
    executor.request.app.state.enable_library = False
    assert asyncio.run(executor._session_tool_definitions()) == []
    executor.request.app.state.enable_library = True
    executor.metadata = {}
    assert asyncio.run(executor._session_tool_definitions()) == []
