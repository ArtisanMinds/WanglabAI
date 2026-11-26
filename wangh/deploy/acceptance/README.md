# Complete host acceptance

For a Library or conversation release, run the gate against the built WebUI artifact from the repository root.

```bash
python3 wangh/deploy/acceptance/library-release-gate.py --build-dir "$BUILD_DIR" \
  --output "$RELEASE_DIR/library-release-gate.json"
python3 wangh/deploy/production/update-when-idle.py "$RELEASE_DIR" \
  --env-file wangh/deploy/production/.env
```

The first command runs the isolated backend and frontend suites and the Chromium
surface fixture. It reads the immutable source revision from `webui-build.json`
and verifies that the runtime source matches it. The second command checks the
receipt and the canonical Compose images before waiting and again before cutover.
The receipt must include a passing Chromium run and match the revision in
`release.json`. The updater looks up Library and conversation changes against the currently
running WebUI revision, so an unrelated release can proceed without a receipt.
Use the updater for those cutovers because a standalone Compose invocation has
no receipt check.

## Writing PDF viewport

Run `node wangh/deploy/acceptance/writing-pdf-view.mjs` from the repository root.
The fixture starts a temporary local Vite server and generates four multi-page
PDF revisions with Chromium. It checks that the viewer preserves page, zoom,
and scroll position on reload and retry, then resets the view for a different
project.

## Writing access and uploads

Serve the candidate build from a loopback WebUI instance with Library enabled,
a disposable database, and a local TeX broker connected to the compiler image.

```bash
node wangh/deploy/acceptance/writing-access.mjs http://127.0.0.1:8080
```

For a separate development frontend, pass its URL first and the loopback API
URL second. The script creates fixture accounts, a research group, and writing
projects. It creates the administrator on a fresh database or uses
`WRITING_ACCEPTANCE_ADMIN_TOKEN` from the disposable instance on a repeat run.
Chromium opens uploaded `doc/makefile` and `elsarticle.dtx` from the file tree
and a ZIP import. A read-only member compiles and downloads a real PDF, and the
script verifies the downloaded bytes and rejects a source write.

## Audit a research-group batch

Set `LIBRARY_BATCH_DATABASE_URL` to the PostgreSQL or SQLite database to inspect.
Run from the repository root with the embedding profile used by the Library deployment.

```bash
.venv/bin/python wangh/deploy/acceptance/library-batch-audit.py \
  --group-id "$GROUP_ID" --paper-id "$FIRST_PAPER_ID" --paper-id "$SECOND_PAPER_ID" \
  --embedding-profile qwen3-4b --output /tmp/library-batch-audit.json
```

Omit `--paper-id` to inspect every active share in the group. Repeat it for each paper
in a batch. The report keys results by paper, share and published `source_version`.
It checks recognition, the paper record and guide, materials, references, translations,
graph evidence and vectors using one read-only database snapshot. It records confirmed
gaps and missing evidence in separate fields. Missing external abstracts are counted
separately from missing bibliography entries. Exit status `1` means at least one
paper or stage could not pass. The script reads saved results and writes a local JSON
report without starting jobs or calling models.

For the host components' startup/navigation regression, run
`node wangh/deploy/acceptance/surface-lifecycle.mjs` from the repository root.
It compiles the actual main-conversation and search-inspection Svelte components
and reuses the existing Playwright/Chromium below. Unrelated host services and
frame documents are inert: it opens no server, container, provider connection,
or production data. It checks interrupted startup, stale window messages,
corrected initial models, resident model/locale/history changes, and the search
preview's ready/rebind handshake. This check does not measure full-page latency
or replace the complete host acceptance described below.

An accepted message edit names the Session it replaces. The native view keeps
that Session selected, opens the replacement's history off-screen and then swaps
selection, so the host keeps the frame visible but inert until the replacement
ACK instead of covering it. A binding without that announcement keeps the
original behavior: the loading state covers the frame until the replacement
acknowledges readiness. The lifecycle check verifies both paths: the temporary
native welcome page stays hidden on the covered path, stale messages cannot
finish either handoff, and the resident frame, attachments and current model
survive without route changes or extra workspace requests. Draft folder
selection remains visible throughout.

This fixture runs the built Svelte OpenWebUI host, its real DSH Worker, the local
Agent dispatcher and an on-demand Executor. Only the model provider is mocked.
The native iframe test harness alone does not cover this path. Prior full-host
evidence lives in `~/.cache/wanglabai/builds/0.8.0-20261005-024210/ui-smoke`;
that run's setup scripts were deleted during cleanup. The earlier `002005`
browser scripts retain useful selectors but did not include the dispatcher.

