# First-entry reads and deferred Trajectory rendering — 2026-10-09

Release `0.8.0-20261009-030225` updates WebUI and all four Workers. Executor
remains `0.8.0-20261007-203800`; production storage and session formats are
unchanged. Source and evidence are retained under
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261009-030225`.

## Changes

The existing banner API shares only same-token pending requests. The existing
store publisher records successful publication, including empty results, so
initial Chat navigation skips a completed layout read. Layout remount resets
the marker; failure, changed token and later New Chat retain retry/fresh reads.
There is no response cache or TTL.

The existing model catalog starts at connection readiness and shares its first
connected read. Same authorization scope preserves the initial selection;
actual reconnects, scope changes and relevant settings/credentials updates keep
their invalidation. Preset consumers share the existing pending roster read
instead of adding a first-connected prefetch.

The model selector imports the same two Lucide components through their ESM
subpaths, avoiding the full CJS icon-library barrel. Trajectory keeps locale,
definitions, projections and view registration synchronous but defers the
renderer through the existing module loader. Loading and failure leave the
conversation header accessible; localized Retry creates a fresh lazy load.
The package publishes its dynamic chunk and inlines a shared string constant
only in its client build to avoid an unsupported synchronous sibling require.
Settings infrastructure and the Chat list renderer are unchanged. The
long-history element-cache experiment was reverted: its structural-update
saving did not improve initial history loading enough to justify another cache.

## Actual artifacts and browser comparison

Both phases use actual images with no source, runtime or artifact mounts, the
same isolated user/database/Worker state and origin, and unchanged Executor.
Each phase has one excluded server warmup and three fresh Chromium contexts.
The fixture network was recreated with its original subnet/IPs; Redis cache
restarted while durable state remained. These measurements are descriptive
internal-network samples with warm services, not production or WAN guarantees.

| Measurement | Before `012902` | After `030225` |
| --- | ---: | ---: |
| First effective edit samples, ms | 1174.9 / 1314.2 / 1396.0 | 1244.3 / 1143.6 / 1131.7 |
| First effective edit median, ms | 1314.2 | 1143.6 |
| Plugin transfer bytes | 1,682,184 | 1,493,199 |
| Plugin decoded body bytes | 7,188,829 | 6,255,491 |
| Initial banner HTTP reads | 2 | 1 |
| Initial model catalog HTTP reads | 2 | 1 |
| Initial preset list HTTP reads | 2 | 1 |
| Model-selection entry bytes | 693,024 | 105,454 |
| Trajectory entry bytes | 443,391 | 97,565 |

First-edit median decreased 170.7 ms (13.0%); plugin transfer decreased 188,985
bytes (11.2%). The changes are measured together, with no independent timing
attribution. The deferred Trajectory chunk is 349,059 bytes. A separate
synthetic-history check fetched it only on the first tab click with HTTP 200,
then verified code Raw/Preview and return to Chat with draft, session,
workspace and iframe preserved. That first opening took 158 ms versus 77 ms
before deferral in this fixture. Six measured startup samples and both view
checks had no page/console errors or prompt/provider submissions.

## Other verification and known failures

Both canonical builds passed. Actual packaged comparisons verified 4,898
WebUI and 959 Worker files; prior Host/runtime dependencies were retained.
The GUI unit lane passed 10,179 tests with four skipped, alongside focused
frontend (12), directory/preset (318), model-selector (68) and trajectory (68)
checks. The existing assembled test transport now serves published sibling
chunks through the same lazy URL used in production; boot/virtualization (3)
and durable image inspection (1) passed. Local lint, README translation pairing,
diff checks and offline DSH overlay replay passed.

An incorrectly forwarded `--` caused an intended filtered browser invocation
to run unrelated scenarios. It was stopped after preview, schedule and team
failures; its log is retained. The correctly filtered attempt also recorded
nine preset-selection failures and two skipped model-menu tests before it was
stopped. A single keyless preset reproduction fails waiting for `Standard
mode` while the page renders `Work`; that locale mapping already exists at
task-start HEAD. This diagnoses the first timeout only and is not a baseline
run or an explanation for every other failure. No goldens or product wording
were changed to make those attempts pass. The earlier full WebUI type-check
failure (319 errors, eight warnings) was not rerun. This release does not
claim a full browser-lane or repository type-check pass.

## Activation and cleanup

The existing immediate activation helper verifies pinned image IDs, replaces
WebUI and the four Workers, waits for health, verifies release identity, and
rolls back on failure. Main/public identity and persistent mount equality are
checked after activation. No production database restore, migration, volume
deletion or broad Docker pruning is performed. Cleanup is limited to the owned
fixture, extracted runtime and obsolete unreferenced temporary build image.
Current/rollback images, source, evidence and formal backups remain.
`VERSION_NOTES.md` retains its original SHA-256.
