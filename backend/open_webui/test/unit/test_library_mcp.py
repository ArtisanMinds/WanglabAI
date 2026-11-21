"""Exercise the real MCP SDK transport against the existing owned-paper executor."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from open_webui.routers.library_mcp import router
from open_webui.utils.auth import get_verified_user
from open_webui.utils.library.mcp import create_manager
from test_library_tools import library_db  # noqa: F401


def client():
    @asynccontextmanager
    async def lifespan(app):
        app.state.library_mcp = create_manager()
        async with app.state.library_mcp.run():
            yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(router)

    def user(request: Request):
        return SimpleNamespace(id=request.headers.get("authorization", "Bearer user-a").split()[-1])

    app.dependency_overrides[get_verified_user] = user
    return TestClient(app)


HEADERS = {"Authorization": "Bearer user-a", "Accept": "application/json, text/event-stream"}


def rpc(http, method, params=None, path="/mcp", headers=None):
    return http.post(path, headers=headers or HEADERS,
                     json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_sdk_initialization_and_tool_discovery_use_native_schemas():
    with client() as http:
        initialized = rpc(http, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                            "clientInfo": {"name": "library-test", "version": "1"}})
        assert initialized.status_code == 200
        assert initialized.json()["result"]["serverInfo"]["name"] == "WanglabAI Library"
        from open_webui.utils.library.guide import skill

        assert initialized.json()["result"]["instructions"] == skill()["question-answering"]
        listed = rpc(http, "tools/list").json()["result"]["tools"]
        assert [item["name"] for item in listed] == ["library_search", "library_paper", "library_update_paper", "library_graph"]
        assert listed[-1]["annotations"]["readOnlyHint"] is True
        assert all("executor" not in item and "token" not in str(item) for item in listed)
        assert listed[0]["annotations"]["readOnlyHint"] is True


def test_stateless_requests_keep_their_own_user_and_paper_scope(library_db):
    with client() as http:
        result = rpc(http, "tools/call", {"name": "library_paper", "arguments": {"sections": ["record"]}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert not result["isError"]
        assert result["structuredContent"]["paper_id"] == "paper-a"
        assert result["structuredContent"]["source_version"] == "hash:v1"
        assert rpc(http, "tools/list", path="/mcp?paper_id=paper-a",
                   headers={**HEADERS, "Authorization": "Bearer user-b"}).status_code == 404
        other = rpc(http, "tools/call", {"name": "library_paper", "arguments": {"paper_id": "paper-b"}},
                    path="/mcp?paper_id=paper-a").json()["result"]
        assert other["isError"]
        graph = rpc(http, "tools/call", {"name": "library_graph", "arguments": {"view": "timeline"}},
                    path="/mcp?paper_id=paper-a").json()["result"]
        assert not graph["isError"]
        assert [item["paper_id"] for item in graph["structuredContent"]["items"]] == ["paper-a"]
        assert graph["structuredContent"]["items"][0]["viewer_url"] == "http://testserver/library/papers/paper-a"
        denied = rpc(http, "tools/call", {"name": "library_graph", "arguments": {"paper_ids": ["paper-b"]}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert denied["isError"]
        # A following unscoped request must not inherit a previous request's writable paper.
        write = rpc(http, "tools/call", {"name": "library_update_paper", "arguments": {
            "paper_id": "paper-a", "fields": {"title": "Wrong paper"}}}).json()["result"]
        assert write["isError"]


def test_sdk_search_invokes_shared_hybrid_executor(library_db, monkeypatch):
    from open_webui.utils.library import service
    called = []

    def search(db, user_id, query, *, paper_ids, limit, keyword_filter=None):
        called.append((user_id, query, paper_ids, limit, keyword_filter))
        return {"status": "ready", "results": [{"paper_id": "paper-a", "page": 2,
            "source_id": "library:paper-a:block-1", "routes": ["vector", "graph", "lexical"]}]}

    monkeypatch.setattr(service, "search", search)
    with client() as http:
        result = rpc(http, "tools/call", {"name": "library_search", "arguments": {"query": "shape"}},
                     path="/mcp?paper_id=paper-a").json()["result"]
        assert called == [("user-a", "shape", ["paper-a"], 8, None)]
        evidence = result["structuredContent"]["results"][0]
        assert evidence["viewer_url"] == "http://testserver/library/papers/paper-a?page=2"
        assert evidence["routes"] == ["vector", "graph", "lexical"]
        typed = {"type": "task", "term": "Shape estimation"}
        args = {"name": "library_search", "arguments": {"query": "shape", "keyword_filter": typed}}
        assert not rpc(http, "tools/call", args, path="/mcp?paper_id=paper-a").json()["result"]["isError"]
        assert called[-1] == ("user-a", "shape", ["paper-a"], 8, typed)
        args["arguments"]["paper_ids"] = ["paper-b"]
        assert rpc(http, "tools/call", args, path="/mcp?paper_id=paper-a").json()["result"]["isError"]
        assert len(called) == 2


def test_cookie_only_request_does_not_open_mcp_and_invalid_arguments_do_not_execute():
    with client() as http:
        assert http.post("/mcp", json={}).status_code == 401
        result = rpc(http, "tools/call", {"name": "library_search", "arguments": {"limit": 999}}).json()["result"]
        assert result["isError"]
