import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from open_webui.routers import chats
from open_webui.models.chats import ChatModel


def _chat(*, payload=None, chat_id="chat-a", user_id="user-a"):
    return SimpleNamespace(
        id=chat_id,
        user_id=user_id,
        chat=payload or {},
    )


def test_explicit_wangh_surface_marks_chat_as_dsh_native():
    chat = _chat(payload={"wangh_surface": "dsh", "history": {"messages": {}}})
    assert chats._is_dsh_native_chat(chat, user_id="user-a", db=object()) is True


def test_agent_session_does_not_claim_an_unmarked_chat():
    chat = _chat(payload={"history": {"messages": {}}})
    with patch(
        "open_webui.models.agents.Agents.get_session_by_chat",
        return_value=SimpleNamespace(id="session-a"),
    ) as lookup:
        assert chats._is_dsh_native_chat(chat, user_id="user-a", db=object()) is False
        lookup.assert_not_called()


def test_legacy_operation_guard_returns_conflict_for_dsh_chat():
    chat = _chat(payload={"wangh_surface": "dsh"})
    db = object()
    with pytest.raises(HTTPException) as error:
        chats._reject_legacy_dsh_operation(
            chat,
            operation="branching",
            user_id="user-a",
            db=db,
        )
    assert error.value.status_code == 409
    assert "managed by DSH" in str(error.value.detail)


def test_legacy_operation_guard_allows_ordinary_chat():
    chat = _chat(payload={"history": {"messages": {}}})
    db = object()
    with patch(
        "open_webui.models.agents.Agents.get_session_by_chat",
        return_value=None,
    ):
        chats._reject_legacy_dsh_operation(
            chat,
            operation="cloning",
            user_id="user-a",
            db=db,
        )


def test_agent_session_lookup_is_not_needed_for_legacy_operation():
    chat = _chat(payload={"history": {"messages": {}}})
    with patch(
        "open_webui.models.agents.Agents.get_session_by_chat",
        side_effect=RuntimeError("agent table unavailable"),
    ) as lookup:
        chats._reject_legacy_dsh_operation(
            chat,
            operation="sharing",
            user_id="user-a",
            db=object(),
        )
        lookup.assert_not_called()


def test_update_chat_rejects_legacy_projection_for_dsh_chat():
    chat = _chat(payload={"wangh_surface": "dsh"})
    form = chats.ChatForm(chat={"history": {"messages": {}}})
    with patch.object(chats.Chats, "get_chat_by_id_and_user_id", return_value=chat):
        with pytest.raises(HTTPException) as error:
            asyncio.run(
                chats.update_chat_by_id(
                    "chat-a",
                    form,
                    request=SimpleNamespace(),
                    user=SimpleNamespace(id="user-a"),
                    db=object(),
                )
            )
    assert error.value.status_code == 409
    assert "legacy fields" in str(error.value.detail)


def test_user_title_is_committed_through_openwebui(monkeypatch):
    initial = ChatModel(
        id="chat-a",
        user_id="user-a",
        title="New Chat",
        chat={"title": "New Chat", "wangh_surface": "dsh"},
        created_at=1,
        updated_at=1,
    )
    saved = initial.model_copy(
        update={
            "title": "Normalized title",
            "chat": {"title": "Normalized title", "wangh_surface": "dsh"},
            "updated_at": 2,
        }
    )
    calls = []
    emitted = []

    def update(chat_id, payload, **_kwargs):
        calls.append(("openwebui", chat_id, payload["title"]))
        return saved

    async def emit(event):
        emitted.append(event)

    monkeypatch.setattr(
        chats.Chats, "get_chat_by_id_and_user_id", lambda *_args, **_kwargs: initial
    )
    monkeypatch.setattr(chats.Chats, "update_chat_by_id", update)
    monkeypatch.setattr(chats, "get_event_emitter", lambda *_args: emit)

    result = asyncio.run(
        chats.update_chat_by_id(
            "chat-a",
            chats.ChatForm(chat={"title": "  Raw title  "}),
            request=SimpleNamespace(),
            user=SimpleNamespace(id="user-a"),
            db=object(),
        )
    )

    assert result.title == "Normalized title"
    assert calls == [("openwebui", "chat-a", "  Raw title  ")]
    assert emitted == [{"type": "chat:title", "data": "Normalized title"}]


def test_message_update_and_event_reject_dsh_chat():
    chat = _chat(payload={"wangh_surface": "dsh"})
    with patch.object(chats.Chats, "get_chat_by_id", return_value=chat):
        with pytest.raises(HTTPException) as update_error:
            asyncio.run(
                chats.update_chat_message_by_id(
                    "chat-a",
                    "message-a",
                    chats.MessageForm(content="legacy"),
                    user=SimpleNamespace(id="user-a", role="user"),
                    db=object(),
                )
            )
        with pytest.raises(HTTPException) as event_error:
            asyncio.run(
                chats.send_chat_message_event_by_id(
                    "chat-a",
                    "message-a",
                    chats.EventForm(type="chat:message", data={}),
                    user=SimpleNamespace(id="user-a", role="user"),
                    db=object(),
                )
            )
    assert update_error.value.status_code == 409
    assert event_error.value.status_code == 409


def test_chat_read_projection_drops_dsh_legacy_transcript():
    chat = _chat(
        payload={
            "wangh_surface": "dsh",
            "history": {"messages": {"m": {"content": "secret"}}, "currentId": "m"},
            "messages": [{"content": "secret"}],
            "params": {"temperature": 0.2},
            "title": "Agent chat",
        }
    )
    projected = chats._chat_response_payload(chat, user_id="user-a", db=object())
    assert projected["chat"]["wangh_surface"] == "dsh"
    assert projected["chat"]["history"] == {"messages": {}, "currentId": None}
    assert projected["chat"]["messages"] == []
    assert projected["chat"]["params"] == {}


def test_chat_read_projection_keeps_ordinary_legacy_transcript():
    chat = _chat(
        payload={
            "history": {"messages": {"m": {"content": "keep"}}, "currentId": "m"}
        }
    )
    projected = chats._chat_response_payload(chat, user_id="user-a", db=None)
    assert projected["chat"]["history"]["messages"]["m"]["content"] == "keep"


def test_chat_read_projection_does_not_infer_dsh_from_agent_session():
    chat = _chat(
        payload={"history": {"messages": {"m": {"content": "keep"}}, "currentId": "m"}}
    )
    with patch(
        "open_webui.models.agents.Agents.get_session_by_chat",
        return_value=SimpleNamespace(id="session-a"),
    ) as lookup:
        projected = chats._chat_response_payload(chat, user_id="user-a", db=object())

    assert projected["chat"]["history"]["messages"]["m"]["content"] == "keep"
    assert "wangh_surface" not in projected["chat"]
    lookup.assert_not_called()
