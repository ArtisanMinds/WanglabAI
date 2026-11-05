# WanglabAI Production

- Release: `0.8.1-20261028-063231`
- DSH worker: `0.8.1-20261028-063231`
- Frontend build: `0.8.1-20261028-063231`
- Executor runtime: `0.8.1-20261028-063231` (new Executors; running ones switch on idle replacement)
- Application source: release `source-integrity.json` and packaged-file evidence
- URL: `https://seuai.chat`
- Host port: `3001`
- Compose project: `wanglabai`
- Persistent data: `/home/SATA/WanglabAI/production`
- Workspace: `/home/SATA/WanglabAI/wanglab-harness`
- Latest repair backup: `/home/SATA/WanglabAI/backups/reupgrade-0.8.0-20261006-233410`
- Full migration backup: `/home/SATA/WanglabAI/backups/pre-0.8.0-20261005-002005`

0.8.1-20261027-005347 is deployed to the local and public WebUI endpoints. The
WebUI and all four DSH Workers run the exact release images; persistent mounts,
Worker memory limits and the existing Executor containers were preserved. The
DSH GUI lane passed 10,410 tests across 641 files (one skipped); compaction
passed 162, focused WebUI tests passed 13, focused backend tests passed 239,
and both production builds plus isolated Worker smoke passed. The full assembled
browser GUI suite is not claimed as passed. Root `npm run check` still reports
305 existing diagnostics across 84 files, outside this release's changed files.
The first several minutes of post-startup logs show no traceback/error-like
entries and all five services remain healthy with zero restarts. Detailed evidence is in
`../audits/2026-10-27-0.8.1-release.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.1-20261027-005347`.

224151 streams large native text reads through the existing signed Executor
route, refreshes expanded file trees concurrently, parallelizes authorized
Office metadata and joins model initialization before draft readiness. Redis
auth outages retain credentials; browser teardown stops delayed callbacks;
disconnected nonstream Responses requests cancel their upstream I/O. Two Pi
argument/Anthropic error-result fixes are added to the existing pinned patch.
New Executors receive raw streaming; retained Executors use the JSON fallback.
The GUI unit lane passed 10,227 cases with one skipped. Focused real-image
navigation passed all 18 measured actions with no provider prompts or browser
errors. Cold first entry remains about 1.2 seconds and this run does not
establish a broad click-to-ready speedup. Focused built Office/Excel and
upload/read assertions passed, while inherited UI/policy goldens still fail;
the full browser suite is not marked passed. Packaging includes the complete
backend, Host and runtime changes and retains prior hashed assets. Evidence
and limits are recorded in `../audits/2026-10-13-files-loading-and-upstream.md`.

223607 restores rich equation copying from rendered Markdown file previews.
File preview selection and formula click reuse the existing clipboard HTML
conversion, retaining editable MathML, centered equations and right-aligned
authored numbers. Assistant selections share the same DOM-to-Markdown helper.
The existing renderer, source-copy behavior and production mounts are retained.
The complete GUI unit lane, focused copy tests, math browser replay and four
actual Chromium clipboard scenarios passed; both frontend builds and packaged
files passed. Root Svelte checking still reports 315 errors outside the changed
copy files; native Word paste and the complete browser suite are not validated
by this release. Deployment verified all five services, main/public identity
and unchanged persistent mounts. Evidence and limits are recorded in
`../audits/2026-10-12-word-equation-copy.md`.

195809 clears the conversation's drag invitation when a file is dropped into
another upload region, without taking over that region's upload. Workspace
Markdown and text files use the existing Source viewer and editor for Save and
Cancel; a failed save retains the draft. Scoped saves reject missing or binary
originals and retain BOM, uniform CRLF and final blank lines. The shared editor
uses the existing highlighter's async branch to avoid reconfiguration crashes.
On mobile, the existing conversation-list control is on the left and workspace
control on the right; measured insets prevent tab overlap without new buttons,
iframe reloads or startup RPCs. Exact retained native prompt recovery skips
rebinding and duplicate tool/prompt admission, retaining its image executor.
The two builds, offline overlay replay, focused backend/component cases,
9 drag, 4 edit and 6 header Chromium scenarios, and 5,005 WebUI plus 28,386
Worker packaged-file hashes passed. All five services and local/public versions
match; persistent mounts, Executor and four 16 GiB Worker limits are preserved.
The full assembled browser run still has failures and was interrupted; it is
not complete GUI acceptance. Concurrent saves are not atomic. See
`../audits/2026-10-12-drag-edit-and-mobile-controls.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261012-195809`.

184649 repairs login/refresh draft startup without an added recovery RPC on
healthy plain-draft creation or initialized-session paths. An exact owned native
preset conflict restores the authoritative preset and retries create once under
the same 25-second initialization budget; saved model aliases resolve through
the authorized catalog. Matching cached draft models keep their synchronous
fast path without a catalog lookup or thread dispatch. Matching initial failures
use the existing resident
iframe/rebind protocol with one automatic retry and bounded visible failure.
The focused backend lane passed 216 cases with two existing fixture defects
excluded; 33 frontend contract cases and 12 compiled-component Chromium cases
passed. The production frontend build and 5,005 isolated/live packaged-file
hashes passed. Only WebUI was replaced: the four worker containers, Executor and
persistent mounts are retained without migration. Local/public versions match.
This is focused first-entry verification, not complete GUI acceptance or a
measured improvement of every production page-click. See
`../audits/2026-10-12-login-refresh-bootstrap.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261012-184649`.

