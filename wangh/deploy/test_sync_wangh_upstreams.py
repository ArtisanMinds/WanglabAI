#!/usr/bin/env python3
"""Focused, network-free checks for the WangH source synchronizer."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("sync-wangh-upstreams.py")
SPEC = importlib.util.spec_from_file_location("wangh_sync", MODULE_PATH)
assert SPEC and SPEC.loader
SYNC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SYNC)


class SyncHelpersTest(unittest.TestCase):
    def test_generated_path_rules_are_shared_by_fingerprint(self) -> None:
        self.assertTrue(SYNC.excluded_path(Path("packages/core/lib/index.js"), ["**/lib/"]))
        self.assertTrue(SYNC.excluded_path(Path(".venv/bin/python"), [".venv/"]))
        self.assertTrue(
            SYNC.excluded_path(
                Path("packages/foo/generated/schema.json"),
                ["packages/foo/generated/"],
            )
        )
        self.assertTrue(
            SYNC.excluded_path(
                Path("packages/foo/.generated-run/schema.json"),
                ["packages/**/.generated-*/"],
            )
        )
        self.assertFalse(SYNC.excluded_path(Path("packages/core/src/index.ts"), ["**/lib/"]))

    def test_excluded_files_do_not_enter_apply_or_overlay_patches(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="wangh-sync-exclude-test-", dir=SYNC.ROOT / "wangh" / "deploy"))
        upstream = root / "upstream"
        destination = root / "destination"
        cache = root / "cache"
        try:
            subprocess.run(["git", "init", "-q", str(upstream)], check=True)
            (upstream / "package.json").write_text('{"version":"1"}\n', encoding="utf-8")
            (upstream / "tracked.txt").write_text("base\n", encoding="utf-8")
            generated = upstream / "packages" / "tests" / ".generated-schema"
            generated.mkdir(parents=True)
            (generated / "schema.mjs").write_text("generated\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(upstream), "add", "-A"], check=True)
            subprocess.run(
                ["git", "-C", str(upstream), "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base"],
                check=True,
            )
            base = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True).strip()
            shutil.copytree(upstream, destination, ignore=shutil.ignore_patterns(".git"))
            spec = {
                "upstream_url": str(upstream),
                "tracking_ref": "refs/heads/master",
                "commit": base,
                "version": "1",
                "version_file": "package.json",
                "version_format": "json",
                "destination": str(destination.relative_to(SYNC.ROOT)),
                "patch_level": "test",
                "exclude": ["**/.generated-*"],
            }
            result = SYNC.merge_source("exclude", spec, cache, None)
            self.assertNotIn("schema.mjs", "\n".join(SYNC.patch_paths(result["local_patch"])))
            self.assertNotIn("schema.mjs", "\n".join(SYNC.patch_paths(result["patch_file"].read_bytes())))
            result["patch_file"].unlink(missing_ok=True)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_git_pathspec_excludes_descendants_of_slashless_directory_rule(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="wangh-sync-pathspec-test-", dir=SYNC.ROOT / "wangh" / "deploy"))
        try:
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            for relative in (
                "packages/foo/generated/schema.json",
                "packages/foo/generated/deep/index.js",
                "packages/foo/keep.ts",
                "packages/foo/vendor/node_modules/pkg/index.js",
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(relative + "\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            subprocess.run(
                [
                    "git", "-C", str(root), "-c", "user.name=test",
                    "-c", "user.email=test@example.invalid", "commit", "-qm", "base",
                ],
                check=True,
            )
            listed = subprocess.check_output(
                ["git", "-C", str(root), "ls-files", *SYNC.git_diff_pathspec(["packages/foo/generated"])],
                text=True,
            ).splitlines()
            self.assertEqual(
                listed,
                [
                    "packages/foo/keep.ts",
                    "packages/foo/vendor/node_modules/pkg/index.js",
                ],
            )

            component_listed = subprocess.check_output(
                ["git", "-C", str(root), "ls-files", *SYNC.git_diff_pathspec(["node_modules/"])],
                text=True,
            ).splitlines()
            self.assertNotIn(
                "packages/foo/vendor/node_modules/pkg/index.js",
                component_listed,
            )
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_three_way_merge_keeps_local_overlay_and_upstream_change(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="wangh-sync-test-", dir=SYNC.ROOT / "wangh" / "deploy"))
        upstream = root / "upstream"
        destination = root / "destination"
        cache = root / "cache"
        try:
            subprocess.run(["git", "init", "-q", str(upstream)], check=True)
            (upstream / "package.json").write_text('{"version":"1"}\n', encoding="utf-8")
            (upstream / "tracked.txt").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(upstream), "add", "-A"], check=True)
            subprocess.run(
                ["git", "-C", str(upstream), "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base"],
                check=True,
            )
            base = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True).strip()
            (upstream / "tracked.txt").write_text("upstream\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(upstream), "commit", "-qam", "upstream"], check=True)
            target = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True).strip()
            shutil.copytree(upstream, destination, ignore=shutil.ignore_patterns(".git"))
            # The checked-out Wanglab tree is still based on the locked commit;
            # the remote target above is intentionally one commit ahead.
            (destination / "tracked.txt").write_text("base\n", encoding="utf-8")
            (destination / "local.txt").write_text("local\n", encoding="utf-8")
            spec = {
                "upstream_url": str(upstream),
                "tracking_ref": "refs/heads/master",
                "commit": base,
                "version": "1",
                "version_file": "package.json",
                "version_format": "json",
                "destination": str(destination.relative_to(SYNC.ROOT)),
                "patch_level": "test",
                "exclude": [],
            }
            result = SYNC.merge_source("test", spec, cache, target)
            self.assertEqual(result["target"], target)
            self.assertIn("local.txt", SYNC.patch_paths(result["local_patch"]))
            self.assertIn("tracked.txt", SYNC.patch_paths(result["patch_file"].read_bytes()))
            result["patch_file"].unlink(missing_ok=True)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
