#!/usr/bin/env python3
"""Run the no-model release gates for Library and chat changes.

This gate is local and read-only. It uses isolated fixtures, the built static
directory, and the keyless Chromium surface. It never opens a production
database, uploads a PDF, starts a worker, or calls a model.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHECKS = json.loads(Path(__file__).with_name("library-gate-checks.json").read_text())
COMMIT_ID = re.compile(r"[a-f0-9]{40}")
RELEASE_TAG = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?")
BUILD_PATHS = (
    "src", "backend", "static", "agent-runtime", "wangh/dsh", "wangh/terminals",
    "wangh/open-terminal", "wangh/runtime", "wangh/deploy/upstreams.json",
    "package.json", "package-lock.json", "svelte.config.js", "vite.config.ts",
    "tsconfig.json", "tailwind.config.js", "postcss.config.js", "VERSION_NOTES.md",
    "scripts/browser-compat-entry.js", "scripts/build-browser-compat.mjs",
    "Dockerfile", "wangh/deploy/production/Dockerfile.runtime",
)
BACKEND_TESTS = [
    "backend/open_webui/test/unit/test_chat_deletion_routes.py",
    "backend/open_webui/test/unit/test_chat_move_files.py",
    "backend/open_webui/test/unit/test_file_cleanup.py",
    "backend/open_webui/test/unit/test_dsh_project_folders.py",
    "backend/open_webui/test/unit/test_dsh_model_contract.py",
    "backend/open_webui/test/unit/test_library_api.py",
    "backend/open_webui/test/unit/test_library_graph_analysis.py",
    "backend/open_webui/test/unit/test_library_group_publication.py",
    "backend/open_webui/test/unit/test_library_groups.py",
    "backend/open_webui/test/unit/test_library_guide_extraction.py",
    "backend/open_webui/test/unit/test_library_guide_geometry.py",
    "backend/open_webui/test/unit/test_library_guide_postgres.py",
    "backend/open_webui/test/unit/test_library_jobs.py",
    "backend/open_webui/test/unit/test_library_management.py",
    "backend/open_webui/test/unit/test_library_mcp.py",
    "backend/open_webui/test/unit/test_library_metadata.py",
    "backend/open_webui/test/unit/test_library_reference_abstracts.py",
    "backend/open_webui/test/unit/test_library_reference_coverage.py",
    "backend/open_webui/test/unit/test_library_retrieval_index.py",
    "backend/open_webui/test/unit/test_library_citation_style.py",
    "backend/open_webui/test/unit/test_library_tools.py",
]
FRONTEND_TESTS = [
    "src/lib/utils/libraryReferences.test.ts",
    "src/lib/utils/libraryGuide.test.ts",
    "src/lib/utils/libraryTranslation.test.ts",
    "src/lib/utils/chatActions.test.ts",
    "src/lib/apis/chats/index.test.ts",
]

IMAGE_COMPARISON = r"""
import filecmp
import json
import os
from pathlib import Path
import sys


