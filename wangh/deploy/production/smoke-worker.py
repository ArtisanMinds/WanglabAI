"""Run inside an isolated Worker image, without production volumes or model calls."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

from websockets.asyncio.client import connect


ORIGIN = "http://127.0.0.1:8000"
REQUIRED_LIBRARY_TOOLS = {
    "library_search", "library_paper", "library_update_paper", "library_graph",
    "writing_files", "writing_read", "writing_edit",
}


def fetch(path, *, key=None, body=None, direct=False):
    headers = {"content-type": "application/json"} if body is not None else {}
    if key is not None:
        headers["authorization"] = f"Bearer {key}"
    origin = "http://127.0.0.1:8765" if direct else ORIGIN
    request = Request(origin + path, headers=headers, data=None if body is None else json.dumps(body).encode())
    try:
        with urlopen(request, timeout=8) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


async def verify_stream(key):
    async with connect(
        "ws://127.0.0.1:8000/agent/api/remote.mux",
        origin=ORIGIN,
        additional_headers={"authorization": f"Bearer {key}"},
        open_timeout=5,
    ) as websocket:
        await (await websocket.ping())


def verify_managed_catalog(rpc):
    """Enumerate one isolated catalog-only route without contacting a provider."""
    namespace = next(item for item in rpc("settings/describe", {})["namespaces"]
                     if item["ns"] == "llm-pi-ai")
    provider = "wanglab-model-isolated-smoke"
    model = "isolated-catalog-no-inference"
    rpc("settings/mutate", {
        "ns": "llm-pi-ai", "expectedRevision": namespace["revision"],
        "ops": [{"op": "set", "path": ["providers", provider], "value": {
            "displayName": "Isolated catalog smoke",
            "api": "openai-completions", "baseURL": "http://127.0.0.1:9/catalog-only",
            "apiKeyEnv": "WANGLAB_DSH_CATALOG_ONLY",
            "models": [{"id": model, "name": "Isolated catalog smoke",
                        "contextWindow": 65536, "maxTokens": 4096,
                        "input": ["text"], "reasoningEfforts": False}],
        }}],
    })
    catalog = rpc("session/modelCatalog", {})
    group = next(item for item in catalog["groups"] if item["id"] == provider)
    assert [item["id"] for item in group["models"]] == [model]
    return {"provider": provider, "model": model}


def verify_library_tools(rpc, session_id, tools):
    definitions = {tool["name"]: tool for tool in tools}
    names = definitions.keys()
    assert REQUIRED_LIBRARY_TOOLS <= names, ("Missing Library tools", sorted(REQUIRED_LIBRARY_TOOLS - names))
    keyword_filter = definitions["library_search"]["parameters"]["properties"]["keyword_filter"]
    assert "term" in keyword_filter["properties"] and "term" not in keyword_filter.get("required", [])
    for writing in (False, True):
        scoped = [tool for tool in tools if tool["name"].startswith("writing_") == writing]
        expected = {tool["name"] for tool in scoped}
        registered = rpc("session/setTools", {"request": {"sessionId": session_id, "tools": scoped}})
        assert registered["count"] == len(scoped), registered
        catalog = rpc("session/toolCatalog", {"request": {"sessionId": session_id}})
        enabled = {tool["name"] for tool in catalog["tools"] if tool["enabled"]}
        assert expected <= enabled, ("Library tools not enabled", sorted(expected - enabled))
        if writing:
            assert enabled <= expected | {"web_search", "web_fetch", "web_research"}, enabled
    return sorted(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library-tools-stdin", action="store_true",
                        help="Register JSON output from the candidate WebUI's dsh_library_tools.")
    args = parser.parse_args()
    library_tools = json.load(sys.stdin) if args.library_tools_stdin else None
    if args.library_tools_stdin and not isinstance(library_tools, list):
        parser.error("dsh_library_tools must provide a JSON array")

    with tempfile.TemporaryDirectory(prefix="wangh-worker-smoke-") as directory:
        root = Path(directory)
        key = secrets.token_urlsafe(24)
        environment = {
            **os.environ,
            "DSH_HOME": str(root / "state"),
            "AGENT_WORKSPACE": str(root / "workspace"),
            "AGENT_HARNESS_DSH_KEY": key,
            "DSH_TELEMETRY_DISABLED": "1",
        }
        log_path = root / "startup.log"
        started = time.monotonic()
        with log_path.open("w") as log:
            process = subprocess.Popen(
                ["/app/dsh-worker-entrypoint.sh"], env=environment,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
            )
        try:
            last_status = None
            while time.monotonic() - started < 60:
                if process.poll() is not None:
                    raise RuntimeError("Worker exited during startup")
                try:
                    last_status, body = fetch("/health")
                    if last_status == 200 and json.loads(body).get("harness") is True:
                        break
                except (URLError, TimeoutError):
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError(f"Worker did not become healthy; last HTTP status {last_status}")
            boot_seconds = round(time.monotonic() - started, 3)

            assert fetch("/", direct=True)[0] == 401, "Direct DSH requests must remain authenticated"
            assert fetch("/agent/")[0] == 401, "The gateway must reject unauthenticated callers"
            status, html = fetch("/agent/", key=key)
            assert status == 200 and b"__DSH_BOOT__" in html, (status, html[:300])
            credential_path = root / "state" / "gateway-auth.json"
            assert credential_path.stat().st_mode & 0o777 == 0o600
            assert b"dsh-auth-" not in html, "Internal credentials must not reach the browser"

            def rpc(method, args):
                envelope = {
                    "type": "client-request", "rpcId": str(uuid.uuid4()),
                    "method": method, "payload": {"args": args},
                }
                status, data = fetch(f"/agent/api/{method}", key=key, body=envelope)
                assert status == 200, (method, status, data[:500])
                result = json.loads(data)["result"]
                assert result["ok"] is True, (method, result)
                return result.get("value")

            selection = verify_managed_catalog(rpc)
            created = rpc("session/create", {"request": {
                "cwd": str(root / "workspace"), "permissionPreset": "read-only",
            }})
            session_id = created["sessionId"]
            selected = rpc("session/selectModel", {"request": {
                "sessionId": session_id, **selection,
            }})
            assert selected["selected"]["provider"] == selection["provider"]
            assert selected["selected"]["model"] == selection["model"]
            rpc("agentPresets/select", {"agentId": session_id, "agentPreset": "standard"})
            tools = rpc("session/toolCatalog", {"request": {"sessionId": session_id}})["tools"]
            teamwork = {"team_task_create", "team_task_list", "team_task_get", "team_task_update"}
            assert all(tool.get("group") == "subagents" and not tool["required"] and not tool["enabled"]
                       for tool in tools if tool["name"] in teamwork)
            assert teamwork <= {tool["name"] for tool in tools}
            chosen = rpc("session/selectTools", {"request": {
                "sessionId": session_id, "subagentsEnabled": True,
                "tools": [tool["name"] for tool in tools if tool.get("group") == "subagents"],
            }})["tools"]
            assert teamwork <= set(chosen), ("Missing Team capabilities", sorted(teamwork - set(chosen)))
            for enabled in (True, False):
                rpc("agentTeams/setEnabled", {"agentId": session_id, "enabled": enabled})
                projection = rpc("session/projections", {"request": {"sessionId": session_id}})
                assert projection["values"]["agentTeam"]["enabled"] is enabled
            rpc("agentPresets/select", {"agentId": session_id, "agentPreset": "minimal"})
            library_result = {}
            if library_tools is not None:
                library_result["registered_library_tools"] = verify_library_tools(rpc, session_id, library_tools)
            renamed = rpc("session/rename", {"request": {"sessionId": session_id, "title": "隔离启动验证"}})
            assert renamed["title"] == "隔离启动验证"
            rows = rpc("session/list", {"request": {}})
            assert any(row.get("id") == session_id or row.get("sessionId") == session_id for row in rows["items"])
            rpc("session/history", {"request": {"address": {"kind": "session", "sessionId": session_id}, "maxMessages": 20}})
            searched = rpc("session/search", {"request": {"query": "隔离启动验证"}})
            assert searched["items"] == [] and searched["hasMore"] is False
            asyncio.run(verify_stream(key))
            print(json.dumps({"worker_smoke": "passed", "boot_seconds": boot_seconds,
                              "provider_inference_requests": 0,
                              **library_result,
                              "checks": ["entrypoint", "health", "auth", "html", "managed_catalog", "session_create", "select_model", "teamwork", "rename", "history", "search", "stream"]}))
        except Exception:
            print(log_path.read_text()[-18000:])
            for diagnostic in (root / "state" / "logs").glob("startup*.log"):
                print(diagnostic.read_text()[-18000:])
            raise
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)


if __name__ == "__main__":
    main()