175119 removes shortcut badges from embedded fullscreen, split and close
tooltips while retaining keyboard bindings and the measured 32px desktop/mobile
hover bounds. Terminal SQLite connections enable WAL within the existing lock
budget and close failed unpooled connections. Eleven production-version database
cases, 41 focus cases and isolated browser tooltip/keyboard checks passed. Only
the installed Terminal database connection file is replaced; the customized
router and other package files are retained. Offline DSH/Terminal overlay
replay and 28,386 Worker plus 4,961 WebUI packaged-file hashes passed. All five
services, public/local identity and persistent mounts match. Production confirms
WAL and the existing five-second busy timeout. The Terminal configuration
database was backed up before activation; conversations, uploads, workspace
records and Executor are retained. The startup audit identifies three prior
SQLite lock incidents, including one routing HTTP 500, and fifteen public 502s
confined to the previous startup's first seconds. Current access logs cannot
measure page-click latency. See
`../audits/2026-10-11-startup-errors-and-workspace-tooltips.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261011-175119`.

045232 matches workspace header controls to the original sidebar button on
desktop and mobile: 32px buttons, 20px icons, 8px corners and 8px control gaps.
The existing host action shares sidebar colors and opaque hover backgrounds
with the embedded surface, including explicit and system theme changes.
Narrow screens reclaim tab-strip whitespace while preserving Add Tab and the
existing return-to-folder action. Twelve focused Chromium scenarios passed
across 1440/390/320px, light/dark themes and sidebar transitions, with no browser
errors. Both builds, offline overlay replay, the complete client module roster,
and 28,386 Worker plus 4,960 WebUI packaged-file hashes passed. All five services,
local/public release identities and persistent mounts match. The runtime repairs
below, Executor and data are retained without migration. The isolated browser
fixture has been removed. See `../audits/2026-10-11-workspace-header-controls.md`
and `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261011-045232`.

035400 repairs automatic Host event delegation with the same named-argument
reply method used by user decisions. Bare `stream_read_error` now enters the
existing bounded transport retry policy. Idle browser drafts recover their
owned metadata through the resident workspace/rebind protocol, preserving the
native session/root, current model, mode, image options and unsent input. A
12-second deadline bounds only the upstream WebSocket handshake. Source-file
chat searches no longer run on hover; cancelled requests release search tasks,
and a timed-out worker returns available results with the existing Retry UI.
Mislabeled HEIC/AVIF prompt copies become intrinsic PNG through maintained
decoders; originals, generated images and personal reading policies stay intact.
Focused regressions, Chromium recovery/search scenarios, native package checks,
offline overlay replay, and 28,386 Worker plus 4,960 WebUI packaged-file hashes
passed. Production health, public/local identity and persistent mounts match.
Each of the four Workers retains its 16 GiB container limit (64 GiB total).
No data migration or Executor replacement was performed. Upstream Gemini
rejections and channel availability remain separately recorded; this release
does not claim to resolve provider-side errors. See
`../audits/2026-10-11-runtime-recovery-and-native-images.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261011-035400`.

041924 puts reading-image compression in each user's General settings, enabled
at 480 by default with 320/480/640 tiers and proportional resizing. Disabling
the extra policy retains native image limits; original uploads, generation
references, resolution, outputs and downloads remain intact. New runs and
their Flash children use one account preference snapshot in private providers.
Manual and automatic context compaction, followed by another prompt, reuse
the same image policy. Eight joint cases, 81 backend cases and 270 native cases
passed; image token estimation and Claude capacity remain unchanged.
Workspace controls share existing icons, geometry and hover styles. Changed-key
settings writes avoid overwriting unrelated preferences from another tab.
The GUI unit lane passed 10,205 tests with one skipped. Final packaged personal
settings and eight light/dark header viewport cases passed; the plain-HTTP
fixture's secure-context startup errors are recorded separately. A real Sonnet
reading sample correctly returned the image content with 10,722 total input
tokens; it does not establish a fix for Kiro's earlier accounting anomaly.
Production service health, local/public identity and persistent mounts passed.
No data migration or Executor replacement was performed. See
`../audits/2026-10-10-personal-image-settings-and-header.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261010-041924`.

022242 adopts independent alpha.2 stream watchdog and retention fixes on the
existing alpha.1 integration, adds transient-provider classification, reuses
model/preset reads, parks unused billing readers and defers plugin management.
Both browser and server event replies now use the Host's named arguments;
valid replies retain ownership checks and stop triggering false refusals.
The resident surface accepts a matching recovery acknowledgement after an error,
and the workspace header reserves the existing host controls' measured width.
The final GUI unit lane passed 10,205 tests with one skipped. Three actual-image
navigation samples and four header viewport cases passed. First-entry median
remains about 1.16 s; bounded-history editing changes from 370.2 to 344.2 ms.
These are small internal-network samples, not a broad cold-start speed claim.
All five production services, main/public identities and persistent mounts were
verified. Executor, session data, Claude capacity and image settings are retained;
there is no migration. See `../audits/2026-10-10-alpha2-and-loading.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261010-022242`.

212302 restores bounded recovery for Responses stream interruptions and temporary
service failures that the Pi SDK reports inside an HTTP 200 stream. The adapter
classifies them as TRANSPORT and SERVER so the existing provider retry policy
can handle them; authentication and invalid-request failures retain precedence.
Editing a message now permits its privately bound fork to obtain executor
context during prompt admission after ownership, current run, lease and encrypted
source/child checks. The visible history changes only after successful admission.
Ordinary conversations add no payload read. Focused provider/retry checks passed
(183), as did executor route/tool/admission checks (89). Frontend sources and the
other Worker artifacts retain 030225; only the provider runtime bundle changes.
Upstream availability remains outside this repair, and full GUI acceptance was
not repeated. Production data and Executor retain their existing mounts/runtime;
this release needs no data migration. See
`../audits/2026-10-09-stream-recovery-and-edit-admission.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261009-212302`.

