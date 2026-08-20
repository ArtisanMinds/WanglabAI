#!/usr/bin/env python3
"""Check and three-way update the vendored Wanglab upstream sources.

The destination directories are deliberately ordinary source copies. A
temporary bare clone and worktree provide the upstream base/theirs commits;
the current destination is treated as ours. ``git apply`` is only run after a
clean merge and a destination fingerprint check, so a concurrent edit cannot
be silently overwritten.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "wangh" / "deploy" / "upstreams.json"
DEFAULT_CACHE = Path(
    os.environ.get("WANGLAB_UPSTREAM_CACHE", "~/.cache/wanglabai-upstreams")
).expanduser()
_VERSION_RE = re.compile(r'^\s*version\s*=\s*["\']([^"\']+)["\']', re.M)
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_SUPPORTED_MANIFEST_SCHEMAS = {1, 2}


class SyncError(RuntimeError):
    pass


def run(args: list[str], *, cwd: Path | None = None, capture: bool = False) -> str:
    process = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if process.returncode:
        detail = (process.stderr or process.stdout or "").strip()
        raise SyncError(f"command failed ({process.returncode}): {' '.join(args)}{(': ' + detail) if detail else ''}")
    return process.stdout or ""


def load_manifest() -> dict:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SyncError(f"cannot read {MANIFEST}: {exc}") from exc
    if data.get("schema") not in _SUPPORTED_MANIFEST_SCHEMAS or not isinstance(data.get("sources"), dict):
        raise SyncError(f"unsupported manifest schema in {MANIFEST}")
    required = {
        "upstream_url",
        "tracking_ref",
        "commit",
        "version",
        "version_file",
        "version_format",
        "destination",
        "patch_level",
    }
    for name, spec in data["sources"].items():
        if not isinstance(spec, dict) or not required.issubset(spec):
            raise SyncError(f"source {name!r} is missing required manifest fields")
        if not _COMMIT_RE.fullmatch(str(spec["commit"])):
            raise SyncError(f"source {name!r} has an invalid locked commit")
        excludes = spec.get("exclude", [])
        if not isinstance(excludes, list) or not all(isinstance(item, str) and item for item in excludes):
            raise SyncError(f"source {name!r} has invalid exclude rules")
        prefer_local = spec.get("prefer_local", [])
        if not isinstance(prefer_local, list) or not all(isinstance(item, str) and item for item in prefer_local):
            raise SyncError(f"source {name!r} has invalid prefer_local rules")
        for field in ("patch_file", "patch_manifest", "compatibility_manifest"):
            value = spec.get(field)
            if value is not None and (not isinstance(value, str) or not value):
                raise SyncError(f"source {name!r} has invalid {field}")
    return data


def source_names(manifest: dict, requested: list[str]) -> list[str]:
    names = requested or list(manifest["sources"])
    unknown = [name for name in names if name not in manifest["sources"]]
    if unknown:
        raise SyncError(f"unknown source(s): {', '.join(unknown)}")
    return names


def source_path(spec: dict) -> Path:
    destination = (ROOT / spec["destination"]).resolve()
    try:
        destination.relative_to(ROOT)
    except ValueError as exc:
        raise SyncError(f"destination escapes repository: {destination}") from exc
    if "subproject" in destination.parts:
        raise SyncError("refusing to synchronize a subproject destination")
    return destination


def version_at(path: Path, fmt: str) -> str:
    if fmt == "json":
        value = json.loads(path.read_text(encoding="utf-8")).get("version")
    elif fmt == "toml":
        match = _VERSION_RE.search(path.read_text(encoding="utf-8"))
        value = match.group(1) if match else None
    else:
        raise SyncError(f"unsupported version format: {fmt}")
    if not isinstance(value, str) or not value:
        raise SyncError(f"version is missing in {path}")
    return value


def version_in_worktree(worktree: Path, spec: dict) -> str:
    return version_at(worktree / spec["version_file"], spec["version_format"])


def repo_path(value: str, *, label: str) -> Path:
    """Resolve a manifest path and reject paths outside this checkout."""
    if not isinstance(value, str) or not value:
        raise SyncError(f"{label} is empty")
    path = (ROOT / value).resolve()
    try:
        path.relative_to(ROOT)
    except ValueError as exc:
        raise SyncError(f"{label} escapes repository: {path}") from exc
    return path


def excluded_path(relative: Path, excludes: list[str]) -> bool:
    """Apply gitignore/rsync-like exclusion rules to a relative path.

    The synchronizer intentionally ignores build output and dependency trees.
    Matching both the complete POSIX path and individual components keeps the
    manifest readable (``**/lib/`` works for every package) while preserving
    the old ``node_modules/`` form.
    """
    value = relative.as_posix()
    # Evaluate every path prefix as well as the complete path.  rsync and
    # gitignore both treat a directory match as excluding its descendants;
    # checking prefixes keeps that behavior for rules with a slash (for
    # example ``packages/foo/``), which cannot be represented by the old
    # component-only check.
    prefixes = [value]
    prefixes.extend(
        "/".join(relative.parts[:index])
        for index in range(1, len(relative.parts))
    )
    for raw_rule in excludes:
        rule = raw_rule.strip().replace("\\", "/").rstrip("/")
        if not rule:
            continue
        candidates = (*prefixes, *relative.parts)
        if any(fnmatch.fnmatch(candidate, rule) for candidate in candidates):
            return True
        if rule.startswith("**/"):
            bare = rule[3:]
            if fnmatch.fnmatch(value, bare) or any(fnmatch.fnmatch(part, bare) for part in relative.parts):
                return True
    return False


def ensure_cache(
    name: str,
    spec: dict,
    cache_root: Path,
    *,
    offline: bool = False,
) -> tuple[Path, str, str]:
    cache = cache_root / name
    cache_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (cache / "HEAD").exists():
        if offline:
            raise SyncError(f"{name}: offline sync cache is missing: {cache}")
        run(["git", "init", "--bare", str(cache)], capture=True)
        run(["git", "--git-dir", str(cache), "remote", "add", "origin", spec["upstream_url"]], capture=True)
    else:
        current_url = run(["git", "--git-dir", str(cache), "remote", "get-url", "origin"], capture=True).strip()
        if current_url != spec["upstream_url"]:
            if offline:
                raise SyncError(f"{name}: offline cache remote does not match manifest")
            run(["git", "--git-dir", str(cache), "remote", "set-url", "origin", spec["upstream_url"]], capture=True)
    tracking_ref = str(spec["tracking_ref"])
    if not offline:
        run(["git", "--git-dir", str(cache), "fetch", "--force", "--tags", "origin", tracking_ref], capture=True)
    locked = str(spec["commit"])
    try:
        run(["git", "--git-dir", str(cache), "cat-file", "-e", f"{locked}^{{commit}}"], capture=True)
    except SyncError:
        if offline:
            raise SyncError(f"{name}: locked commit {locked} is not in offline cache")
        run(["git", "--git-dir", str(cache), "fetch", "--force", "origin", locked], capture=True)
    if offline:
        target = locked
    else:
        target = run(["git", "--git-dir", str(cache), "rev-parse", "FETCH_HEAD^{commit}"], capture=True).strip()
    return cache, locked, target


def fingerprint(path: Path, excludes: list[str]) -> str:
    digest = hashlib.sha256()
    for entry in sorted(path.rglob("*")):
        relative = entry.relative_to(path)
        if ".git" in relative.parts or excluded_path(relative, excludes):
            continue
        # Git does not store empty directories, so directory entries are not
        # part of the source fingerprint. Their children contribute their own
        # paths and content below.
        if entry.is_dir():
            continue
        digest.update(str(relative).encode("utf-8", "surrogateescape"))
        digest.update(b"\0")
        if entry.is_symlink():
            digest.update(b"l")
            digest.update(os.readlink(entry).encode("utf-8", "surrogateescape"))
        elif entry.is_file():
            digest.update(b"f")
            # Git tracks only the executable bit. Ignore umask-dependent read
            # and write bits so a cache worktree created under ``umask 077``
            # fingerprints the same source as a checkout with mode 0644/0755.
            digest.update(b"x" if entry.stat().st_mode & 0o111 else b"-")
            with entry.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
    return digest.hexdigest()


def merge_source(
    name: str,
    spec: dict,
    cache_root: Path,
    requested_ref: str | None,
    *,
    offline: bool = False,
) -> dict:
    destination = source_path(spec)
    if not destination.is_dir():
        raise SyncError(f"missing destination directory: {destination}")
    cache, locked, fetched_target = ensure_cache(name, spec, cache_root, offline=offline)
    target = fetched_target
    if requested_ref:
        if offline:
            target = run(["git", "--git-dir", str(cache), "rev-parse", f"{requested_ref}^{{commit}}"], capture=True).strip()
        else:
            run(["git", "--git-dir", str(cache), "fetch", "--force", "--tags", "origin", requested_ref], capture=True)
            target = run(["git", "--git-dir", str(cache), "rev-parse", "FETCH_HEAD^{commit}"], capture=True).strip()
    if target != locked:
        ancestry = subprocess.run(
            ["git", "--git-dir", str(cache), "merge-base", "--is-ancestor", locked, target],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if ancestry.returncode:
            raise SyncError(
                f"{name}: upstream target {target} is not a descendant of locked commit {locked}"
            )
    excludes = spec.get("exclude", [])
    before = fingerprint(destination, excludes)
    temp_dir = Path(tempfile.mkdtemp(prefix=f"wanglab-sync-{name}-"))
    apply_patch_file: Path | None = None
    try:
        run(["git", "--git-dir", str(cache), "worktree", "add", "--detach", str(temp_dir), locked], capture=True)
        rsync_args = ["rsync", "-a", "--delete", "--exclude=/.git"]
        rsync_args.extend(f"--exclude={item}" for item in excludes)
        rsync_args.extend([f"{destination}/", f"{temp_dir}/"])
        run(rsync_args, capture=True)
        run(["git", "-C", str(temp_dir), "add", "-A"], capture=True)
        run(
            [
                "git",
                "-C",
                str(temp_dir),
                "-c",
                "user.name=Wanglab upstream synchronizer",
                "-c",
                "user.email=wanglabai@localhost",
                "commit",
                "--allow-empty",
                "-m",
                f"Wanglab local patch ({spec['patch_level']})",
            ],
            capture=True,
        )
        ours = run(["git", "-C", str(temp_dir), "rev-parse", "HEAD"], capture=True).strip()
        if target != locked:
            try:
                run(["git", "-C", str(temp_dir), "merge", "--no-commit", "--no-ff", target], capture=True)
            except SyncError as merge_error:
                conflicts = run(
                    ["git", "-C", str(temp_dir), "diff", "--name-only", "--diff-filter=U"],
                    capture=True,
                ).splitlines()
                if not conflicts:
                    raise merge_error
                local_paths = set(str(item) for item in spec.get("prefer_local", []))
                for relative in conflicts:
                    if relative not in local_paths:
                        continue
                    try:
                        run(["git", "-C", str(temp_dir), "cat-file", "-e", f"HEAD:{relative}"], capture=True)
                    except SyncError:
                        # The local tree may intentionally delete a file that
                        # upstream reintroduced (the Open Terminal README).
                        run(["git", "-C", str(temp_dir), "rm", "-f", "--", relative], capture=True)
                    else:
                        run(["git", "-C", str(temp_dir), "checkout", "--ours", "--", relative], capture=True)
                        run(["git", "-C", str(temp_dir), "add", "--", relative], capture=True)
                conflicts = run(
                    ["git", "-C", str(temp_dir), "diff", "--name-only", "--diff-filter=U"],
                    capture=True,
                ).splitlines()
                if conflicts:
                    raise SyncError(f"{name}: merge conflict in {', '.join(conflicts)}")
        # This patch moves the checked-out destination from its current local
        # tree (``ours``) to the merged upstream tree. It is the only patch
        # applied to the working copy during ``update``.
        diff_pathspec = git_diff_pathspec(excludes)
        apply_patch = subprocess.run(
            ["git", "-C", str(temp_dir), "diff", "--binary", ours, *diff_pathspec],
            check=True,
            stdout=subprocess.PIPE,
        ).stdout
        # This second patch is the durable Wanglab overlay: applying it to a
        # clean ``target`` checkout reconstructs the merged tree. Keeping it
        # separate from the apply patch makes the upstream commit and local
        # changes auditable after the source directory is updated.
        local_patch = subprocess.run(
            ["git", "-C", str(temp_dir), "diff", "--binary", target, *diff_pathspec],
            check=True,
            stdout=subprocess.PIPE,
        ).stdout
        stat = run(["git", "-C", str(temp_dir), "diff", "--stat", ours, *diff_pathspec], capture=True).strip()
        local_stat = run(["git", "-C", str(temp_dir), "diff", "--stat", target, *diff_pathspec], capture=True).strip()
        patch_fd, patch_path = tempfile.mkstemp(prefix=f"wanglab-sync-{name}-", suffix=".patch")
        os.close(patch_fd)
        apply_patch_file = Path(patch_path)
        apply_patch_file.write_bytes(apply_patch)
        merged_fingerprint = fingerprint(temp_dir, excludes)
        return {
            "destination": destination,
            "before": before,
            "patch_file": apply_patch_file,
            "local_patch": local_patch,
            "local_stat": local_stat or "(no local patch)",
            "merged_fingerprint": merged_fingerprint,
            "stat": stat or "(no source changes)",
            "target": target,
            "base": locked,
            "version": version_in_worktree(temp_dir, spec),
        }
    finally:
        try:
            run(["git", "--git-dir", str(cache), "worktree", "remove", "--force", str(temp_dir)], capture=True)
        except SyncError:
            shutil.rmtree(temp_dir, ignore_errors=True)


def parse_refs(values: list[str], names: list[str]) -> dict[str, str]:
    refs: dict[str, str] = {}
    for value in values:
        if "=" in value:
            name, ref = value.split("=", 1)
        elif len(names) == 1:
            name, ref = names[0], value
        else:
            raise SyncError("--ref must be NAME=REF when multiple sources are selected")
        if name not in names or not ref:
            raise SyncError(f"invalid --ref: {value}")
        refs[name] = ref
    return refs


def check(manifest: dict, names: list[str]) -> int:
    errors = 0
    for name in names:
        spec = manifest["sources"][name]
        destination = source_path(spec)
        version_path = destination / spec["version_file"]
        try:
            actual = version_at(version_path, spec["version_format"])
        except SyncError as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            errors += 1
            continue
        status = "ok" if actual == spec["version"] else "version-mismatch"
        if actual != spec["version"]:
            errors += 1
        overlay_status, overlay_digest = patch_status(name, spec, destination)
        if overlay_status not in {"ok", "not-configured"}:
            status = f"{status}; patch-{overlay_status}"
            errors += 1
        compatibility = spec.get("compatibility_manifest")
        if compatibility:
            compatibility_path = ROOT / compatibility
            try:
                compatibility_data = json.loads(compatibility_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                print(f"{name}: compatibility manifest unreadable: {exc}", file=sys.stderr)
                errors += 1
            else:
                if compatibility_data.get("commit") != spec["commit"] or compatibility_data.get("version") != spec["version"]:
                    status = "compatibility-mismatch"
                    errors += 1
        digest_text = f" sha256={overlay_digest}" if overlay_digest else ""
        print(f"{name}: {status}; upstream={spec['commit']} version={actual}; patch={spec['patch_level']}{digest_text}")
    return errors


def write_manifest(manifest: dict) -> None:
    temporary = MANIFEST.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, MANIFEST)


def write_compatibility_manifest(spec: dict, *, commit: str, version: str) -> None:
    path_text = spec.get("compatibility_manifest")
    if not path_text:
        return
    path = (ROOT / path_text).resolve()
    try:
        path.relative_to(ROOT)
    except ValueError as exc:
        raise SyncError(f"compatibility manifest escapes repository: {path}") from exc
    data = json.loads(path.read_text(encoding="utf-8"))
    data["repository"] = spec["upstream_url"]
    data["commit"] = commit
    data["version"] = version
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def patch_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def patch_paths(data: bytes) -> list[str]:
    """Return changed paths from a binary git patch for human-readable status."""
    paths: set[str] = set()
    for line in data.decode("utf-8", "replace").splitlines():
        if line.startswith("+++ b/"):
            paths.add(line[6:])
        elif line.startswith("--- a/") and line[6:] != "/dev/null":
            paths.add(line[6:])
        elif line.startswith("rename from ") or line.startswith("rename to "):
            paths.add(line.split(" ", 2)[2])
        elif line.startswith("copy from ") or line.startswith("copy to "):
            paths.add(line.split(" ", 2)[2])
    return sorted(paths)


def git_diff_pathspec(excludes: list[str]) -> list[str]:
    """Build Git pathspec exclusions for generated/dependency trees.

    ``rsync --exclude`` keeps excluded files in the temporary upstream
    worktree so they remain available to Git's three-way merge.  A plain
    ``git diff`` would then accidentally include those files in the apply and
    overlay patches, defeating the manifest's exclusion contract.  Git's
    pathspec magic lets us filter the diff without mutating the worktree.
    """
    pathspec: list[str] = ["--"]
    for raw_rule in excludes:
        rule = str(raw_rule).strip().replace("\\", "/").rstrip("/")
        if not rule:
            continue
        # Component-only rules (for example ``node_modules/``) apply at every
        # depth, matching the fingerprint and rsync semantics.  Prefix before
        # adding the descendant pattern; doing it in the opposite order turns
        # ``node_modules/`` into the root-only ``node_modules/**``.
        if "/" not in rule and not rule.startswith("**/"):
            rule = f"**/{rule}"
        pathspec.append(f":(exclude){rule}")
        # Keep Git's pathspec behavior aligned with ``excluded_path`` for a
        # directory rule that omits its trailing slash.  The extra pattern is
        # harmless for file-only rules (there cannot be descendants of a
        # regular file) and closes the only recursive mismatch between the
        # fingerprint and the generated overlay.
        if not rule.endswith("/**"):
            pathspec.append(f":(exclude){rule}/**")
    return pathspec


def write_patch_artifacts(name: str, spec: dict, result: dict, *, source_fingerprint: str) -> None:
    """Atomically persist the local overlay and its machine-readable record."""
    patch_text = spec.get("patch_file")
    manifest_text = spec.get("patch_manifest")
    if not patch_text or not manifest_text:
        return
    patch_path = repo_path(str(patch_text), label=f"{name} patch_file")
    manifest_path = repo_path(str(manifest_text), label=f"{name} patch_manifest")
    patch_path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    manifest_path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    local_patch = bytes(result.get("local_patch") or b"")
    patch_tmp = patch_path.with_suffix(patch_path.suffix + ".tmp")
    patch_tmp.write_bytes(local_patch)
    os.replace(patch_tmp, patch_path)
    metadata = {
        "schema": 1,
        "source": name,
        "repository": spec["upstream_url"],
        "upstream_commit": result["target"],
        "version": result["version"],
        "patch_level": spec["patch_level"],
        "patch_sha256": patch_digest(local_patch),
        "source_fingerprint": source_fingerprint,
        "files": patch_paths(local_patch),
    }
    manifest_tmp = manifest_path.with_suffix(manifest_path.suffix + ".tmp")
    manifest_tmp.write_text(json.dumps(metadata, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    os.replace(manifest_tmp, manifest_path)


def patch_status(name: str, spec: dict, destination: Path) -> tuple[str, str | None]:
    """Validate the durable overlay without contacting the network."""
    patch_text = spec.get("patch_file")
    manifest_text = spec.get("patch_manifest")
    if not patch_text or not manifest_text:
        return "not-configured", None
    patch_path = repo_path(str(patch_text), label=f"{name} patch_file")
    manifest_path = repo_path(str(manifest_text), label=f"{name} patch_manifest")
    if not patch_path.is_file() or not manifest_path.is_file():
        return "unrecorded", None
    try:
        data = patch_path.read_bytes()
        metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return f"unreadable:{exc}", None
    digest = patch_digest(data)
    if metadata.get("patch_sha256") != digest:
        return "hash-mismatch", digest
    if metadata.get("upstream_commit") != spec.get("commit"):
        return "base-mismatch", digest
    current_fingerprint = fingerprint(destination, spec.get("exclude", []))
    if metadata.get("source_fingerprint") != current_fingerprint:
        return "source-mismatch", digest
    return "ok", digest


def verify_overlay(name: str, spec: dict, cache_root: Path, *, offline: bool) -> None:
    """Replay the checked-in overlay on a clean locked worktree."""
    destination = source_path(spec)
    patch_text = spec.get("patch_file")
    if not patch_text:
        raise SyncError(f"{name}: no patch_file is configured")
    patch_path = repo_path(str(patch_text), label=f"{name} patch_file")
    if not patch_path.is_file():
        raise SyncError(f"{name}: missing overlay patch: {patch_path}")
    cache, locked, _ = ensure_cache(name, spec, cache_root, offline=offline)
    temp_dir = Path(tempfile.mkdtemp(prefix=f"wanglab-verify-{name}-"))
    try:
        run(["git", "--git-dir", str(cache), "worktree", "add", "--detach", str(temp_dir), locked], capture=True)
        if patch_path.stat().st_size:
            run(["git", "-C", str(temp_dir), "apply", "--binary", "--check", str(patch_path)], capture=True)
            run(["git", "-C", str(temp_dir), "apply", "--binary", str(patch_path)], capture=True)
        actual = fingerprint(temp_dir, spec.get("exclude", []))
        expected = fingerprint(destination, spec.get("exclude", []))
        if actual != expected:
            raise SyncError(f"{name}: overlay replay fingerprint differs from destination")
        print(f"{name}: overlay replay ok; upstream={locked} sha256={patch_digest(patch_path.read_bytes())}")
    finally:
        try:
            run(["git", "--git-dir", str(cache), "worktree", "remove", "--force", str(temp_dir)], capture=True)
        except SyncError:
            shutil.rmtree(temp_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "verify", "dry-run", "record", "update"])
    parser.add_argument("--source", action="append", default=[], help="dsh, terminals, or open-terminal (repeatable)")
    parser.add_argument("--ref", action="append", default=[], help="NAME=ref, or ref when one source is selected")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--offline", action="store_true", help="use only the existing cache; never contact upstream")
    parser.add_argument("--yes", action="store_true", help="allow update to write source and manifest")
    args = parser.parse_args()
    manifest = load_manifest()
    names = source_names(manifest, args.source)
    if args.action == "check":
        return check(manifest, names)
    if args.action == "verify":
        for name in names:
            verify_overlay(name, manifest["sources"][name], args.cache_dir, offline=args.offline)
        return 0
    refs = parse_refs(args.ref, names)
    if args.action in {"record", "update"} and not args.yes:
        raise SyncError(f"{args.action} requires --yes; use dry-run first")
    if args.action == "record":
        for name, requested in refs.items():
            if requested != manifest["sources"][name]["commit"]:
                raise SyncError("record only accepts the manifest's locked commit; use dry-run to preview a rebase")
    results: dict[str, dict] = {}
    try:
        for name in names:
            requested_ref = refs.get(name)
            if args.action == "record" and requested_ref is None:
                # Recording an overlay must never silently move its base. Use
                # the manifest lock unless the operator explicitly supplied a
                # ref for an intentional rebase preview.
                requested_ref = str(manifest["sources"][name]["commit"])
            result = merge_source(
                name,
                manifest["sources"][name],
                args.cache_dir,
                requested_ref,
                offline=args.offline,
            )
            results[name] = result
            print(
                f"{name}: upstream={result['target']} base={result['base']} "
                f"version={result['version']}\n"
                f"source changes:\n{result['stat']}\n"
                f"local patch ({len(result['local_patch'])} bytes, sha256="
                f"{patch_digest(result['local_patch'])}):\n{result['local_stat']}"
            )
        if args.action == "dry-run":
            print("dry-run: no source or manifest files changed")
            return 0
        if args.action == "record":
            # ``record`` is intentionally source-preserving: it captures the
            # current Wanglab overlay against the locked upstream commit so a
            # later update can be reviewed and replayed.
            for name, result in results.items():
                spec = manifest["sources"][name]
                write_patch_artifacts(
                    name,
                    spec,
                    result,
                    source_fingerprint=result["merged_fingerprint"],
                )
            print("overlay records written; no source or lock files changed")
            return 0
        # Check every patch before applying any one of them. A conflict in a
        # later source must not leave an earlier source half-updated.
        for name, result in results.items():
            spec = manifest["sources"][name]
            current = fingerprint(result["destination"], spec.get("exclude", []))
            if current != result["before"]:
                raise SyncError(f"{name}: destination changed while merging; refusing to apply")
            patch = result["patch_file"]
            if patch.stat().st_size:
                run(["git", "-C", str(ROOT), "apply", "--binary", "--check", "--directory", str(result["destination"].relative_to(ROOT)), str(patch)], capture=True)
        for name, result in results.items():
            spec = manifest["sources"][name]
            patch = result["patch_file"]
            if patch.stat().st_size:
                run(["git", "-C", str(ROOT), "apply", "--binary", "--directory", str(result["destination"].relative_to(ROOT)), str(patch)], capture=True)
            spec["commit"] = result["target"]
            spec["version"] = result["version"]
            # The durable overlay is written only after the source patch has
            # passed the full preflight check. It records the post-update tree,
            # making a subsequent ``check`` detect edits outside the sync tool.
            write_patch_artifacts(
                name,
                spec,
                result,
                source_fingerprint=fingerprint(result["destination"], spec.get("exclude", [])),
            )
            write_compatibility_manifest(
                spec,
                commit=result["target"],
                version=result["version"],
            )
        write_manifest(manifest)
        print("update complete; run the candidate build and contract tests")
        return 0
    finally:
        for result in results.values():
            patch = result.get("patch_file")
            if patch:
                Path(patch).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SyncError as exc:
        print(f"sync: {exc}", file=sys.stderr)
        raise SystemExit(2)
