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
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BACKEND_TESTS = [
    "backend/open_webui/test/unit/test_chat_deletion_routes.py",
    "backend/open_webui/test/unit/test_file_cleanup.py",
    "backend/open_webui/test/unit/test_dsh_project_folders.py",
    "backend/open_webui/test/unit/test_dsh_model_contract.py",
    "backend/open_webui/test/unit/test_library_api.py",
    "backend/open_webui/test/unit/test_library_graph_analysis.py",
    "backend/open_webui/test/unit/test_library_mcp.py",
    "backend/open_webui/test/unit/test_library_metadata.py",
    "backend/open_webui/test/unit/test_library_reference_abstracts.py",
    "backend/open_webui/test/unit/test_library_citation_style.py",
    "backend/open_webui/test/unit/test_library_tools.py",
]
FRONTEND_TESTS = [
    "src/lib/utils/libraryReferences.test.ts",
    "src/lib/utils/libraryTranslation.test.ts",
    "src/lib/utils/chatActions.test.ts",
    "src/lib/apis/chats/index.test.ts",
]


def run(name: str, command: list[str], env: dict[str, str], output: Path) -> dict:
    started = time.monotonic()
    with output.open("w") as stream:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                                stderr=subprocess.STDOUT, check=False)
    return {"name": name, "exit_code": result.returncode,
            "seconds": round(time.monotonic() - started, 2), "log": str(output)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, default=Path("/tmp/wanglab-library-release-gate.json"))
    parser.add_argument("--expected-build-hash", help="Use the immutable source hash used for the build when deployment metadata was committed afterwards")
    parser.add_argument("--skip-browser", action="store_true")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    run_dir = args.output.parent / (args.output.stem + "-logs")
    run_dir.mkdir(parents=True, exist_ok=True)
    python = ROOT / ".venv/bin/python"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "backend")}
    playwright = ROOT / "wangh/dsh/node_modules/.pnpm/playwright-core@1.61.1/node_modules"
    if playwright.is_dir():
        env["NODE_PATH"] = str(playwright)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    results = [
        run("git-diff-check", ["git", "diff", "--check"], env, run_dir / "git-diff-check.log"),
        run("backend-unit", [str(python if python.exists() else Path(sys.executable)), "-m", "pytest", "-q", *BACKEND_TESTS], env, run_dir / "backend.log"),
        run("frontend-unit", ["npm", "exec", "vitest", "run", *FRONTEND_TESTS], env, run_dir / "frontend.log"),
    ]
    if not args.skip_browser:
        results.append(run("chromium-surface", ["node", "wangh/deploy/acceptance/surface-lifecycle.mjs"],
                           env, run_dir / "browser.log"))
    build_manifest = args.build_dir / "webui-build.json"
    expected = args.expected_build_hash or head
    try:
        manifest_ok = json.loads(build_manifest.read_text())["build_hash"] == expected
    except (FileNotFoundError, ValueError, KeyError):
        manifest_ok = False
    results.append({"name": "build-manifest", "exit_code": 0 if manifest_ok else 1,
                    "seconds": 0, "log": str(build_manifest)})
    skill = ROOT / "backend/open_webui/utils/library/skills/ai_guide.md"
    skill_ok = "version: 22" in skill.read_text()
    results.append({"name": "guide-skill-version", "exit_code": 0 if skill_ok else 1,
                    "seconds": 0, "log": str(skill)})
    record = {"head": head, "expected_build_hash": expected, "created_at": int(time.time()), "read_only": True,
              "results": results, "passed": all(item["exit_code"] == 0 for item in results)}
    args.output.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"passed": record["passed"], "head": head,
                      "failed": [r["name"] for r in results if r["exit_code"]]}))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