030225 eliminates duplicated first-entry announcement, model-catalog and preset
reads, imports only the two existing model-selection icons, and loads the
Trajectory renderer when its tab opens. Registration and projections remain
synchronous; loading failures retain Chat access and provide localized Retry.
In three matched fresh-browser samples per actual image, first-edit median
changed from 1,314.2 to 1,143.6 ms and plugin transfer from 1,682,184 to 1,493,199
bytes. Each duplicated HTTP read changed from two requests to one. These are
small internal-network samples with warm services, not production guarantees.
The GUI unit lane passed 10,179 tests; four focused assembled boot/Trajectory
checks and actual-image startup/view checks passed. Other browser attempts
retain failures and do not count as a full browser-lane pass. No data migration,
Executor replacement, version-note edit or provider call occurs.
See `../audits/2026-10-09-startup-requests-and-lazy-trajectory.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261009-030225`.

012902 removes the Desktop-only account UI from the WangH Web profile and
starts configuration and authentication requests concurrently. User identity
is still applied after configuration and locale initialization; settings and
conversation readiness retain their existing owners. A token changed during
configuration loading is authenticated again before its identity is applied.
Three fresh-browser samples per packaged release passed in the same isolated
fixture. Plugin transfer bytes fell from 5,551,127 to 1,682,184; the measured
effective-edit median fell from 1,221.4 to 1,166.1 ms. These are small local
samples with warm services, not production or WAN latency guarantees. Seven
focused root-startup scenarios and both image integrity checks passed. The
full repository type check remains failed (319 errors and eight warnings);
this release is not a full GUI or type-check pass. DSH runtime artifacts,
Executor and production data are retained without migration.
See `../audits/2026-10-09-first-entry-startup.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261009-012902`.

195347 fixes multiline display-dollar formulas whose opening and closing `$$`
share lines with formula content. The existing compatibility parser now handles
these blocks before the upstream math extension can treat the opening content
as fence metadata; following inline formulas are no longer swallowed. The
sharing dialog's existing actions use content-sized widths and right alignment,
with wrapping on small screens. Focused math checks passed (56), as did four
math DOM parity snapshots. Both builds and 4,898 WebUI plus 951 Worker
packaged-file comparisons passed. Main/public identities and all five healthy
services were verified. This is not a full GUI acceptance pass. Workers retain
the previous Host/runtime dependencies; Executor and production data are
unchanged, with no migration or provider request.
See `../audits/2026-10-08-multiline-math-and-share-width.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-195347`.

192339 aligns the existing host actions with the embedded Chat/Trajectory tabs
without an extra header row, including during loading and conversation switches.
The share dialog reuses the existing small modal and confirmation styling and
separates Copy Existing Link from Update Share. Copy makes no snapshot request;
Update atomically refreshes the same link without first revoking it.
The proxy now wraps automatic waterfall results in the installed Host's named
`args` payload. The previous malformed call could close the carrier and repeatedly
reload initialization directories after reconnecting. Three strict HTTP cases
reproduced this failure before the fix; the related 51 checks pass afterward.
Share UI checks passed (13), and six independent header geometry cases passed.
The reported input-area disappearance was not reproduced by the 11 focused
existing checks; its exact cause is not asserted to be the proxy failure.
Only WebUI is updated; Workers, Executor and production data remain unchanged.
See `../audits/2026-10-08-header-share-and-remote-reconnect.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-192339`.

183606 restores native conversation sharing through the existing sidebar menu,
share dialog and snapshot renderer. Shares contain a fixed, read-only snapshot;
explicit Update refreshes the same link. Referenced images, attachments and
captured workspace downloads use share-scoped authorization, and revocation
invalidates their access without deleting source files. Sharing retains the
existing sign-in requirement and does not grant source workspace access.
Only WebUI was restarted; all four Worker container IDs and production data
volumes remain unchanged. Focused backend checks passed (150 initial and 52
final), share UI checks passed (14), and the isolated packaged-browser sharing
acceptance passed with no model calls or page errors. This is not a full GUI
lane pass. The private fixture and its credentials were removed after deployment.
See `../audits/2026-10-08-sharing-restore.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-183606`.

The repair is deployed under the user's explicit immediate-update instruction.
WebUI and all four workers are healthy; the main port and public API report the
release above. The 013113 repair and 023643 follow-up update WebUI and all four Workers. Database, uploads and
existing V4 volumes were retained without
a release-wide data migration. Compatible active Executors retain their old
image until the existing idle lifecycle replaces them; they are not force-deleted.

023643 preserves the loading repair below and corrects authoritative New API
reasoning and raw Gemini output counters. Context remains on the same native
projections used by the Context plugin. Unknown receipt reasoning is omitted,
not shown as a fabricated zero; reasoning is not a fifth billing bucket.
The existing receipt reader now makes at most six one-second pending follow-ups
after turn/end, then retains the original backoff. Actual quota settlement and
the final-byte drain remain unchanged. Owner-scoped raw JSON reads also stop
the existing surrogate-related cleanup query failure while retaining uncertain
references and the original context rows.

