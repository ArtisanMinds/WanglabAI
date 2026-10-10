from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest

from open_webui.utils import harness_runtime


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "agent_id,event,delegated",
    [
        ("other", "approval/request", True),
        ("other", "user-questions/request", True),
        ("mine", "unsupported/request", True),
        ("mine", "approval/request", False),
        ("mine", "user-questions/request", False),
    ],
)
async def test_executor_host_events_delegate_or_wait_for_the_owning_user(
    monkeypatch, agent_id, event, delegated
):
    received = []

    async def answer(request):
        envelope = await request.json()
        received.append(envelope)
        payload = envelope["payload"]
        valid = (
            set(payload) == {"args"}
            and payload["args"] == {
                "clientId": "reader",
                "eventId": "decision",
                "outcome": {"kind": "next"},
            }
        )
        result = {"ok": True} if valid else {
            "ok": False,
            "error": {
                "code": "gateway/arguments-invalid",
                "message": "Remote event result requires exactly one plain-object args field",
            },
        }
        return web.json_response({"rpcId": envelope["rpcId"], "result": result})

    app = web.Application()
    app.router.add_post("/agent/api/$events/result", answer)
    async with TestServer(app) as server, ClientSession() as session:
        monkeypatch.setattr(
            harness_runtime, "_get_harness_http_session", AsyncMock(return_value=session)
        )
        async with harness_runtime.HarnessClient(
            str(server.make_url("/")).rstrip("/"), {}
        ) as client:
            executor = object.__new__(harness_runtime.HarnessRunExecutor)
            executor.client = client
            executor.run = SimpleNamespace(harness_session_id="mine")
            executor.target_turn = 2
            executor.interactions = {}
            executor._append_event = AsyncMock()
            await executor._frame("host", {"type": "ready", "clientId": "reader"})
            await executor._frame("host", {
                "type": "waterfall",
                "agentId": agent_id,
                "event": event,
                "eventId": "decision",
                "request": {"prompt": "Continue?"},
            })

            if delegated:
                assert len(received) == 1
                assert executor.interactions == {}
                executor._append_event.assert_not_awaited()
            else:
                assert received == []
                assert executor.interactions["decision"]["status"] == "pending"
                assert executor.interactions["decision"]["rpc_id"] == "reader:decision"
                executor._append_event.assert_awaited_once()

            await executor._frame("host", {"type": "ready", "clientId": "next-reader"})
            assert executor._host_client_id == "next-reader"
