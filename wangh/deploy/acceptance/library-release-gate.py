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
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CHECKS = json.loads(Path(__file__).with_name("library-gate-checks.json").read_text())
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
    "backend/open_webui/test/unit/test_file_cleanup.py",
    "backend/open_webui/test/unit/test_dsh_project_folders.py",
    "backend/open_webui/test/unit/test_dsh_model_contract.py",
    "backend/open_webui/test/unit/test_library_api.py",
    "backend/open_webui/test/unit/test_library_graph_analysis.py",
    "backend/open_webui/test/unit/test_library_group_publication.py",
    "backend/open_webui/test/unit/test_library_groups.py",
    "backend/open_webui/test/unit/test_library_guide_extraction.py",
    "backend/open_webui/test/unit/test_library_guide_geometry.py",
    "backend/open_webui/test/unit/test_library_jobs.py",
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


def run(name: str, command: list[str], env: dict[str, str], output: Path) -> dict:
    started = time.monotonic()
    with output.open("w") as stream:
        try:
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, check=False, timeout=300)
            exit_code = result.returncode
        except (OSError, subprocess.TimeoutExpired) as error:
            print(str(error), file=stream)
            exit_code = 1
    return {"name": name, "exit_code": exit_code,
            "seconds": round(time.monotonic() - started, 2), "log": str(output)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=Path("/tmp/wanglab-library-release-gate.json"))
    parser.add_argument("--expected-build-hash", help="Use the immutable source hash used for the build when deployment metadata was committed afterwards")
    args = parser.parse_args()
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
        build_hash = artifact["build_hash"]
        manifest_ok = isinstance(build_hash, str) and bool(re.fullmatch(r"[a-f0-9]{40}", build_hash))
        manifest_ok = manifest_ok and (args.expected_build_hash is None or args.expected_build_hash == build_hash)
    except (OSError, TypeError, ValueError, KeyError):
        build_hash = None
        manifest_ok = False
    skill = ROOT / "backend/open_webui/utils/library/skills/ai_guide.md"
    frontmatter = skill.read_text().split("---", 2)
    version = re.search(r"^version:\s*([1-9][0-9]*)\s*$", frontmatter[1], re.M) if len(frontmatter) == 3 else None
    results = [
        run("git-diff-check", ["git", "diff", "HEAD", "--check"], env, run_dir / "git-diff-check.log"),
        {"name": "build-manifest", "exit_code": 0 if manifest_ok else 1, "seconds": 0, "log": str(build_manifest)},
        {"name": "guide-skill-version", "exit_code": 0 if version else 1, "seconds": 0, "log": str(skill)},
    ]
    if manifest_ok:
        results.extend([
            run("build-source", ["git", "diff", "--exit-code", build_hash, "--", *BUILD_PATHS], env, run_dir / "build-source.log"),
            run("backend-unit", [str(python if python.exists() else Path(sys.executable)), "-m", "pytest", "-q", *BACKEND_TESTS], env, run_dir / "backend.log"),
            run("frontend-unit", ["npm", "exec", "vitest", "run", *FRONTEND_TESTS], env, run_dir / "frontend.log"),
            run("chromium-surface", ["node", "wangh/deploy/acceptance/surface-lifecycle.mjs"], env, run_dir / "browser.log"),
        ])
    passed = set(CHECKS) == {item["name"] for item in results} and all(item["exit_code"] == 0 for item in results)
    record = {"head": head, "build_hash": build_hash, "guide_skill_version": int(version[1]) if version else None,
              "created_at": int(time.time()), "read_only": True, "results": results, "passed": passed}
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(args.output)
    print(json.dumps({"passed": record["passed"], "head": head,
                      "failed": [r["name"] for r in results if r["exit_code"]]}))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