Focused follow-up checks passed: receipt/backend 131, billing reader 20, usage
panels 48, native Context 55 and cleanup 22. Both builds, offline overlay replay,
actual packaged bytes and the final assembled inspection check passed. Its first
attempt used the fixture's old container IP after recreation and failed before
loading; the original report is retained alongside the corrected-origin result.
The real GPT-6-Astra compaction and continuation both succeeded on the shipped
013113 artifact, adopted the checkpoint and retained three test facts. Upstream
compaction usage was zero, so there is no measured token-saving percentage.
See `../audits/2026-10-08-context-receipts-and-settlement.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-023643`.

013113 keeps ordinary draft folder changes in the current native Session and
preserves the composer, draft and resolved model. Files, uploads and tool
execution use the newly bound directory; the first Send freezes the binding
before asynchronous billing or file preparation. Resident native reconnects
wait for the replacement snapshot, and the existing Trajectory/Chat tabs are
available in the embedded interface. Runtime prompt context reports the actual
execution directory without starting an Executor just to read that metadata.
Repeated KaTeX results use a bounded cache without changing the formula DOM,
MathML or copy behavior.

The same isolated loading fixture passed the candidate run and the separate
Trajectory-to-Chat check with zero provider POSTs and no page/console errors.
Folder A/B editing became available after 126.2/125.4 ms, compared with
227/217 ms in the original bounded sample; the Session, model and draft stayed
present without a native follow snapshot. Short history was 241.2 ms and the
synthetic long history was 637.6 ms to editing, 908.3 ms to the content checkpoint.
Fresh-browser loading was 1409.9 ms. These observations include probe overhead
and are not production latency statistics or a full browser-lane pass.
The final source GUI check passed 10,152 tests with one skipped. Packaged-file
checks matched 4,897 WebUI, 881 Worker and one reused Executor file. Main/public
version identities and five healthy production services were verified.
See `../audits/2026-10-08-loading-binding-and-inspector.md` and
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-013113`.

The previous 203800 repair restored owned attachment read paths, file-bearing
message editing, compaction localization, public model identity and canonical
folder files. See `../audits/2026-10-07-attachment-edit-compaction.md`.
225000 restores confirmed-blank display and scoped model catalog reuse, keeps
folder preparation outside history display, and corrects statistics, formula
layout and billing wording through their existing owners. Offline overlay
replay, both builds and actual packaged-file comparisons passed.

233652 reuses the existing workspace binding response for GET, history open and
all four successful folder PUT paths, including its authorized model-directory
scope. This prevents a folder switch from unnecessarily reloading the model
catalog. The shared file preview title now truncates long names, exposes the
full name on hover and retains room for its close button.

Focused follow-up checks: 188 backend and 37 frontend checks, 20 Chromium title
geometry cases, WebUI build and 4,897 packaged-file comparisons passed. Two
assembled folder switches retained the iframe, conversation, draft and model,
made zero model-catalog RPCs and showed no outer loading overlay. Actual editing
became available after 221.6 and 205.1 ms; sending was checked without submitting
a prompt. Necessary binding and native initialization remain, so this is not a
zero-latency or full-site speed claim. The private fixture and its credentials
were removed without touching production data or backups.
Latest evidence: `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261007-233652`.

The preceding 225000 GUI checks: 10,132 passed and one skipped; 434 related
backend checks passed.
The single formula browser replay passed after manually reviewing its precise
non-math UI golden differences. An inadvertently broader browser invocation was
interrupted with independent failures preserved; it is not a fully passed browser
lane. The same isolated fixture passed nine primary and nine auxiliary retry
samples with no paid provider calls. All seven warm switches avoided their previous
model catalog RPC. The first auxiliary run had one intermittent draft-clear timeout;
it remains unlocalized and recorded, even though the retry and four native/input
clear diagnostics passed. Small synthetic timings are not a full-site speed claim.

Evidence: `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261007-225000`.
See `../audits/2026-10-07-chat-loading-reuse.md` for the complete failure and
measurement boundaries. `VERSION_NOTES.md` was not changed.

The earlier 2026-10-07 00:06 upgrade reconciled live 0.7.3 histories and retained
0.8.0 histories. All 23,658 candidate sessions, attachment unions and credentials
were verified; one divergent history was preserved as a recovered branch using
the application's fork writer. No additional history delta appeared after
writers stopped. Original worker volumes and migration backups remain available.
Database, uploads and workspace data were not restored from backup.

Evidence for the preceding repair is in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261007-070535`. Packaged-file
integrity and four actual assembled scopes passed: readonly native/legacy
search, shared-folder files and resident moves, idle retirement recovery, and
live Markdown settings. These are combined reports, not one complete replay;
the unchanged final Worker reused its actual one-prompt idle recovery evidence.
Prior failed reports remain preserved. Main/public release identities and all
five production service images were verified. No paid provider requests were
made, and production model latency or native Windows Office clipboard behavior
were not tested.

The startup log scan identified one preexisting malformed Unicode JSON record
blocking a workspace cleanup reference check. The cleanup source is unchanged
from 055404. Cleanup safely deferred and released its leases before deletion;
user files and the original data remain untouched. This issue is separately
recorded in `known-preexisting-cleanup-issue.json`. The isolated namespace and
private fixture state were removed, together with four unused candidate images;
production and rollback images and migration backups were preserved. A later
user-authorized cleanup removed the three unused 0.7.3 images and nine obsolete
0.8 candidate images, 27 temporary artifact/backup directories and 297 test
files. Production conversations, workspaces, database volumes and migration
backups were not cleanup targets. That cleanup retained the then-current
release artifacts and 055404 rollback images.

