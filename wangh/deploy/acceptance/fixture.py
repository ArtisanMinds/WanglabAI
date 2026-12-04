"""Prepare, run and remove a namespaced full OpenWebUI/DSH acceptance fixture.

Preparation writes only a new temporary directory. No production configuration,
database or named volume is read. The caller explicitly runs ``up`` and ``down``.
"""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
LABEL = "wanglabai.host-acceptance"
IMAGE_VERSION = "0.8.0-20261005-070020"


def run(*args, capture=True):
    return subprocess.run(args, check=True, text=True, capture_output=capture).stdout


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")
    path.chmod(0o600)


def mount(source, target, readonly=False):
    return {"type": "bind", "source": str(source), "target": target,
            "read_only": readonly, "bind": {"create_host_path": False}}


def read_manifest(state):
    if not state.is_relative_to(Path("/tmp")) or state.is_symlink():
        raise ValueError("Acceptance state must be a real directory beneath /tmp")
    manifest = json.loads((state / "manifest.json").read_text())
    namespace = manifest["namespace"]
    if not re.fullmatch(r"whaccept-[a-f0-9]{12}", namespace):
        raise ValueError("Invalid acceptance namespace")
    if manifest["state"] != str(state):
        raise ValueError("State location does not match the manifest")
    return manifest


