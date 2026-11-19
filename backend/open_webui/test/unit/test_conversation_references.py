import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from open_webui.models.chats import Chat
from open_webui.routers import chats as chat_routes
from open_webui.routers import dsh_web
from open_webui.utils import conversation_references as refs


@pytest.fixture
def owned(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Chat.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def database():
        with sessions() as db:
            yield db

    monkeypatch.setattr(refs, "get_db", database)
    folders = [SimpleNamespace(id="root", parent_id=None), SimpleNamespace(id="child", parent_id="root"),
        SimpleNamespace(id="grandchild", parent_id="child"), SimpleNamespace(id="sibling", parent_id=None)]
    monkeypatch.setattr(refs.Folders, "get_folders_by_user_id", lambda owner: folders if owner == "owner" else [])
    with database() as db:
        for chat_id, owner, folder, archived in [
            ("current", "owner", "root", False), ("plan", "owner", "root", False),
            ("deep", "owner", "grandchild", False), ("elsewhere", "owner", "sibling", False),
            ("loose", "owner", None, False), ("old", "owner", "child", True),
            ("foreign", "other", "root", False),
        ]:
            db.add(Chat(id=chat_id, user_id=owner, title=f"Title {chat_id}", folder_id=folder, chat={},
                created_at=1, updated_at=2, meta={}, archived=archived))
        db.commit()
    yield


def test_uri_round_trips_like_dsh_and_rejects_non_canonical_payloads():
    uri = refs.encode_reference_uri("chat-1")
    assert uri == "dsh-session:ImNoYXQtMSI"
    assert refs.decode_reference_uri(uri) == "chat-1"
    assert refs.decode_reference_uri(uri + "=") is None
    assert refs.decode_reference_uri("dsh-session:e30") is None  # decodes to an object, not an id


def test_candidates_cover_the_folder_tree_of_this_owner_only(owned):
    found = [item["sessionId"] for item in refs.reference_candidates("owner", "current", "root", "")]
    assert sorted(found) == ["deep", "plan"]
    assert refs.reference_candidates("owner", "current", None, "") == []
    assert refs.reference_candidates("other", "foreign", "root", "") == []
    assert [item["sessionId"] for item in refs.reference_candidates("owner", "current", "root", "DEEP")] == ["deep"]
    candidate = refs.reference_candidates("owner", "current", "root", "plan")[0]
    assert candidate["mention"] == refs.format_reference_mention("plan", "Title plan")
    assert candidate["sameWorkspace"] is True and candidate["createdAt"] == 1000


def test_mentions_are_parsed_and_rendered_readable():
    mention = refs.format_reference_mention("plan", "A [b] c")
    content = [{"type": "text", "text": f"see {mention} and {refs.encode_reference_uri('deep')}"}]
    assert refs.referenced_ids(content) == ["plan", "deep"]
    assert refs.strip_reference_mentions(content, {"deep": "Deep"})[0]["text"] == "see @A [b] c and @Deep"
    with pytest.raises(refs.ConversationReferenceError):
        refs.referenced_ids([{"type": "text", "text": "@[x](dsh-session:!!)"}])


def test_transcript_keeps_the_newest_messages_within_the_budget(monkeypatch):
    monkeypatch.setattr(refs, "MAX_TRANSCRIPT_CHARS", 300)
    messages = [{"role": "user", "content": "old " * 100}, {"role": "assistant", "content": "newest answer"}]
    text = refs.render_transcript("Plan", messages)
    assert text.startswith('\n<wangh-referenced-conversation>{"title": "Plan"}\n')
    assert "assistant: newest answer" in text and len(text) < 500


def _context(folder_id):
    return dsh_web.DshChatContext(chat_id="current", chat={"folder_id": folder_id},
        session={"user_id": "owner", "harness_session_id": "native-current", "context_state": {}})


@pytest.mark.asyncio
async def test_prompt_attaches_only_authorized_conversations(owned, monkeypatch):
    monkeypatch.setattr(chat_routes, "_owned_chat_context", lambda chat_id, user_id: (SimpleNamespace(id=chat_id), None))
    snapshot = AsyncMock(return_value={"messages": [{"role": "user", "content": "budget is 5k"}]})
    monkeypatch.setattr(chat_routes, "_conversation_snapshot", snapshot)
    user = SimpleNamespace(id="owner")
    content = [{"type": "text", "text": "use " + refs.format_reference_mention("deep", "Title deep")}]
    result = await dsh_web._attach_referenced_conversations(user, _context("root"), content)
    assert result[0] == {"type": "text", "text": "use @Title deep"}
    assert "user: budget is 5k" in result[1]["text"]
    assert snapshot.await_args.args[0].id == "deep"

    for target, folder in [("elsewhere", "root"), ("foreign", "root"), ("old", "root"), ("plan", None)]:
        denied = [{"type": "text", "text": refs.format_reference_mention(target, "x")}]
        with pytest.raises(refs.ConversationReferenceError):
            await dsh_web._attach_referenced_conversations(user, _context(folder), denied)
    assert snapshot.await_count == 1


@pytest.mark.asyncio
async def test_unreadable_reference_rejects_instead_of_sending_without_it(owned, monkeypatch):
    monkeypatch.setattr(chat_routes, "_owned_chat_context", lambda chat_id, user_id: (SimpleNamespace(id=chat_id), None))
    monkeypatch.setattr(chat_routes, "_conversation_snapshot", AsyncMock(side_effect=HTTPException(503)))
    content = [{"type": "text", "text": refs.format_reference_mention("plan", "Title plan")}]
    with pytest.raises(refs.ConversationReferenceError):
        await dsh_web._attach_referenced_conversations(SimpleNamespace(id="owner"), _context("root"), content)


@pytest.mark.asyncio
async def test_candidates_route_answers_from_folder_rows(owned, monkeypatch):
    envelope = {"type": "client-request", "rpcId": "refs", "method": "sessionReferenceResolver/candidates",
        "payload": {"args": {"agentId": "native-current", "query": ""}}}
    request = SimpleNamespace(method="POST", headers={}, url=SimpleNamespace(query=""),
        body=AsyncMock(return_value=json.dumps(envelope).encode()))
    monkeypatch.setattr(dsh_web, "_resolve_target", AsyncMock(side_effect=AssertionError("no worker")))
    context = dsh_web.DshChatContext(chat_id="current", chat={"folder_id": "root"},
        session={"user_id": "owner", "harness_session_id": "native-current", "context_state": {}})
    response = await dsh_web._proxy_http(request, "api/sessionReferenceResolver/candidates",
        SimpleNamespace(id="owner"), context=context)
    value = json.loads(response.body)["result"]["value"]
    assert sorted(item["sessionId"] for item in value) == ["deep", "plan"]