The final 0.8.0 cleanup removed five unused 055404/070535 WebUI/Worker and
233410 Executor images, plus 1,822 confirmed temporary directories, duplicate
build closures and a synthetic GUI snapshot backup. Docker reported 50.37 GB
reclaimed from unused build cache older than one hour. Current service image
IDs and container IDs remained unchanged, all five services remained healthy,
and the main/public APIs still reported 233652. Current and 225000/203800
recovery images, all volumes, original conversation data, uploads, workspaces,
formal migration backups and the old native recovery backup were retained.
No service was rebuilt or redeployed for this cleanup. See
`../audits/2026-10-07-0.8.0-final-cleanup.md` and
`/home/wanglab/.cache/wanglabai/cleanup-commit-0.8.0-20261007-final`.

The exact CORS origin list includes the public site and the existing intranet
entry `https://10.201.2.89:3000`. Socket.IO validates browser WebSocket origins
against this list; an omitted entry can serve pages but cannot connect events.

Scheduled idle deployments wait for user inactivity and idle conversations. Use
`update-when-idle.py` with its default activity checks: no user activity in the
last 180 seconds, no active runs or unfinished jobs, and no running sessions on
any Worker. Require three idle observations and the final recheck. Release
`0.7.0-20260924-185149` used `--conversations-only` after the user explicitly
requested deployment now; all runs, jobs and Worker sessions were idle. Future
scheduled updates retain the default user-inactivity check unless explicitly
overridden by the user.

Run from the repository root:

```bash
docker compose --env-file wangh/deploy/production/.env -f wangh/deploy/production/compose.json up -d
```

The backup contains a PostgreSQL custom dump, uploaded/generated files, native
worker histories, workspace files, and private deployment configuration.
It is complete only when `COMPLETE.json` exists. It was taken online; database
and mutable file timestamps may differ. Keep backup permissions private.

The current source tree and its lockfiles are the build inputs. Development
dependencies and generated test/build outputs can be reinstalled or rebuilt.
Do not use Compose `--remove-orphans`; another service shares the project label.

The runtime overlay Dockerfile defaults to the retained 233652 WebUI, 225000
Worker and compatible 203800 Executor images. Keep these images, including the
Executor used on demand, the preceding 225000 WebUI and the 203800 WebUI/Worker
rollback pair. Obsolete 055404/070535 WebUI/Worker and 233410 Executor images
were removed after checking all container image references. Supply
explicit `WORKER_RUNTIME_IMAGE`, `EXECUTOR_RUNTIME_IMAGE` and
`WEBUI_RUNTIME_IMAGE` build arguments when using different dependency bases.

User execution quotas cover DSH and Terminal. WebUI is the shared control plane
and is not charged against a user's memory allocation or placed in the Terminal
parent cgroup. Separate service or host memory limits remain operator controls.
`AGENT_USER_MEMORY_BYTES` supplies each private executor's ceiling;
`AGENT_SHARED_MEMORY_BYTES` is the configured execution budget, not host memory
telemetry. The four DSH workers have their own Compose service limits.

In deployments using the separate legacy Agent dispatcher, its memory
reservation ratio is active workspace leases multiplied by the per-user ceiling,
divided by the configured shared budget. It does not read or subtract WebUI's
process memory. Production uses local dispatch, so an absent legacy Redis status
is unavailable data, not a report of zero memory usage. Actual usage and parent
cgroup enforcement require independent host/container measurements.

Subagents and workflows have separate Extensions switches and default off.
Saved personal defaults seed new conversations; existing conversations retain
their own selections. Ordinary tools remain available. Conversation Files in the
workspace manager does not accept uploads; composer and folder uploads retain
their existing destinations.

Capability choices update immediately, show save status and revert on failure.
Concurrent saves merge only the changed choice; switching accounts cancels old
requests and loads the new user's defaults. Extension hints appear beside the
menu, dismiss on click or scroll, and keep the standard neutral menu styling.

Administrator access to other users' conversations and global conversation
exports are disabled with `ENABLE_ADMIN_CHAT_ACCESS=false` and
`ENABLE_ADMIN_EXPORT=false`. Users retain access to their own conversations.

`WANGLAB_MODEL_REASONING_OVERRIDES` declares channel-specific reasoning levels
by native provider/model ID. The model picker and request adapter share these
declarations; other models inherit the installed Pi catalog.

Connection model rows expose `catalogProvider` separately from the wire API.
Responses routes using xAI tools must declare `xai`; sharing the Responses
protocol with OpenAI does not identify the provider. Model metadata may set
`dsh.reasoning` to a supported default effort. The selectable directory and
run-scoped profile preserve that same default, while an explicitly selected
user effort takes precedence. Boolean discovery flags are not effort defaults.

During maintenance, `python -m open_webui.utils.repair_chat_files` reports
historical attachment links and orphan candidates. `--apply` backfills the links
and queues orphan cleanup after a current backup. It preserves chats and drafts;
uncertain native-fork attachments are reported for a separate audit.

`Dockerfile.runtime` packages WebUI, Worker and Executor code over the preceding
production runtime and installs the pinned Data Charts Python dependencies. Build the
DSH libraries and web bundle with `DSH_CLIENT_TITLE=WanglabAI pnpm run build`,
then deploy the upstream runtime closure with pnpm into a standalone directory using the same flags
as the root Dockerfile:

```bash
pnpm --config.inject-workspace-packages=true --config.dangerously-allow-all-builds=true deploy --filter dsh-python-runtime-closure --prod <directory>
```

