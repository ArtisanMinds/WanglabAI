from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from open_webui.internal.db import get_session
from open_webui.models.chats import Chats
from open_webui.routers import chats
from open_webui.utils.auth import get_verified_user


def client_for_deletion():
    app = FastAPI()
    app.include_router(chats.router, prefix="/api/v1/chats")
    identity = SimpleNamespace(id="owner", role="user")
    app.dependency_overrides[get_verified_user] = lambda: identity
    db = Mock()
    db.query.return_value.filter_by.return_value.first.return_value = SimpleNamespace(meta={}, user_id="owner")
    app.dependency_overrides[get_session] = lambda: db
    app.state.config = SimpleNamespace(USER_PERMISSIONS={})
    return TestClient(app)


def test_single_delete_route_reports_database_failure(monkeypatch):
    monkeypatch.setattr(chats, "has_permission", lambda *args, **kwargs: True)
    monkeypatch.setattr(Chats, "delete_orphan_tags_for_user", lambda *args, **kwargs: None)
    monkeypatch.setattr(Chats, "get_chat_by_id_and_user_id", Mock(return_value=SimpleNamespace(meta={})))
    monkeypatch.setattr(Chats, "delete_chat_by_id_and_user_id_result", Mock(return_value="failed"))
    with client_for_deletion() as client:
        response = client.delete("/api/v1/chats/chat")
    assert response.status_code == 500
    assert response.json()["detail"].endswith("Failed to delete chat]")


def test_single_delete_route_reports_concurrent_missing_chat(monkeypatch):
    monkeypatch.setattr(chats, "has_permission", lambda *args, **kwargs: True)
    monkeypatch.setattr(Chats, "delete_orphan_tags_for_user", lambda *args, **kwargs: None)
    monkeypatch.setattr(Chats, "get_chat_by_id_and_user_id", Mock(return_value=SimpleNamespace(meta={})))
    monkeypatch.setattr(Chats, "delete_chat_by_id_and_user_id_result", Mock(return_value="missing"))
    with client_for_deletion() as client:
        response = client.delete("/api/v1/chats/chat")
    assert response.status_code == 404


def test_bulk_delete_route_reports_database_failure(monkeypatch):
    monkeypatch.setattr(chats, "has_permission", lambda *args, **kwargs: True)
    monkeypatch.setattr(Chats, "delete_chats_by_user_id_result", Mock(return_value=None))
    with client_for_deletion() as client:
        response = client.delete("/api/v1/chats/")
    assert response.status_code == 500
    assert response.json()["detail"].endswith("Failed to delete chats]")


def test_bulk_delete_route_keeps_bool_default_and_id_list_opt_in(monkeypatch):
    monkeypatch.setattr(chats, "has_permission", lambda *args, **kwargs: True)
    monkeypatch.setattr(Chats, "delete_chats_by_user_id_result", Mock(return_value=["old"]))
    with client_for_deletion() as client:
        default = client.delete("/api/v1/chats/")
        detailed = client.delete("/api/v1/chats/?include_deleted_ids=true")
    assert default.status_code == 200
    assert default.json() is True
    assert detailed.status_code == 200
    assert detailed.json() == ["old"]
