from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.models.agents import AgentRun, AgentUsage
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat
from open_webui.models.feedbacks import Feedback
from open_webui.models.groups import GroupMember
from open_webui.models.models import Model
from open_webui.models.users import User
from open_webui.routers import analytics
from open_webui.utils.conversation_analytics import conversation_records


START = int(datetime(2026, 9, 10, tzinfo=UTC).timestamp())


@pytest.fixture
def analytics_data():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for model in (Chat, ChatMessage, User, GroupMember, AgentRun, AgentUsage, Feedback, Model):
        model.__table__.create(engine)

    with Session(engine) as db:
        for user_id in ("alice", "bob"):
            db.add(User(
                id=user_id, name=user_id.title(), email=f"{user_id}@example.test",
                role="user", created_at=START, updated_at=START, last_active_at=START,
            ))
        db.add(GroupMember(id="member-a", group_id="lab-a", user_id="alice"))
        for chat_id, user_id in (
            ("old-chat", "alice"), ("native-chat", "alice"), ("other-chat", "bob"),
            ("outside-chat", "alice"), ("shared-chat", "shared-alice"),
        ):
            db.add(Chat(
                id=chat_id, user_id=user_id, title=f"Title {chat_id}", chat={},
                created_at=START, updated_at=START, meta={"tags": ["research"]},
            ))

        db.add(ChatMessage(
            id="old-chat-message", chat_id="old-chat", user_id="alice",
            model_id="legacy", role="assistant", created_at=START + 10,
            updated_at=START + 10,
            usage={"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 130},
        ))
        db.add(ChatMessage(
            id="old-chat-user", chat_id="old-chat", user_id="alice",
            role="user", content="Historical prompt", created_at=START + 9,
            updated_at=START + 9,
        ))

        for run_id, chat_id, user_id, model_id, timestamp in (
            ("native", "native-chat", "alice", "gpt", START + 3600),
            ("other", "other-chat", "bob", "claude", START + 3600),
            ("outside", "outside-chat", "alice", "gpt", START - 3600),
            ("shared", "shared-chat", "shared-alice", "gpt", START + 3600),
        ):
            db.add(AgentRun(
                id=run_id, session_id=f"session-{run_id}", user_id=user_id,
                chat_id=chat_id, harness_session_id=f"dsh-{run_id}",
                message_id=f"message-{run_id}", model_id=model_id,
                protocol="openai-responses", status="completed", task_id=f"task-{run_id}",
                request_payload="encrypted-unused", config={},
                created_at=timestamp * 1000 + 500, started_at=timestamp * 1000 + 500,
                updated_at=(timestamp + 20) * 1000, finished_at=(timestamp + 20) * 1000,
            ))
            db.add(AgentUsage(
                id=f"usage-{run_id}", run_id=run_id, user_id=user_id, provider="provider",
                step_key="1:1", idempotency_key=f"usage:{run_id}",
                uncached_input_tokens=120, cache_read_tokens=40, cache_write_tokens=20,
                output_tokens=30, total_tokens=215, created_at=(timestamp + 20) * 1000,
            ))
        # A compatibility mirror must not replace or duplicate the native provider usage.
        db.add(ChatMessage(
            id="native-chat-message-native", chat_id="native-chat", user_id="alice",
            model_id="gpt", role="assistant", created_at=START + 3600,
            updated_at=START + 3620, usage={"input_tokens": 9000, "output_tokens": 8000},
        ))
        db.add(AgentUsage(
            id="native-step-2", run_id="native", user_id="alice", provider="provider",
            step_key="1:2", idempotency_key="usage:native-2",
            uncached_input_tokens=80, output_tokens=10, total_tokens=90,
            created_at=(START + 3620) * 1000,
        ))
        db.commit()

        app = FastAPI()
        app.include_router(analytics.router)
        app.dependency_overrides[analytics.get_session] = lambda: db
        app.dependency_overrides[analytics.get_admin_user] = lambda: SimpleNamespace(
            id="admin", role="admin"
        )
        with TestClient(app) as client:
            yield client, db
    engine.dispose()


def test_summary_and_usage_merge_native_and_legacy_without_double_counting(analytics_data):
    client, _ = analytics_data
    params = {"start_date": START, "end_date": START + 7200, "group_id": "lab-a"}
    summary = client.get("/summary", params=params)
    assert summary.status_code == 200
    assert summary.json() == {
        "total_messages": 2, "total_chats": 2, "total_models": 2, "total_users": 1,
    }
    usage = client.get("/tokens", params=params)
    assert usage.status_code == 200
    result = usage.json()
    assert result["total_input_tokens"] == 360
    assert result["total_output_tokens"] == 65
    assert result["total_tokens"] == 435
    assert {item["model_id"]: item["message_count"] for item in result["models"]} == {
        "gpt": 1, "legacy": 1,
    }


def test_model_and_user_tables_share_the_same_filtered_counts(analytics_data):
    client, _ = analytics_data
    params = {"start_date": START, "end_date": START + 7200, "group_id": "lab-a"}
    models = client.get("/models", params=params).json()["models"]
    assert {row["model_id"]: row["count"] for row in models} == {"gpt": 1, "legacy": 1}
    users = client.get("/users", params=params).json()["users"]
    assert len(users) == 1
    assert users[0]["user_id"] == "alice"
    assert users[0]["count"] == 2
    assert users[0]["input_tokens"] == 360
    assert users[0]["total_tokens"] == 435


@pytest.mark.parametrize("granularity", ["hourly", "daily"])
def test_time_series_applies_group_filter_and_normalizes_native_milliseconds(
    analytics_data, granularity
):
    client, _ = analytics_data
    response = client.get("/daily", params={
        "start_date": START, "end_date": START + 7200,
        "group_id": "lab-a", "granularity": granularity,
    })
    assert response.status_code == 200
    rows = response.json()["data"]
    assert sum(sum(row["models"].values()) for row in rows) == 2
    assert all("claude" not in row["models"] for row in rows)
    if granularity == "hourly":
        assert rows == [
            {"date": "2026-09-10 00:00", "models": {"legacy": 1}},
            {"date": "2026-09-10 01:00", "models": {"gpt": 1}},
            {"date": "2026-09-10 02:00", "models": {}},
        ]


def test_model_chat_browser_lists_native_chats_with_real_titles_and_total(analytics_data):
    client, _ = analytics_data
    response = client.get("/models/gpt/chats", params={"limit": 1})
    assert response.status_code == 200
    result = response.json()
    assert result["total"] == 2
    assert result["chats"][0] == {
        "chat_id": "native-chat", "user_id": "alice", "user_name": "Alice",
        "first_message": "Title native-chat", "updated_at": START + 3600,
    }
    second = client.get("/models/gpt/chats", params={"skip": 1, "limit": 1}).json()
    assert second["chats"][0]["chat_id"] == "outside-chat"


def test_native_run_at_end_of_selected_second_is_included(analytics_data):
    client, _ = analytics_data
    response = client.get("/summary", params={
        "start_date": START + 3600, "end_date": START + 3600, "group_id": "lab-a",
    })
    assert response.status_code == 200
    assert response.json()["total_messages"] == 1


def test_historical_millisecond_timestamps_keep_their_original_date(analytics_data):
    client, db = analytics_data
    db.get(ChatMessage, "old-chat-message").created_at = (START + 10) * 1000
    db.commit()

    response = client.get("/daily", params={
        "start_date": START, "end_date": START + 60, "group_id": "lab-a",
    })
    assert response.status_code == 200
    assert response.json()["data"] == [{"date": "2026-09-10", "models": {"legacy": 1}}]


def test_model_overview_includes_native_chat_metadata_without_other_model_ratings(analytics_data):
    client, db = analytics_data
    for model_id, rating in (("gpt", 1), ("claude", -1)):
        db.add(Feedback(
            id=f"feedback-{model_id}", user_id="alice", version=0, type="rating",
            data={"model_id": model_id, "rating": rating},
            meta={"chat_id": "native-chat"}, created_at=START, updated_at=START,
        ))
    db.commit()
    response = client.get("/models/gpt/overview", params={"days": 0})
    assert response.status_code == 200
    result = response.json()
    assert sum(row["won"] for row in result["history"]) == 1
    assert sum(row["lost"] for row in result["history"]) == 0
    assert result["tags"] == [{"tag": "research", "count": 2}]


def test_statistics_query_supports_postgresql_json_fields():
    records = conversation_records(start_date=START, end_date=START + 7200, group_id="lab-a")
    statement = str(select(records).compile(dialect=postgresql.dialect()))
    assert "JSON_EXTRACT" not in statement
    assert "->>" in statement
    assert "agent_usage" in statement


@pytest.mark.parametrize("custom_preset", [False, True])
def test_bound_aliases_share_counts_tokens_charts_and_drilldown_but_distinct_presets_do_not(
    analytics_data, custom_preset
):
    client, db = analytics_data
    for model_id in ("gpt", "legacy"):
        db.add(Model(
            id=model_id, user_id="admin", name="Managed model", base_model_id=None,
            meta={"tags": [{"name": "DeepSeek"}], "dsh": {"catalogModelId": "gpt"}},
            params={"temperature": 0.5} if custom_preset and model_id == "legacy" else {},
            is_active=True, created_at=START, updated_at=START,
        ))
    db.commit()
    params = {"start_date": START, "end_date": START + 7200, "group_id": "lab-a"}
    expected_models = 2 if custom_preset else 1
    assert client.get("/summary", params=params).json()["total_models"] == expected_models
    models = client.get("/models", params=params).json()["models"]
    assert len(models) == expected_models
    assert sum(model["count"] for model in models) == 2
    assert models[0]["name"] == "Managed model"
    assert models[0]["icon_url"] == "/api/v1/models/group/profile/image?name=DeepSeek"
    tokens = client.get("/tokens", params=params).json()
    assert len(tokens["models"]) == expected_models
    assert tokens["total_tokens"] == 435
    daily = client.get("/daily", params=params).json()["data"]
    assert len(daily[0]["models"]) == expected_models
    result = client.get("/models/legacy/chats", params=params).json()
    assert result["total"] == (1 if custom_preset else 2)


def test_base_model_alias_keeps_the_configured_group_icon(analytics_data):
    client, db = analytics_data
    db.add_all([
        Model(id="gpt", user_id="admin", name="Deepseek flash", meta={"tags": [{"name": "DeepSeek"}]}, params={}, is_active=True),
        Model(id="legacy", user_id="admin", name="Deepseek flash", base_model_id="gpt", meta={"tags": [{"name": "DeepSeek"}]}, params={}, is_active=True),
    ])
    db.commit()
    models = client.get("/models", params={"start_date": START, "end_date": START + 7200, "group_id": "lab-a"}).json()["models"]
    assert models == [{"model_id": "gpt", "count": 2, "name": "Deepseek flash", "icon_url": "/api/v1/models/group/profile/image?name=DeepSeek"}]
