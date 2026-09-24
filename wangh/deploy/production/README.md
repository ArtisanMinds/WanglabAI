# WanglabAI Production

- Release: `0.7.0-20260925-000624`
- DSH worker: `0.7.0-20260925-000624`
- Frontend build: `0.7.0-20260925-000624`
- New Executor runtime: `0.7.0-20260925-000624`
- Application source: `82b71d4da1443c70ec719f646eca88015b961508`
- URL: `https://seuai.chat`
- Host port: `3001`
- Compose project: `wanglabai`
- Persistent data: `/home/SATA/WanglabAI/production`
- Workspace: `/home/SATA/WanglabAI/wanglab-harness`
- Latest backup: `/home/SATA/WanglabAI/backups/production-0.6.1-20260911`

Production updates wait for user inactivity as well as idle conversations. Use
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

The runtime overlay Dockerfile uses the deployed 0.6.11 images as its dependency
bases. Keep all three images, including the Executor image used on demand.
Bootstrap a new release with explicit `WORKER_RUNTIME_IMAGE`,
`EXECUTOR_RUNTIME_IMAGE`, and `WEBUI_RUNTIME_IMAGE` build arguments before
removing obsolete image tags.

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
then deploy the CLI with pnpm into a standalone directory using the same flags
as the root Dockerfile:

```bash
pnpm --config.inject-workspace-packages=true --config.dangerously-allow-all-builds=true deploy --filter @deepseek-ai/dsh --prod <directory>
```

Run this command from `wangh/dsh`. The injected deployment includes the vendored
dependencies inside the output; legacy deployment leaves links to the checkout.
Pass that directory as `--build-context dsh-artifacts=<directory>`
when building the `dsh-worker` target. The `executor` target needs no extra
context. The `webui` target uses the root `npm run build` output through
`--build-context web-artifacts=./build`. Pass the same `BUILD_VERSION` and
`BUILD_HASH` to every target and `APP_BUILD_HASH` to the WebUI build.
The generated `webui-build.json` records that frontend identity; packaging
rejects missing metadata, `dev-build`, or a different backend identity.
Worker and WebUI dependency filesystems are copied into a single base layer
before replacing application code, avoiding Docker's layer limit after repeated
releases. The WebUI target retains its runtime environment, entrypoint and health
check explicitly after that copy.
The root Dockerfile includes the same Data Charts requirements. Other runtime
dependency changes use that complete image build.

## 0.7.0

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