Run this command from `wangh/dsh`. The injected deployment includes the vendored
dependencies inside the output; legacy deployment leaves links to the checkout.
The runtime closure supplies the Host capability peers used by dynamically
loaded plugins. Deploying only the CLI omits these peers even when `dsh --version`
succeeds. Its executable is `node_modules/@deepseek-ai/dsh/lib/bin.js`.
The full build uses `native/system` for the Landlock launcher and the stable
Node-API lock binding. Validate the packaged Web profile and a SessionController
RPC inside the image before marking a build releasable.
Pass that directory as `--build-context dsh-artifacts=<directory>`
when building the `dsh-worker` target. The `executor` target needs no extra
context. The `webui` target uses the root `npm run build` output through
`--build-context web-artifacts=./build`. Pass the same `BUILD_VERSION` and
`BUILD_HASH` to every target and `APP_BUILD_HASH` to the WebUI build.
The generated `webui-build.json` records that frontend identity; packaging
rejects missing metadata, `dev-build`, or a different backend identity.
Worker and WebUI dependency filesystems are copied into a single base layer
before replacing application code; the Executor flattens its completed installation.
Both approaches avoid Docker's layer limit after repeated releases. The WebUI target retains its runtime environment, entrypoint and health
check explicitly after that copy. The Executor also restores its workspace,
browser executable, entrypoint and health check. Open Terminal is installed
from the local source package so its wheel metadata and HTTP version agree.
The root Dockerfile includes the same Data Charts requirements. Other runtime
dependency changes use that complete image build.

## 0.8.0 repair

Release `0.8.0-20261005-070020` restores Chat tool and compaction registration,
uses the current Work run for executor routing, and restores native conversation
exports. It retains the current Worker data volumes and performs no session
format conversion. Settings, preview controls, image controls and the composer
reuse their existing components. Preset surfaces share concurrent catalog
requests; billing reads avoid fetching stored encrypted request payloads and
show receipt-deduplicated costs by model.