The fixture uses the existing `0.8.0-20261005-070020` images for dependencies,
read-only current source snapshots/build mounts, fresh SQLite databases and Worker state,
a random `whaccept-…` container namespace, ephemeral Redis and one internal Docker network.
No host ports, production environment files, production data or production
volumes are used. The control plane has the Docker socket for its existing
Executor orchestrator; the new Terminals database contains only the fixture
user. Its Executor namespace, network and host data paths all belong to this
fixture. Executors receive only their own temporary HOME/workspace mounts.
Fixture workspace quotas are disabled because `/tmp` is not the production XFS
quota mount; this fixture does not validate production quota enforcement.

Build the two actual frontend surfaces and deploy the DSH runtime closure first.
Run the DSH commands from `wangh/dsh`; run the WebUI command from the repository
root. Keep the same build identity for a comparison pair; do not edit VERSION.

```bash
DSH_CLIENT_TITLE=WanglabAI pnpm run build
pnpm --config.inject-workspace-packages=true --config.dangerously-allow-all-builds=true deploy --filter dsh-python-runtime-closure --prod /tmp/wanglabai-080-acceptance-20261006/dsh-runtime
APP_BUILD_HASH=host-acceptance-20261006 npm run build
```

`prepare` writes a reviewable `compose.json` and copies the deployed closure into a separate readable snapshot before adding the same peer links as `Dockerfile.runtime`. Do not
change the input build while a fixture is running. Preparation starts no service;
its Docker calls only verify that the three dependency images exist.

```bash
.venv/bin/python wangh/deploy/acceptance/fixture.py prepare --state /tmp/wanglabai-host-acceptance-20261006 --dsh-artifacts /tmp/wanglabai-080-acceptance-20261006/dsh-runtime
.venv/bin/python wangh/deploy/acceptance/fixture.py up --state /tmp/wanglabai-host-acceptance-20261006
.venv/bin/python wangh/deploy/acceptance/fixture.py seed --state /tmp/wanglabai-host-acceptance-20261006
```

Review the prepared Compose file privately: it contains fixture-only random
secrets. `seed` creates a random test account with test credit and one managed
model named **Acceptance Chat** whose provider URL is `http://mock:8000/v1`.
It writes the browser's `origin` and `token` to `private/identity.json` with mode
0600. Do not print that file. Browser evidence should not store cookies, request
bodies or authorization headers. The model streams fixed Markdown, math and code
in 32-character chunks every 150 ms so streaming formula behavior is observable.
`prepare --mock-chunk-delay-ms` changes that delay; keep it equal before/after.
The host's non-streaming JSON title request receives the fixed structured title
`Host acceptance conversation` only when its title system prompt also matches.
Ordinary non-streaming requests retain the Markdown reply. This supports checking
title persistence and UI refresh; it does not evaluate real-model title quality.

The browser reaches the WebUI container's internal IPv4 address directly.
The acceptance runners use the repository's Playwright installation and its
installed Chromium. Set `ACCEPTANCE_CHROMIUM` to use a specific installed executable.
The browser runner uses real clicks in the Svelte host and its resident iframe.

Use the same seeded messages, viewport (1440×1000), locale, Chromium version,
mock delay, images and resource limits for before/after. A **cold browser** run
uses a new browser context with only fixture login injected. A **warm** run
reuses that context and iframe, then clicks New Chat or a visible history link.
A separate **cold Worker** measurement restarts only this fixture's Worker;
label it separately from browser-cache cold measurements. Historical timestamps
in the retained 024210 reports are evidence of prior coverage, not this task's
performance baseline. Seed long histories through the fixture's normal send
path or a separate disposable seed, never copy production histories.

For new-chat latency, start immediately before `page.goto` (cold) or the visible
New Chat click (warm), and stop only when the parent surface has
`aria-busy="false"`, its iframe is visible and not inert, and the actual composer
is editable. For history, also require a known persisted reply marker to be
visible. Record individual phase times for the first backend response, frame
document load, successful native follow snapshot/host ready, first visible
message and interactive composer; do not use `networkidle`, fixed sleeps or an
HTTP 200 alone as readiness. For first reply, separately measure click → prompt
RPC `result.ok`, first visible assistant text and finished response. Mock reply
timings do not measure a real provider or production load.

Stable selectors inherited from prior full-host checks:

- Parent: `[data-dsh-surface="conversation"]`, `iframe[data-dsh-conversation]`,
  `.surface-progress`, `.surface-error`, visible New Chat / Search controls,
  visible `a[href="/c/<id>"]` history links.