def prepare(args):
    state = args.state
    if not state.is_relative_to(Path("/tmp")) or state.exists():
        raise ValueError("--state must be a new directory beneath /tmp")
    if args.live_agent_idle_minutes is not None and (
        args.live_agent_idle_minutes <= 0 or args.live_agent_reap_seconds <= 0
    ):
        raise ValueError("Fixture live-agent timeouts must be positive whole minutes and seconds")
    artifacts = args.dsh_artifacts.resolve(strict=True)
    build = args.web_artifacts.resolve(strict=True)
    if not (artifacts / "node_modules/@deepseek-ai/dsh/lib/bin.js").is_file():
        raise ValueError("--dsh-artifacts must be the deployed dsh-python-runtime-closure")
    if not (build / "index.html").is_file() or not (build / "webui-build.json").is_file():
        raise ValueError("Build the complete Svelte host before preparing acceptance")
    metadata = json.loads((build / "webui-build.json").read_text())
    namespace = "whaccept-" + secrets.token_hex(6)
    state.mkdir(mode=0o700, parents=True)
    for name in ("webui", "terminals", "worker", "worker-workspace", "agent", "evidence", "private"):
        (state / name).mkdir(mode=0o755 if name != "private" else 0o700)
    (state / "empty.env").touch(mode=0o644)
    web_snapshot = state / "web-build"
    run("cp", "-a", "--reflink=auto", str(build), str(web_snapshot))
    run("chmod", "-R", "a+rX", str(web_snapshot))
    # The deployed closure has all runtime peers in .pnpm. Reproduce the image's
    # public peer links in a private copy without changing its input permissions.
    runtime = state / "dsh-runtime"
    run("cp", "-a", "--reflink=auto", str(artifacts), str(runtime))
    run("chmod", "-R", "a+rX", str(runtime))
    for scope in ("deepseek-ai", "vscode", "wanglab-ai"):
        scope_dir = runtime / "node_modules" / ("@" + scope)
        scope_dir.mkdir(exist_ok=True)
        for package in (runtime / "node_modules/.pnpm").glob("@" + scope + "+*/node_modules/@" + scope + "/*"):
            link = scope_dir / package.name
            if (package / "package.json").is_file() and not link.exists() and not link.is_symlink():
                link.symlink_to(os.path.relpath(package, scope_dir))
    secret = secrets.token_urlsafe(32)
    terminal_key = secrets.token_urlsafe(32)
    dsh_key = secrets.token_urlsafe(32)
    web_image = "wanglabai:" + args.image_version
    worker_image = "wanglabai-dsh-worker:" + args.image_version
    executor_image = args.executor_image or "wanglabai-executor:" + args.image_version
    for image in (web_image, worker_image, executor_image):
        run("docker", "image", "inspect", "--format", "{{.Id}}", image)
    terminal_id = namespace + "-terminal"
    terminal_connection = [{"id": terminal_id, "name": "Acceptance Executor",
                            "url": "http://127.0.0.1:3000", "key": terminal_key,
                            "auth_type": "bearer", "enabled": True,
                            "config": {"agent_policy_enabled": True, "agent_policy_id": "default"}}]
    common = {"AGENT_RUNTIME_SECRET": secret, "AGENT_HARNESS_DSH_KEY": dsh_key,
              "AGENT_HARNESS_GATEWAY_URL": "http://webui:8080",
              "AGENT_MAX_CONCURRENT_JOBS_PER_USER": "2", "DSH_TELEMETRY_DISABLED": "1"}
    if args.live_agent_idle_minutes is not None:
        common.update({
            "WANGLAB_DSH_AGENT_IDLE_TIMEOUT_MINUTES": str(args.live_agent_idle_minutes),
            "WANGLAB_DSH_AGENT_REAP_INTERVAL_SECONDS": str(args.live_agent_reap_seconds),
        })
    webenv = {**common,
        "WANGLAB_ROLE": "control-plane", "DATA_DIR": "/fixture-data",
        "STATIC_DIR": "/fixture-data/static", "FONTS_DIR": "/fixture-data/static/fonts",
        "DATABASE_URL": "sqlite:////fixture-data/webui.db",
        "ENABLE_PERSISTENT_CONFIG": "true", "ENABLE_SIGNUP": "true",
        "ENABLE_INITIAL_ADMIN_SIGNUP": "true", "ENABLE_AGENT_RUNTIME": "true",
        "AGENT_RUNTIME_LOCAL_DISPATCH": "true", "AGENT_RUNTIME_LOCAL_CONCURRENCY": "2",
        "AGENT_RUNTIME_WORKER": "false", "AGENT_HARNESS_DSH_URLS": "http://worker:8000",
        "AGENT_HARNESS_PUBLIC_GATEWAY_URL": "http://webui:8080",
        "AGENT_RUNTIME_INTERNAL_URL": "http://127.0.0.1:8080/internal/v1",
        "AGENT_QUEUE_PREFIX": namespace, "REDIS_KEY_PREFIX": namespace,
        "REDIS_URL": "redis://redis:6379/0", "AGENT_REDIS_URL": "redis://redis:6379/0",
        "WEBSOCKET_REDIS_URL": "redis://redis:6379/0",
        "AGENT_DEFAULT_TERMINAL_ID": terminal_id, "AGENT_TERMINAL_POLICY_ID": "default",
        "AGENT_TERMINAL_IMAGE": executor_image, "AGENT_TERMINAL_POLICY_AUTOCONFIGURE": "true",
        "AGENT_USER_CPU_CORES": "2", "AGENT_USER_MEMORY_BYTES": str(2 * 1024**3),
        "AGENT_WORKSPACE_HARD_QUOTA": "0", "AGENT_WORKSPACE_QUOTA_BYTES": str(512 * 1024**2),
        "TERMINALS_HOST": "127.0.0.1", "TERMINALS_PORT": "3000", "TERMINALS_BACKEND": "docker",
        "TERMINALS_ENABLE_UI": "false", "TERMINALS_DATABASE_URL": "sqlite+aiosqlite:////app/data/terminals.db",
        "TERMINALS_API_KEY": terminal_key, "TERMINALS_DOCKER_NETWORK": namespace,
        "TERMINALS_INSTANCE_NAMESPACE": namespace, "TERMINALS_IMAGE": executor_image,
        "TERMINALS_DOCKER_DATA_DIR": str(state / "agent/terminals"),
        "TERMINALS_AGENT_DATA_DIR": str(state / "agent"),
        "TERMINALS_AGENT_WORKSPACE_DIR": str(state / "agent/workspaces"),
        "TERMINALS_AGENT_WORKSPACE_QUOTA_MODE": "off", "TERMINALS_AGENT_REQUIRE_SATA": "false",
        "TERMINALS_AGENT_CONTAINER_UID": "1000", "TERMINALS_AGENT_CONTAINER_GID": "1000",
        "TERMINALS_AGENT_CGROUP_PARENT": "", "TERMINALS_IDLE_TIMEOUT_MINUTES": "0",
        "TERMINAL_SERVER_CONNECTIONS": json.dumps(terminal_connection),
        "ENABLE_OPENAI_API": "true", "OPENAI_API_BASE_URL": "http://mock:8000/v1",
        "OPENAI_API_KEY": "acceptance-only", "DEFAULT_MODELS": "gpt-4o-mini",
        "CREDIT_DEFAULT_CREDIT": "1000", "ENABLE_OLLAMA_API": "false",
        "WANGLAB_ENFORCE_NEW_API_CONFIG": "false", "OFFLINE_MODE": "true",
        "WEBUI_SECRET_KEY": secrets.token_urlsafe(32), "WEBUI_URL": "http://webui:8080",
        "WEBUI_AUTH_COOKIE_SECURE": "false", "WEBUI_SESSION_COOKIE_SECURE": "false",
        "CORS_ALLOW_ORIGIN": "*", "PORT": "8080", "UVICORN_WORKERS": "1",
        "ENABLE_ADMIN_CHAT_ACCESS": "false", "ENABLE_ADMIN_EXPORT": "false",
        "BUILD_HASH": metadata["build_hash"], "WEBUI_BUILD_HASH": metadata["build_hash"],
        "ENABLE_VERSION_UPDATE_CHECK": "false", "DO_NOT_TRACK": "true",
    }
    runtime_source = state / "runtime-source"
    shutil.copytree(REPO / "wangh/runtime", runtime_source)
    # Checkout runtime files are deliberately private to the host account.
    # Give only this isolated copy permissions readable by the container user.
    runtime_source.chmod(0o755)
    for path in runtime_source.rglob("*"):
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() else 0o644)
    (runtime_source / "node_modules").symlink_to("/opt/dsh-runtime/node_modules")
    backend_source = state / "backend-source"
    shutil.copytree(REPO / "backend/open_webui", backend_source,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    run("chmod", "-R", "a+rX", str(backend_source))
    webmounts = [mount(backend_source, "/app/backend/open_webui", True),
                 mount(state / "webui", "/fixture-data"), mount(web_snapshot, "/app/build", True),
                 mount(state / "terminals", "/app/data"), mount(state / "agent", str(state / "agent")),
                 mount("/var/run/docker.sock", "/var/run/docker.sock"),
                 mount(state / "empty.env", "/app/.env", True),
                 mount(runtime_source / "unified-entrypoint.sh", "/app/unified-entrypoint.sh", True),
                 mount(REPO / "wangh/terminals/terminals", "/usr/local/lib/python3.12/site-packages/terminals", True),
                 mount(runtime_source / "terminals_backend.py", "/usr/local/lib/python3.12/site-packages/terminals/backends/docker.py", True),
                 mount(runtime_source / "terminals_proxy.py", "/usr/local/lib/python3.12/site-packages/terminals/routers/proxy.py", True)]
    worker_mounts = [mount(runtime, "/opt/dsh-runtime", True),
                     mount(state / "worker", "/home/user/.wangh"),
                     mount(state / "worker-workspace", "/home/user/workspace"),
                     mount(runtime_source, "/opt/wangh", True),
                     mount(runtime_source / "dsh-worker-entrypoint.sh", "/app/dsh-worker-entrypoint.sh", True)]
    labels = {LABEL: namespace}
    compose = {"name": namespace, "services": {
        "redis": {"image": "redis:7-alpine", "container_name": namespace + "-redis", "labels": labels,
                  "command": ["redis-server", "--save", "", "--appendonly", "no"],
                  "networks": {"isolated": {"aliases": ["redis"]}}},
        "mock": {"image": web_image, "container_name": namespace + "-mock", "labels": labels,
                 "entrypoint": ["python3", "/fixture/mock-provider.py"],
                 "environment": {"MOCK_CHUNK_DELAY_MS": str(args.mock_chunk_delay_ms)},
                 "volumes": [mount(HERE / "mock-provider.py", "/fixture/mock-provider.py", True)],
                 "networks": {"isolated": {"aliases": ["mock"]}}},
        "worker": {"image": worker_image, "container_name": namespace + "-worker", "labels": labels,
                   "user": "0:0", "environment": common, "volumes": worker_mounts,
                   "entrypoint": ["/bin/sh", "-c", "chown 1000:1000 /home/user/.wangh /home/user/workspace && exec setpriv --reuid=1000 --regid=1000 --init-groups /bin/bash /app/dsh-worker-entrypoint.sh"],
                   "networks": {"isolated": {"aliases": ["worker"]}}},
        "webui": {"image": web_image, "container_name": namespace + "-webui", "labels": labels,
                  "user": "0:0", "environment": webenv, "volumes": webmounts,
                  "entrypoint": ["/usr/bin/tini", "--", "/bin/bash", "-c", "chown -R 1000:1000 /fixture-data && exec /bin/bash /app/unified-entrypoint.sh"],
                  "networks": {"isolated": {"aliases": ["webui"]}}}},
        "networks": {"isolated": {"name": namespace, "internal": True, "labels": labels}}}
    write_json(state / "compose.json", compose)
    manifest = {"namespace": namespace, "state": str(state), "production_data_used": False,
                "build": metadata, "images": {"webui": web_image, "worker": worker_image, "executor": executor_image},
                "dsh_input": str(artifacts), "web_input": str(build)}
    if args.live_agent_idle_minutes is not None:
        manifest["live_agent_idle_seconds"] = args.live_agent_idle_minutes * 60
        manifest["live_agent_reap_seconds"] = args.live_agent_reap_seconds
    write_json(state / "manifest.json", manifest)
    print(json.dumps({"prepared": str(state), "namespace": namespace, "published_ports": [],
                      "next": ".venv/bin/python wangh/deploy/acceptance/fixture.py up --state " + str(state)}))


def compose_command(state, *args):
    manifest = read_manifest(state)
    config = json.loads((state / "compose.json").read_text())
    if config["name"] != manifest["namespace"]:
        raise ValueError("Compose namespace mismatch")
    for service in config["services"].values():
        if service.get("ports") or service["labels"].get(LABEL) != manifest["namespace"]:
            raise ValueError("Only unexposed acceptance containers may be started")
    return run("docker", "compose", "--env-file", str(state / "empty.env"),
               "-p", manifest["namespace"], "-f", str(state / "compose.json"), *args, capture=False)


def origin_for(state):
    manifest = read_manifest(state)
    info = json.loads(run("docker", "inspect", manifest["namespace"] + "-webui"))[0]
    if info["Config"]["Labels"].get(LABEL) != manifest["namespace"]:
        raise ValueError("WebUI container label mismatch")
    address = info["NetworkSettings"]["Networks"][manifest["namespace"]]["IPAddress"]
    return "http://" + address + ":8080"


def request(origin, path, data=None, token=None, timeout=20):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(origin + path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
    with urlopen(req, timeout=timeout) as response:
        return json.load(response)


def up(state):
    compose_command(state, "up", "-d", "--pull", "never")
    origin = origin_for(state)
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        try:
            request(origin, "/health")
            break
        except (URLError, TimeoutError):
            time.sleep(1)
    else:
        raise RuntimeError("Fixture WebUI did not become ready; inspect namespaced container logs")
    identity_path = state / "private/identity.json"
    if identity_path.exists():
        identity = json.loads(identity_path.read_text())
        identity["origin"] = origin
        write_json(identity_path, identity)
    print(json.dumps({"origin": origin, "state": str(state), "ready": True}))


def seed_folder(identity):
    name = "Acceptance workspace"
    folders = request(identity["origin"], "/api/v1/folders/", token=identity["token"])
    folder = next((item for item in folders if item["name"] == name and not item.get("parent_id")), None)
    if folder is None:
        folder = request(identity["origin"], "/api/v1/folders/", {"name": name}, identity["token"])
    identity.update(folderId=folder["id"], folderName=folder["name"])


def seed_assembled_current(state, identity):
    manifest = read_manifest(state)
    if identity.get("fixtureOnly") is not True or identity.get("namespace") != manifest["namespace"]:
        raise ValueError("Assembled cases require this fixture's private identity")
    if identity["origin"] != origin_for(state):
        raise ValueError("Assembled cases must use the verified fixture container origin")
    identity_path = state / "private/identity.json"
    cases = identity.setdefault("assembledCases", {
        "searchQuery": "assembled-current-private", "nativeChats": [],
    })
    if manifest.get("live_agent_idle_seconds"):
        cases["idleTimeoutSeconds"] = manifest["live_agent_idle_seconds"]
    now = int(time.time())

    def create(title, marker, folder_id):
        prompt_id, answer_id = "fixture-user", "fixture-answer"
        messages = {
            prompt_id: {"id": prompt_id, "role": "user", "content": cases["searchQuery"],
                        "parentId": None, "childrenIds": [answer_id], "timestamp": now},
            answer_id: {"id": answer_id, "role": "assistant", "content": marker,
                        "parentId": prompt_id, "childrenIds": [], "timestamp": now + 1,
                        "model": identity["modelId"], "done": True},
        }
        saved = request(identity["origin"], "/api/v1/chats/new", {
            "chat": {"title": title, "models": [identity["modelId"]],
                     "history": {"currentId": answer_id, "messages": messages},
                     "messages": list(messages.values())},
            "folder_id": folder_id,
        }, identity["token"])
        return {"id": saved["id"], "title": title, "marker": marker}

    native_cases = [
        ("Assembled current old execution", "assembled-current-private native-one-history", None),
        ("Assembled current folder conversation", "assembled-current-private native-two-history", identity["folderId"]),
    ]
    for index, (title, marker, folder_id) in enumerate(native_cases):
        if len(cases["nativeChats"]) <= index:
            cases["nativeChats"].append(create(title, marker, folder_id))
            write_json(identity_path, identity)
        item = cases["nativeChats"][index]
        if not item.get("sessionId"):
            opened = request(identity["origin"],
                f"/api/v1/wanglab/dsh/chats/{item['id']}/_wangh/import-history", {}, identity["token"], timeout=60)
            binding = opened["workspace"]
            if binding.get("chatId") != item["id"] or not str(binding.get("root", "")).startswith("/"):
                raise ValueError("Imported fixture history has no matching original workspace")
            item.update(sessionId=binding["sessionId"], root=binding["root"], folderId=binding.get("folderId"))
            write_json(identity_path, identity)
    if "legacyChat" not in cases:
        cases["legacyChat"] = create("Assembled current legacy snapshot",
            "assembled-current-private legacy-readonly-history", None)
        write_json(identity_path, identity)
    if "sharedFile" not in cases:
        root = cases["nativeChats"][0]["root"].rstrip("/")
        text = "---\nfixture: isolated\n---\n# Original execution notes\n\nOriginal shared file marker.\n\n**Same source** across folder conversations.\n"
        files = [
            {"name": "notes.md", "text": text, "heading": "Original execution notes", "marker": "Original shared file marker."},
            {"name": "README.md", "text": "# Original execution README\n\nSecond original fixture file.\n", "heading": "Original execution README", "marker": "Second original fixture file."},
        ]
        for file in files:
            file["absolutePath"] = f"{root}/{file['name']}"
            # Saving edits opens an existing file; create the fixture through
            # the same exclusive create entry used by the Files panel first.
            boundary = "fixture-" + secrets.token_hex(12)
            body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                    f"filename=\"{file['name']}\"\r\nContent-Type: text/plain\r\n\r\n"
                    f"\r\n--{boundary}--\r\n").encode()
            create_request = Request(
                identity["origin"] + f"/api/v1/wanglab/dsh/chats/{cases['nativeChats'][0]['id']}/_wangh/workspace/create",
                data=body, headers={"Authorization": "Bearer " + identity["token"],
                                    "Content-Type": f"multipart/form-data; boundary={boundary}"})
            try:
                with urlopen(create_request, timeout=60) as response:
                    response.read()
            except HTTPError as error:
                if error.code != 409:
                    raise
            request(identity["origin"],
                f"/api/v1/wanglab/dsh/chats/{cases['nativeChats'][0]['id']}/_wangh/workspace/write",
                {"path": file["absolutePath"], "content": file["text"]}, identity["token"], timeout=60)
        cases["sharedFile"] = {**files[0], "extraNames": [files[1]["name"]]}
        cases["sharedFiles"] = files
        write_json(identity_path, identity)


def seed(state, case=None):
    manifest = read_manifest(state)
    identity_path = state / "private/identity.json"
    if identity_path.exists():
        identity = json.loads(identity_path.read_text())
        identity["origin"] = origin_for(state)
        seed_folder(identity)
        write_json(identity_path, identity)
        if case == "assembled-current":
            seed_assembled_current(state, identity)
        print(json.dumps({"identity_file": str(identity_path), "reused": True, "folder_seeded": True}))
        return
    origin = origin_for(state)
    user = request(origin, "/api/v1/auths/signup", {
        "email": manifest["namespace"] + "@example.com", "name": "Host Acceptance",
        "password": "Fixture!" + secrets.token_urlsafe(24)})
    token = user["token"]
    model = {"id": "gpt-4o-mini", "name": "Acceptance Chat", "catalogProvider": "openai",
             "contextWindow": 128000, "maxTokens": 16384}
    request(origin, "/openai/config/update", {
        "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": ["http://mock:8000/v1"],
        "OPENAI_API_KEYS": ["acceptance-only"],
        "OPENAI_API_CONFIGS": {"0": {"enable": True, "api_type": "openai", "models": [model]}}}, token)
    request(origin, "/api/v1/models/create", {
        "id": "gpt-4o-mini", "name": "Acceptance Chat", "base_model_id": None,
        "params": {}, "meta": {"description": "Local deterministic host acceptance model",
            "catalogProvider": "openai", "catalogModelId": "gpt-4o-mini",
            "max_context_tokens": 128000, "max_output_tokens": 16384,
            "capabilities": {"text": True, "vision": True, "output_text": True}}}, token)
    identity = {"origin": origin, "token": token, "userId": user["id"],
                               "namespace": manifest["namespace"], "fixtureOnly": True,
                               "modelLabel": "Acceptance Chat", "modelId": "gpt-4o-mini",
                               "prompt": "host-acceptance-marker prompt",
                               "replyMarker": "Host acceptance reply.", "streamingMarker": "Inline formula:"}
    seed_folder(identity)
    write_json(identity_path, identity)
    if case == "assembled-current":
        seed_assembled_current(state, identity)
    print(json.dumps({"identity_file": str(identity_path), "origin": origin,
                      "model": "Acceptance Chat", "real_provider_calls": False}))


def down(state):
    manifest = read_manifest(state)
    namespace = manifest["namespace"]
    # Stop WebUI first so it cannot recreate a fixture executor during cleanup.
    compose_command(state, "stop", "webui")
    executors = run("docker", "ps", "-aq", "--filter", "label=openwebui.com/terminal-namespace=" + namespace).split()
    for identifier in executors:
        info = json.loads(run("docker", "inspect", identifier))[0]
        if info["Config"]["Labels"].get("openwebui.com/terminal-namespace") != namespace:
            raise ValueError("Executor cleanup label mismatch")
        run("docker", "rm", "-f", identifier)
    compose_command(state, "down")
    remaining = run("docker", "ps", "-aq", "--filter", "label=" + LABEL + "=" + namespace).split()
    write_json(state / "evidence/cleanup.json", {"namespace": namespace, "remaining_containers": remaining,
               "removed_executors": len(executors), "private_state_retained": True})
    print(json.dumps({"namespace": namespace, "remaining_containers": remaining,
                      "state_retained_for_evidence": str(state)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "up", "seed", "down", "origin"))
    parser.add_argument("--state", type=lambda value: Path(value).absolute(), required=True)
    parser.add_argument("--dsh-artifacts", type=Path)
    parser.add_argument("--web-artifacts", type=Path, default=REPO / "build")
    parser.add_argument("--image-version", default=IMAGE_VERSION)
    parser.add_argument("--executor-image")
    parser.add_argument("--mock-chunk-delay-ms", type=int, default=150)
    parser.add_argument("--case", choices=("assembled-current",))
    parser.add_argument("--live-agent-idle-minutes", type=int)
    parser.add_argument("--live-agent-reap-seconds", type=int, default=1)
    args = parser.parse_args()
    if args.command == "prepare":
        if args.dsh_artifacts is None:
            parser.error("prepare requires --dsh-artifacts")
        prepare(args)
    elif args.command == "up":
        up(args.state)
    elif args.command == "seed":
        seed(args.state, args.case)
    elif args.command == "origin":
        print(origin_for(args.state))
    else:
        down(args.state)


if __name__ == "__main__":
    main()
