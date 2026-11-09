#!/usr/bin/env python3
"""Static build preflight: catch dependency-chain gaps before a Docker build.

Run from the repository root (no network, no Docker, no source writes):

    python3 wangh/deploy/preflight.py

Checks
1. Every DSH plugin named by the Wanglab runtime patch and the web-app presets
   is a dependency of the deployed runtime closure (`python/sdk-runtime`).
   The worker image ships only that closure, so a plugin missing there loads
   in a dev checkout but fails in the image.
2. `pnpm install --frozen-lockfile --lockfile-only --offline` succeeds, as the
   image build requires (ERR_PNPM_OUTDATED_LOCKFILE).
3. WebUI sources that import from `wangh/dsh/...` only reach files the
   `web-build` Docker stage copies (vite "Could not resolve").
4. Release version strings agree (package.json, Dockerfile BUILD_VERSION args).
5. Local test interpreter has the Terminals / Open Terminal dependencies that
   the runtime tests import (reported as a hint, never a failure).
"""

from __future__ import annotations

import glob
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("preflight needs PyYAML (use the project .venv python)")

ROOT = Path(__file__).resolve().parents[2]
DSH = ROOT / "wangh/dsh"
CLOSURE = "python/sdk-runtime"

errors: list[str] = []
hints: list[str] = []


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check_runtime_plugins() -> None:
    closure = load_json(DSH / CLOSURE / "package.json").get("dependencies", {})
    # Presets are resolved from the package that ships them, so its own
    # dependencies count as well as the closure's.
    web_app = load_json(DSH / "packages/bundle/web-app/package.json").get("dependencies", {})
    sources = [(ROOT / "wangh/runtime/wanglab.patch.yml", {})]
    sources += [(Path(p), web_app) for p in glob.glob(str(DSH / "packages/bundle/web-app/presets/*.patch.yml"))]
    pattern = re.compile(r"name:\s*['\"]?(@deepseek-ai/[a-z0-9-]+)")
    for source, owner_deps in sources:
        for name in sorted(set(pattern.findall(source.read_text(encoding="utf-8")))):
            if name not in closure and name not in owner_deps:
                errors.append(
                    f"[closure] {name} is used by {source.relative_to(ROOT)} but missing from "
                    f"wangh/dsh/{CLOSURE}/package.json dependencies"
                )


def check_lockfile() -> None:
    # pnpm resolves overrides, catalogs and peer links itself; ask it instead of
    # re-implementing its rules. --lockfile-only --offline writes nothing here.
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        hints.append("[lock] pnpm not on PATH; skipped the frozen-lockfile check")
        return
    result = subprocess.run(
        [pnpm, "install", "--frozen-lockfile", "--lockfile-only", "--offline", "--ignore-scripts"],
        cwd=DSH, capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        tail = "\n        ".join((result.stdout + result.stderr).strip().splitlines()[-8:])
        errors.append("[lock] wangh/dsh package.json files disagree with pnpm-lock.yaml "
                      "(the image uses --frozen-lockfile):\n        " + tail)


def check_webui_dsh_imports() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    stage = dockerfile.split("AS web-build", 1)[1].split("\nFROM ", 1)[0]
    copied = [m.rstrip("/") for m in re.findall(r"COPY (wangh/dsh/\S+)", stage)]
    pattern = re.compile(r"""from\s+['"]([./]+wangh/dsh/[^'"]+)['"]""")
    for source in list((ROOT / "src").rglob("*.svelte")) + list((ROOT / "src").rglob("*.ts")):
        if source.name.endswith((".test.ts", ".spec.ts")):
            continue
        for spec in pattern.findall(source.read_text(encoding="utf-8")):
            target = (source.parent / spec).resolve()
            rel = str(target.relative_to(ROOT))
            if not any(rel == c or rel.startswith(c + "/") for c in copied):
                errors.append(f"[web-build] {source.relative_to(ROOT)} imports {rel}, not copied by the web-build stage")
            elif not any(target.with_suffix(s).exists() or Path(str(target) + s).exists() for s in ("", ".ts", ".js", ".svelte")):
                errors.append(f"[web-build] {source.relative_to(ROOT)} imports missing file {rel}")


def check_versions() -> None:
    version = load_json(ROOT / "package.json")["version"]
    for dockerfile in ("Dockerfile",):
        for line_no, line in enumerate((ROOT / dockerfile).read_text(encoding="utf-8").splitlines(), 1):
            match = re.match(r"ARG BUILD_VERSION=(\S+)", line)
            if match and match.group(1) != version:
                errors.append(f"[version] {dockerfile}:{line_no} BUILD_VERSION={match.group(1)} != package.json {version}")


def check_test_interpreter() -> None:
    wanted = {"aiodocker", "aiosqlite", "croniter", "fakeredis", "watchfiles", "pypdf"}
    missing = sorted(m for m in wanted if importlib.util.find_spec(m) is None)
    if missing:
        hints.append(
            "[tests] this interpreter lacks " + ", ".join(missing) + "; install test-only deps outside the project env:\n"
            "        uv pip install --python .venv/bin/python --target /tmp/wanglab-test-deps "
            + " ".join(missing) + "\n        then run pytest with PYTHONPATH=/tmp/wanglab-test-deps"
        )


def main() -> int:
    for check in (check_runtime_plugins, check_lockfile, check_webui_dsh_imports, check_versions, check_test_interpreter):
        check()
    for hint in hints:
        print("hint:", hint)
    for error in errors:
        print("FAIL:", error)
    print(f"preflight: {len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
