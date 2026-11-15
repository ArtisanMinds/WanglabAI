"""The version contract must not destroy unsaved state in resident old pages."""
import importlib.util
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from open_webui.utils.client_release import client_release_response, frontend_release_metadata


@pytest.mark.parametrize("client_build", [None, "", "  "])
def test_unnegotiated_pages_keep_truthful_release_without_reload_fields(client_build):
    response = client_release_response("new-version", "new-deployment", "new-build", client_build)
    assert {key: response[key] for key in ("version", "deployment_id", "build_hash")} == {
        "version": None, "deployment_id": None, "build_hash": None,
    }
    assert response["release"] == {
        "version": "new-version", "deployment_id": "new-deployment", "build_hash": "new-build",
    }
    assert response["dsh_wire_version"] == "rc1"


@pytest.mark.parametrize("client_build", ["previous-build", "new-build"])
def test_negotiated_clients_and_deployment_checks_receive_real_release(client_build):
    response = client_release_response("new-version", "new-deployment", "new-build", client_build)
    assert response["release"] == {
        key: response[key] for key in ("version", "deployment_id", "build_hash")
    } == {"version": "new-version", "deployment_id": "new-deployment", "build_hash": "new-build"}
    assert response["dsh_wire_version"] == "rc1"


@pytest.mark.parametrize("client_build", [None, "frontend-old", "frontend-current"])
def test_backend_patch_compares_browser_artifacts_without_masking_real_deployment(tmp_path, client_build):
    (tmp_path / "webui-build.json").write_text(json.dumps({
        "version": "0.9.0", "build_hash": "frontend-current",
    }))
    frontend = frontend_release_metadata(tmp_path)
    first = client_release_response("0.9.0", "backend-1", "backend-1", client_build,
        frontend_release=frontend)
    second = client_release_response("0.9.0", "backend-2", "backend-2", client_build,
        frontend_release=frontend)
    for key in ("version", "deployment_id", "build_hash"):
        assert first[key] == second[key] == (frontend[key] if client_build else None)
    assert second["release"]["build_hash"] == "backend-2"
    assert second["dsh_wire_version"] == "rc1"
    if client_build == "frontend-old":
        assert second["build_hash"] != client_build
    elif client_build == "frontend-current":
        assert second["build_hash"] == client_build


@pytest.mark.parametrize("content", [None, "broken", "null", "[]", '{}',
    '{"version":"0.9.0","build_hash":""}'])
def test_missing_or_invalid_frontend_manifest_falls_back_to_release(tmp_path, content):
    if content is not None:
        (tmp_path / "webui-build.json").write_text(content)
    frontend = frontend_release_metadata(tmp_path)
    assert frontend is None
    response = client_release_response("0.9.0", "backend", "backend", "client",
        frontend_release=frontend)
    assert response["build_hash"] == "backend"


@pytest.mark.parametrize("frontend_release", [None,
    {"version": "new-version", "deployment_id": "unchanged-ui", "build_hash": "unchanged-ui"}])
def test_deployment_verifies_negotiated_real_release(monkeypatch, frontend_release):
    """Run the actual container-side probe without starting Docker or HTTP."""
    path = Path(__file__).resolve().parents[4] / "wangh/deploy/production/update-when-idle.py"
    spec = importlib.util.spec_from_file_location("release_idle_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    release = {
        "version": "new-version", "build_hash": "new-build",
        "images": {"webui": {"id": "webui-image"}, "worker": {"id": "worker-image"}},
    }
    inspected = []

    def urlopen(request, timeout):
        assert request.full_url == "http://127.0.0.1:8080/api/version"
        assert timeout == 5
        assert request.get_header("X-wanglab-client-build") == release["build_hash"]
        return io.BytesIO(json.dumps(client_release_response(
            release["version"], release["build_hash"], release["build_hash"],
            request.get_header("X-wanglab-client-build"),
            frontend_release=frontend_release,
        )).encode())

    def command_json(command, program=None):
        assert program is None
        if command[:2] == ["docker", "inspect"]:
            name = command[2]
            inspected.append(name)
            role = "webui" if name == "wanglabai-webui" else "worker"
            return [{"Image": release["images"][role]["id"],
                     "State": {"Health": {"Status": "healthy"}}}]
        assert command[:5] == ["docker", "exec", "wanglabai-webui", "python3", "-c"]
        output = io.StringIO()
        with redirect_stdout(output):
            exec(command[5], {})
        return json.loads(output.getvalue())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(module, "command_json", command_json)
    assert module.verify_deployment(release)["build_hash"] == release["build_hash"]
    assert inspected == ["wanglabai-webui", *[f"wanglabai-dsh-worker-{i}" for i in range(1, 5)]]