WebUI, all four Workers and new Executors use the same build identity. Packaged
startup checks cover client bootstrap/preload assets, session create/history,
stream transport and Executor Chromium. Deployment waited for zero active runs,
jobs and Worker sessions, followed by a final recheck. Evidence is stored in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261005-070020`.

The new repair backup includes PostgreSQL, all current Worker state, terminal
databases and deployment configuration. User uploads and workspace files remain
on the same volumes; the full pre-migration backup is also retained. Current,
preceding 0.8.0 and 0.7.3 images are kept for recovery. Standalone code-block
execution still needs a safe handoff to the existing terminal; no nonfunctional
Run control is exposed. Native Windows Office clipboard behavior has not been
validated on this Linux host.

## 0.8.0

Release `0.8.0-20261005-024210` uses DSH 0.2.1-alpha.1 with the OpenWebUI
management shell and native embedded conversations. Optional image generation
uses Flare while retaining the selected conversation model. Image model quality
and aspect controls follow the model capability configuration.

Worker state was migrated into separate release volumes, preserving the original
0.7.3 volumes and images for rollback. The complete backup includes PostgreSQL,
uploads, workspaces, terminals and all four worker states. Final V0 changes were
backed up and converted after stopping writers; source hashes and migrated
histories were verified before activation.

The user explicitly requested immediate deployment while browsing. Activation
used `--conversations-only --idle-observations 1` plus a final idle recheck.
The default scheduled policy remains three observations. A migration hook failure
restores the previous Compose configuration automatically.

The final migration converted 23,495 sessions into fresh release volumes while
preserving the 0.7.3 and previous 0.8.0 source volumes. Final source and output
hashes passed before activation. Original migration backups and 0.7.3 rollback
images remain available.

The isolated browser check used the final WebUI and Worker images with an Agent
dispatcher and Executor, and a mocked model provider. It verified first reply,
immediate edit, replacement-only history after reload, native editing shortcuts,
draft retention, Chat/Work switching, the workspace tree and the original left
ruler hover width. Earlier checks covered attachments, extensions, search and
LaTeX automatic rendering. This does not measure paid-provider latency or
multi-user production load.

All four production Workers and WebUI are healthy and report the release above.
Evidence is stored in `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261005-024210`.
Related rendering and performance decisions are in
[the upstream review](../UPSTREAM_REVIEW_0.8.0.md).

## 0.7.3

This release backports DSH tool-failure recovery, model-selection acknowledgement
feedback and expanded-directory refresh while keeping session format 0 and the
existing WangH integration. Open Terminal is 0.14.0, Drama Skills is 0.8.1 and
Smart Charts is 8.4.0. Source decisions and compatible adaptations are recorded
in [the upstream review](../UPSTREAM_REVIEW_0.7.3.md).

The Executor installation is flattened to two filesystem layers, with matching
Open Terminal package metadata and HTTP API version. Existing Executors retain
their running image until their normal lifecycle replaces them. Release evidence
is stored in `/home/wanglab/.cache/wanglabai/builds/0.7.3-20260929-141116`.
All three release images and frontend/backend build identities are aligned.

## 0.7.2

Native DSH conversations receive live replies directly from the Worker. The management relay checkpoints recovery state during streaming and publishes the final response and usage once; it does not mirror partial replies into legacy completion snapshots. This keeps turn completion and sidebar activity from waiting behind duplicate response writes. Public API callers retain streaming response events.

The market includes the optional Drama Skills workflow as one bilingual entry, using the existing skill card, examples, workspace editor and downloads. Its 11 stages and 246 resource files are copied unchanged from upstream v0.8.0; `UPSTREAM.json` records their hashes and source commit. Stages load on demand. Scripts run in the current user's Executor workspace with the existing Python, ffmpeg and ffprobe dependencies. Desktop Dashboard ports and automatic package installation are not used. External media adapters require that user's explicit configuration; Remotion is optional and not installed. Release evidence is stored in `/home/wanglab/.cache/wanglabai/builds/0.7.2-20260928-173135`.

This release retains the 0.7.1 attachment limits, cached Office previews, authenticated spreadsheet Worker URLs, single preview toolbar and image-generation timeout fixes. Deployment is authorized once all conversations and jobs are idle, verified three times and once immediately before service replacement.

## 0.7.1

Composer uploads use the shared attachments menu for files and folders, with nested paths retained on Send. A message accepts at most 20 files including images, at 50 MiB each. Workspace uploads keep the 512 MiB per-file cap and storage quota checks. No personal limit settings are added. Release evidence is stored in `/home/wanglab/.cache/wanglabai/builds/0.7.1-20260928-162559`.

## 0.7.0

LaTeX document previews reuse the initialized upstream conversion pipeline. Successive blocks, switching between source and preview, and saved edits retain rendering and source copying. Validation covers the reported paragraphs in component tests and the assembled browser snapshot; isolated image checks verify version alignment. Release evidence is stored in `/home/wanglab/.cache/wanglabai/builds/0.7.0-20260925-011138`.

Model settings reuse shared sorting controls and derive groups from model tags. Model import/export is removed. User editing separates cycle allowances from available credits; internal migration notes stay out of operation-history copy. Optional code previews reuse Markdown/KaTeX, retain source copying, and load LaTeX conversion on demand. Attachment upload uses one menu, and shortcut labels match the registered actions. Validation includes 233 focused tests, three bilingual/mobile model-settings scenarios, two assembled browser checks, and 55 isolated image checks. The full GUI run retains 18 confirmed baseline failures; static baseline findings are recorded with the release. Release evidence is stored in `/home/wanglab/.cache/wanglabai/builds/0.7.0-20260925-000624`.

Billing totals and credit deductions now use the same settled New API receipt: non-image generation is multiplied by 1.05; image generation and model unit prices remain at upstream rates. Model settings reuse a modal-scoped selector and restore saved title, pinned and default choices. Configuration import/export is removed, and View Updates uses the existing user menu and changelog dialog. This patch passed 145 focused backend tests, three browser scenarios and 51 isolated image checks. Release evidence is stored in `/home/wanglab/.cache/wanglabai/builds/0.7.0-20260924-185149`.

The image-delivery hotfix follows validated same-origin redirects and same-host
HTTP-to-HTTPS upgrades, rejecting empty downloads. Three affected image replies
were restored in their original branches from the existing upstream outputs,
without generating images again or changing billing records. This backend-only
release reuses the matching frontend and runtime build identity
`0.7.0-20260924-163121`. The fix passed 36 focused backend tests, 27 WebUI image
startup checks, and original-image preview, download and native-history checks.

Tooltips observe their size without synchronous bubble measurement. Cancelled
streams discard queued frames, nested tool updates publish once per animation
frame, and finished executor commands release cancellation listeners. History
loads prefer complete recent turns within the existing hard limit; closed math
fences render while the rest of the reply is streaming.

Conversation search now reads normalized message rows instead of repeatedly
scanning multi-gigabyte chat JSON. Migration `c8d9e0f1a2b3` backfills lightweight
search text without duplicating attachments or tool output. Chat saves synchronize
only missing rows and the current message, and database health probes use
short-lived connections so history loading does not accumulate transactions.

The current release is built from the original checkout. The additional internal
worktree has been merged and removed. Blank conversations reuse their connection,
and sidebar resizing uses the existing layout signal to defer timeline measurement.

Long-paste preferences persist per user. Attachment hover previews restore text
at the caret. DSH and Svelte share Open WebUI's extracted CSV formatter, with
HTML/TSV clipboard data for spreadsheets. Whole-reply and selected copying share
semantic HTML with MathML while retaining the message-copy-enhance conversion.
Native Windows Word versions and document compatibility modes still require
Office validation; browser clipboard checks do not certify every Office version.

History search uses the same DSH renderer as conversations over owner-scoped,
read-only transports. Preview switches reuse one iframe and old conversations
use the existing history projection without creating sessions or charges.
The input icon shows search progress, obsolete requests are cancelled, and
selection survives result reordering. Packaged browser checks cover legacy and
native previews, formulas, tables, resident switching, and access restrictions.

Tagged-equation copies replace KaTeX spacer cells with a borderless,
document-width label layout while retaining editable MathML, source TeX,
ordinary line breaks, mathematical matrices and aligned equations.

Reasoning-only and interrupted replies keep their text and turn metrics. Confirmed
New API receipts supply displayed usage; queued requests do not replace settled
turns. Compact ledger summaries accelerate billing and analytics while preserving
the original receipts and balances. Migration `b7c8d9e0f1a2` is applied, with
185,394 billing rows populated and no missing summaries at deployment.

WebUI and all four Workers are healthy. Public and local version endpoints and
frontend metadata agree on the release above; newly created Executors use its
matching runtime. Existing user Executors retain their compatible running image.
No model runs, unfinished jobs or native worker tasks were active at the switch.
PostgreSQL, Redis and New API were not restarted.

The release manifest, exact image IDs and validation logs are under
`/home/wanglab/.cache/wanglabai/builds/0.7.0-20260924-175410-imagefix`.
Focused browser, client, backend and migration checks passed. Broader test-suite
failures remain recorded in [the internal verification notes](../INTERNAL_0.7.0.md);
the release does not claim a passing full suite.

This release passed 41 isolated image startup checks and deployed after three
idle conversation observations. `update-when-idle.py --conversations-only` allows
users to remain online while requiring zero queued/running requests, unfinished
jobs and running native sessions across all four Workers. Omitting the flag also
requires no recently active users. Failed or incomplete activity checks postpone
deployment. Local port 3001 and the public origin report the same build identity.

## 0.6.12

Grok 4.7 declares xAI independently of its shared Responses connection. Its
catalog and dispatch profile use the same four reasoning levels and `high`
default; an explicit user choice takes precedence. Native search and function
tools retain xAI routing. The static price table follows New API's input 1.75
and output 5 per million tokens; the retired Grok 4.5 entry is removed.
Connection editing exposes the provider per model and clears obsolete aliases
when it changes. Existing capacity and compaction settings remain authoritative.

Default-workspace terminals omit internal paths and conversation IDs. Project
terminals display their folder name. Mode, delegation and remaining-capacity
descriptions use the existing menu styling and concise bilingual text.

All three images share the version and build identity above. Startup checks use
disposable containers without production mounts. The approved release waits for
no recently active users, no active requests/jobs and no running native sessions
before activation. The pinned Compose manifest, image IDs, checks and deployment
state are recorded in `/home/SATA/WanglabAI/builds/0.6.12-20260922-165245`.

## 0.6.11

GPT Responses routes can use native compaction. Checkpoints retain the complete
returned input window and validate the model, owning session and connection
identity before reuse. Switching models or branching restores the original
history. Explicitly unsupported routes fall back to a text summary using the
current model. Summary generation uses a lower supported reasoning level and
a 16,384-token output budget bounded by the model's available capacity; truncated
summaries are rejected. Recent context, tool call/result pairs, file-operation
records and the administrator's compaction threshold remain in effect. Original
conversation logs are preserved.

The release probe for `gpt-5.6-sol` returned upstream HTTP 503 with
`model_not_found` for its compact route, so that route uses the same-model
text fallback. Native compaction and state reuse are covered by local protocol
tests; a live native continuation was not available through this channel.

Turn usage shows the recorded reasoning level. Image turns show their recorded
model, quality and aspect ratio without token/cache statistics; historical turns
without those parameters do not borrow the current selection. Image-chat title
generation selects an available text model visible to the user and retries
transient failures once.

WebUI and Worker share the release version and build hash. The unchanged Executor
keeps the compatible 0.6.11 runtime tag listed above.
The deployment record, focused checks and startup logs are stored in
`/home/SATA/WanglabAI/builds/0.6.11-20260920-012923`.

## 0.6.9

Workspace downloads and original-file previews use Starlette `FileResponse`,
as in OpenWebUI. The executor keeps an authorized file descriptor open while
streaming, and both WebUI download routes forward `Range`, `If-Range`, lengths,
validators and partial-response status. `HEAD` is supported. Rendered Office
previews keep their existing conversion behavior.

The existing database-leased cleanup worker schedules one daily recycle-bin
sweep per user. The storage manager reads at most 32 metadata records per page
without starting user executors. Only entries deleted at least 30 days earlier
are eligible. Surviving private conversation/branch workspaces, linked uploads,
running sessions and references found through the native project-chat search
index are retained. Incomplete reference checks defer deletion.

The manager and executor share a filesystem lock for restore/purge operations.
Deletion receipts remain until quota accounting commits, so a restart or a
failed database write resumes safely. The runtime overlay also replaces the
installed Terminals backend and proxy; updating only the WebUI API files would
leave retention unavailable. The worker runtime is copied into one base layer
before packaging, keeping repeated releases below Docker's filesystem layer limit.
The worker entrypoint enables Node's module-loader internals for Cordis profile
settings watchers; browser HMR remains disabled by the production patch.

Billing and analytics aggregate the same settled ledger entries, independently
of conversation edits, branches and deleted history. New API request IDs deduplicate
charges across native and relay events; stopped or failed requests still settle
when their upstream receipts arrive. Billing refreshes visible live periods every
30 seconds, and analytics shows model/user expenses without the retired ratings
dialog. All billing lists, counts, totals and analytics require an existing user;
historical ledger entries for deleted users remain stored but are excluded from
these views. Active users' deleted chats and branches still retain their actual costs.

Subscription statuses, expiry counts and event history also require an existing
subscriber, and balance reconciliation skips removed accounts. The unfiltered
subscription overview uses three database queries, with status counts aggregated
in one query. Subscription statistics, ledger reads and periodic reconciliation
run outside the HTTP event loop.

Billing panels display independently as their data arrives. Billing and analytics
cancel superseded requests, and periodic billing refreshes do not overlap.
Conversation navigation refreshes only affected folder lists; workspace history
checks read a run ID without loading the stored request payload.

Model requests use bounded image copies while previews and downloads retain the
original files. The DSH attachment provider caches resized copies and both model
adapters use their actual encoded MIME type. Source and request limits are
documented in the attachment-local package. Image admission failures start no
model call; local encoding attempts do not retry or charge an entire run.

The image-limit backend update reuses the existing frontend artifacts and their
build hash. WebUI and DSH use the same single-image admission limit; the browser
receives it from DSH's image-limits projection. Model-request copies retain their
separate size limits.
