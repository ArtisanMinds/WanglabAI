# WangH upstream synchronization

`wangh/dsh`, `wangh/open-terminal`, and `wangh/terminals` are the only source
trees used by the WanglabAI image. `subproject/` and `agent-loop/` are historical
inputs and are intentionally outside the synchronization path.

## Source records

`upstreams.json` locks one upstream commit and one tracking ref for each source.
Each source may also name:

- `patch_file`: a unified/binary Git patch containing the Wanglab overlay;
- `patch_manifest`: the overlay hash, base commit, source fingerprint, and
  changed paths;
- `prefer_local`: explicitly owned files whose local version wins an upstream
  merge conflict (currently only the Wanglab Terminals README);
- `exclude`: generated files that are not part of the source or overlay.

Exclusion rules use rsync/gitignore-style matching. A component-only rule such
as `node_modules/` applies at every depth, and any matched directory excludes
all of its descendants from fingerprints and generated Git patches.

The patch record is not used as an alternate runtime checkout. The checked-in
source tree remains the build input; the record exists so a reviewer can see
which upstream commit the local edits were based on and so `check` can detect a
source edit that bypassed the synchronizer.

## Safe workflow

From the repository root:

```bash
# Verify versions, lock commits, and overlay hashes without network access.
python3 wangh/deploy/sync-wangh-upstreams.py check

# Replay each overlay on a clean cached upstream worktree.
python3 wangh/deploy/sync-wangh-upstreams.py verify --offline

# Create/refresh overlay records for an existing checkout. This preserves the
# source and lock; use it after intentional local edits.
python3 wangh/deploy/sync-wangh-upstreams.py record --yes

# Fetch the tracking refs into the reusable cache and inspect the proposed
# three-way merge. This never changes source files.
python3 wangh/deploy/sync-wangh-upstreams.py dry-run --source dsh

# Apply only after reviewing the dry-run and running source tests.
python3 wangh/deploy/sync-wangh-upstreams.py update --source dsh --yes
```

Use `--ref NAME=COMMIT` to test a specific upstream commit. A positional ref is
accepted when one source is selected. `--cache-dir` can point to a persistent
cache on the build host; the synchronizer never stores credentials in it. For
an air-gapped repeat of a previously fetched commit, add `--offline`; the
command then refuses a missing commit or mismatched remote instead of trying to
contact the network.

## What update does

1. Fetch the tracking ref and verify the locked base commit in a bare cache.
2. Copy the current Wanglab source over a temporary worktree at the locked base.
3. Merge the requested upstream target into that worktree. Conflicts are
   reported by path and stop the operation.
4. Generate an apply patch (current tree to merged tree) and a durable overlay
   patch (target commit to merged tree).
5. Preflight every selected apply patch and re-check each destination
   fingerprint, so a concurrent edit cannot be overwritten.
6. Apply all source patches, atomically write each overlay record and
   compatibility metadata, and update the manifest lock last.

No production container, volume, port, or database is touched by this process.
The generated patch files are deliberately outside `wangh/dsh` and are not
copied into runtime images.

## Failure handling

`update` requires `--yes`; `dry-run` is the review step. A merge conflict,
missing source, invalid manifest path, patch hash mismatch, or concurrent edit
returns a non-zero status before that source is changed. Resolve conflicts in
the Wanglab source tree, run `record --yes`, and repeat the dry-run. Do not
manually edit the lock commit without regenerating the compatibility and patch
records.