def inventory(root, backend=False):
    files = {}
    for directory, subdirs, names in os.walk(root):
        directory = Path(directory)
        for name in sorted(subdirs + names):
            path = directory / name
            relative = path.relative_to(root)
            if backend and (
                relative.parts[:1] == ("data",)
                or relative.parts[:2] == ("open_webui", "test")
                or name in {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
                or path.suffix == ".pyc"
            ):
                if name in subdirs:
                    subdirs.remove(name)
                continue
            if path.is_symlink():
                files[relative] = ("symlink", os.readlink(path))
            elif path.is_file():
                files[relative] = ("file", path)
    return files


matches = True
for kind in ("build", "backend"):
    local_root = Path("/gate") / kind
    image_root = Path("/app") / kind
    if not local_root.is_dir() or not image_root.is_dir():
        raise SystemExit(f"Missing comparison directory for {kind}")
    local = inventory(local_root, backend=kind == "backend")
    image = inventory(image_root, backend=kind == "backend")
    if not local or not image:
        raise SystemExit(f"Empty comparison directory for {kind}")
    missing = sorted(local.keys() - image.keys())
    extra = image.keys() - local.keys()
    # Deployment overlays retain content-addressed files used by open browser tabs.
    retained = {path for path in extra if kind == "build" and path.parts[:2] == ("_app", "immutable")}
    unexpected = sorted(extra - retained)
    different = []
    for path in sorted(local.keys() & image.keys()):
        local_type, local_value = local[path]
        image_type, image_value = image[path]
        if local_type != image_type or (
            local_type == "file" and not filecmp.cmp(local_value, image_value, shallow=False)
        ) or (local_type == "symlink" and local_value != image_value):
            different.append(path)
    print(json.dumps({
        "tree": kind, "compared_files": len(local), "retained_static_files": len(retained),
        "missing": list(map(str, missing)), "unexpected": list(map(str, unexpected)),
        "different": list(map(str, different)),
    }))
    matches &= not (missing or unexpected or different)
release_hash, static_build_hash, version = sys.argv[1:]
local_manifest = json.loads(Path("/gate/build/webui-build.json").read_bytes())
image_manifest = json.loads(Path("/app/build/webui-build.json").read_bytes())
service_build_hash = os.environ.get("WEBUI_BUILD_HASH")
matches &= local_manifest == image_manifest and image_manifest["build_hash"] == static_build_hash
matches &= image_manifest["version"] == version and service_build_hash == release_hash
print(json.dumps({
    "candidate_manifest": image_manifest, "service_build_hash": service_build_hash,
    "expected_release_hash": release_hash, "expected_static_build_hash": static_build_hash,
    "matched": matches,
}))
raise SystemExit(0 if matches else 1)
"""


def run(name: str, command: list[str], env: dict[str, str], output: Path, *, input_text=None) -> dict:
    started = time.monotonic()
    with output.open("w") as stream:
        try:
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, check=False, timeout=300,
                                    input=input_text, text=True)
            exit_code = result.returncode
        except (OSError, subprocess.TimeoutExpired) as error:
            print(str(error), file=stream)
            exit_code = 1
    return {"name": name, "exit_code": exit_code,
            "seconds": round(time.monotonic() - started, 2), "log": str(output)}


def check_backend(python: str, env: dict[str, str], log: Path) -> dict:
    started = time.monotonic()
    container = f"wanglab-library-gate-postgres-{uuid.uuid4().hex}"
    with tempfile.TemporaryDirectory(prefix="wanglab-pg-", dir="/dev/shm") as temporary:
        socket_dir = Path(temporary) / "socket"
        # The enclosing directory stays private to the gate user.
        socket_dir.mkdir()
        socket_dir.chmod(0o777)
        try:
            subprocess.run([
                "docker", "run", "--detach", "--name", container, "--pull", "never",
                "--network", "none", "--read-only", "--user", "postgres",
                "--tmpfs", "/var/lib/postgresql/data:rw,mode=1777,size=128m",
                "--mount", f"type=bind,src={socket_dir},dst=/fixture-socket",
                "--entrypoint", "sh", "postgres:17", "-ec",
                "initdb -D /var/lib/postgresql/data/gate -A trust --encoding=UTF8 --locale=C && "
                "exec postgres -D /var/lib/postgresql/data/gate "
                "-c listen_addresses= -c unix_socket_directories=/fixture-socket "
                "-c cluster_name=wanglab-library-gate",
            ], cwd=ROOT, env=env, check=True, capture_output=True, text=True, timeout=30)
            deadline = time.monotonic() + 30
            while True:
                ready = subprocess.run([
                    "docker", "exec", container, "pg_isready", "-q", "-h", "/fixture-socket",
                ], cwd=ROOT, env=env, capture_output=True, timeout=5)
                if ready.returncode == 0:
                    break
                if time.monotonic() >= deadline:
                    startup = subprocess.run(["docker", "logs", container], cwd=ROOT, env=env,
                                             text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             timeout=10)
                    raise RuntimeError(f"The PostgreSQL guide fixture did not become ready\n{startup.stdout}")
                time.sleep(0.25)
            result = run("backend-unit", [python, "-m", "pytest", "-q", *BACKEND_TESTS],
                         {**env, "LIBRARY_GATE_POSTGRES_SOCKET": str(socket_dir)}, log)
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            details = getattr(error, "stderr", None) or str(error)
            log.write_text(f"{details}\n")
            result = {"name": "backend-unit", "exit_code": 1, "log": str(log)}
        finally:
            try:
                cleanup = subprocess.run(["docker", "rm", "--force", container], cwd=ROOT,
                                         env=env, capture_output=True, text=True, timeout=30)
                if cleanup.returncode and "No such container" not in cleanup.stderr:
                    raise RuntimeError(cleanup.stderr)
            except (OSError, subprocess.SubprocessError, RuntimeError) as error:
                with log.open("a") as stream:
                    print(f"PostgreSQL fixture cleanup failed: {error}", file=stream)
                result["exit_code"] = 1
    return {**result, "seconds": round(time.monotonic() - started, 2)}


def check_candidate(image: str, build_hash: str, static_build_hash: str, build_dir: Path, version: str,
                    env: dict[str, str], log: Path) -> dict:
    started = time.monotonic()
    try:
        repository, separator, tag = image.rpartition(":")
        if not repository or not separator or tag != build_hash or "@" in image:
            raise ValueError("Candidate image tag must match the expected build identity")
        result = subprocess.run(
            ["docker", "image", "inspect", image], cwd=ROOT, env=env, check=True,
            capture_output=True, text=True, timeout=30,
        )
        (info,) = json.loads(result.stdout)
        image_id = info["Id"]
        labels = info["Config"]["Labels"]
        if labels["org.opencontainers.image.revision"] != build_hash:
            raise ValueError("Candidate image revision does not match the expected build identity")
        if labels["org.opencontainers.image.version"] != version:
            raise ValueError("Candidate image version does not match the build manifest")
    except (OSError, subprocess.SubprocessError, TypeError, KeyError, ValueError) as error:
        log.write_text(f"{error}\n")
        return {"name": "build-source", "exit_code": 1,
                "seconds": round(time.monotonic() - started, 2), "log": str(log)}
    result = run("build-source", [
        "docker", "run", "--rm", "--interactive", "--pull", "never",
        "--read-only", "--network", "none", "--entrypoint", "python",
        "--mount", f"type=bind,src={build_dir.resolve()},dst=/gate/build,readonly",
        "--mount", f"type=bind,src={ROOT / 'backend'},dst=/gate/backend,readonly",
        image_id, "-", build_hash, static_build_hash, version,
    ], env, log, input_text=IMAGE_COMPARISON)
    return {**result, "image": image, "image_id": image_id}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=Path("/tmp/wanglab-library-release-gate.json"))
    parser.add_argument("--expected-build-hash", help="Expected source commit or versioned release tag")
    parser.add_argument("--expected-static-build-hash",
                        help="Build identity of retained static files for a tagged release (defaults to the release identity)")
    parser.add_argument("--candidate-image", help="Local tagged WebUI image for a versioned release")
    args = parser.parse_args()
    if args.expected_static_build_hash is not None and (
        not RELEASE_TAG.fullmatch(args.expected_build_hash or "") or not args.candidate_image
    ):
        parser.error("--expected-static-build-hash requires a versioned --expected-build-hash and --candidate-image")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.unlink(missing_ok=True)
    run_dir = args.output.parent / (args.output.stem + "-logs")
    run_dir.mkdir(parents=True, exist_ok=True)
    python = ROOT / ".venv/bin/python"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "backend")}
    env.pop("DATA_DIR", None)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    build_manifest = args.build_dir / "webui-build.json"
    try:
        artifact = json.loads(build_manifest.read_text())
        static_build_hash = artifact["build_hash"]
        split_identity = args.expected_static_build_hash is not None
        build_hash = args.expected_build_hash if split_identity else static_build_hash
        expected_static_build_hash = args.expected_static_build_hash if split_identity else args.expected_build_hash
        version = artifact.get("version")
        commit_static = isinstance(static_build_hash, str) and bool(COMMIT_ID.fullmatch(static_build_hash))
        tagged_static = isinstance(static_build_hash, str) and bool(RELEASE_TAG.fullmatch(static_build_hash))
        commit_build = not split_identity and commit_static
        tagged_build = (isinstance(build_hash, str) and bool(RELEASE_TAG.fullmatch(build_hash))
                        and args.expected_build_hash == build_hash and bool(args.candidate_image)
                        and isinstance(version, str) and bool(version))
        manifest_ok = (commit_build or (tagged_build and (commit_static or tagged_static))) and (
            expected_static_build_hash in (None, static_build_hash)
        )
    except (OSError, TypeError, ValueError, KeyError):
        build_hash = None
        static_build_hash = None
        manifest_ok = False
    results = [
        run("git-diff-check", ["git", "diff", "HEAD", "--check"], env, run_dir / "git-diff-check.log"),
        {"name": "build-manifest", "exit_code": 0 if manifest_ok else 1, "seconds": 0, "log": str(build_manifest)},
    ]
    if manifest_ok:
        source = (check_candidate(args.candidate_image, build_hash, static_build_hash, args.build_dir, version,
                                  env, run_dir / "build-source.log") if tagged_build else
                  run("build-source", ["git", "diff", "--exit-code", build_hash, "--", *BUILD_PATHS],
                      env, run_dir / "build-source.log"))
        results.extend([
            source,
            check_backend(str(python if python.exists() else Path(sys.executable)), env, run_dir / "backend.log"),
            run("frontend-unit", ["npm", "exec", "vitest", "run", *FRONTEND_TESTS], env, run_dir / "frontend.log"),
            run("chromium-surface", ["node", "wangh/deploy/acceptance/surface-lifecycle.mjs"], env, run_dir / "browser.log"),
        ])
    passed = set(CHECKS) == {item["name"] for item in results} and all(item["exit_code"] == 0 for item in results)
    record = {"head": head, "build_hash": build_hash, "static_build_hash": static_build_hash,
              "created_at": int(time.time()), "read_only": True, "results": results, "passed": passed}
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(args.output)
    print(json.dumps({"passed": record["passed"], "head": head,
                      "failed": [r["name"] for r in results if r["exit_code"]]}))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