- Frame: `[data-composer-input][contenteditable="true"]`, `[data-composer-card]`,
  Send message, Chat / Work, Extensions, Image generation, and
  `[data-turn-tail]` with Branch into a new conversation.
- Preserve the same iframe element, `contentWindow` and `src` during history
  switching; ensure the new target session and reply are visible before stopping
  the timer. Exact mode-menu accessible names may include their descriptions.

`browser.mjs --suite followup` runs only the current assembled regressions: a
long deterministic emoji reply followed by at least 30 seconds without repeated
catalogue loads, WebSocket failure, document replacement or a disabled composer;
then default-workspace file upload and `@` reference, Markdown/source preview,
download, terminal light/dark colors and physical sidebar drag hit testing.
The existing mock recognizes `host-acceptance-emoji-regression` and places an
emoji across the former 119-code-unit response-preview boundary. This suite is
an addition to retained full-suite evidence, never a replacement claim that all
full-suite checks were rerun. Use only a frozen artifact and a fixture-only
identity. The report records WebSocket close events; Playwright does not expose
their close codes or reasons here.

`browser.mjs --suite assembled-repair` checks only cold draft/model selection,
one mock reply, history reload and resident switching, and folder draft rebinding
with one pending file. Its browser wall clock starts seven days ahead and moves
to thirty days ahead during the reply; the live duration must still advance
normally. Reports retain opening snapshot `serverTime` metadata without event
content. Run it only after both host build and deployed runtime closure are frozen.

`browser.mjs --suite plugin-chunks` checks a cold editable native composer, one mock reply, an on-demand Trajectory renderer chunk and the return to Chat, history reload and resident switching, and editing a historical prompt with a mock replacement reply. It samples visible native-home frames on history routes during these transitions and rejects plugin-loading console failures. This focused suite requires frozen matching WebUI and runtime artifacts and a fixture-only identity; it does not replace full GUI acceptance.

Before browser acceptance, check the deployed runtime's actual client JavaScript and asynchronous chunk closure:

```bash
node wangh/deploy/production/check-client-artifacts.mjs /path/to/deployed-runtime
```

`browser.mjs --suite assembled-current` checks only native and legacy search
inspection, shared original files after moving the current conversation into a
folder, and live Markdown preview preferences. Its search and file checks send no
prompts or file writes.
Its private fixture identity needs `assembledCases`: `searchQuery`, two
`nativeChats` with `id`, `sessionId`, `title` and distinct `marker`, a `legacyChat`
with `id`, `title` and `marker`, and `sharedFile` with `name`, `absolutePath`,
`text`, `heading` and `marker`. The first native chat owns that seeded Markdown
file and starts outside the fixture folder. Use fresh fixture-only histories and
files; never import production data. `fixture.py seed --case assembled-current`
creates these cases through the existing chat/history-import APIs, without a
provider prompt, and writes only the two fixture files through that test account's
workspace API. Run only after the assembled artifacts freeze.

For actual idle retirement, prepare the same fixture with
`--live-agent-idle-minutes 1 --live-agent-reap-seconds 1`. The native duration
schema and production defaults stay unchanged. This records an initial live
Agent, runs search and folder checks during its idle interval, observes the same
durable Session becoming unavailable through the read-only list API, and checks
the resident iframe, model, draft, attachment and history before sending exactly
one explicit mock-provider prompt. No polling read resumes the Agent; the prompt
must restore the same Session and add exactly one user turn. This optional idle
case is the suite's only provider prompt; browser file actions remain read-only.
`prepare --executor-image <existing-image>` can explicitly reuse the approved
Executor dependency while WebUI and Worker use `--image-version`; omitting it
retains the existing same-version default. This fixture never builds an Executor.

Retain screenshots of initial/warm drafts, completed and streaming replies,
history reload, edit/replacement, Chat/Work menus, settings/theme/width,
attachments and parent preview, workspace tree, and ruler dragging. Native
Windows Word/PowerPoint clipboard behavior is outside this Linux fixture.

Cleanup stops the fixture WebUI first, deletes only Executors whose exact
`openwebui.com/terminal-namespace` label matches the manifest, then removes only
this Compose project. It deliberately retains private files and evidence for
inspection; after exporting evidence, remove the verified temporary state
directory separately. No image cleanup or global Docker prune is performed.

```bash
.venv/bin/python wangh/deploy/acceptance/fixture.py down --state /tmp/wanglabai-host-acceptance-20261006
```
