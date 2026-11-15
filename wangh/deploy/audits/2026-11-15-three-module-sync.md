# Three-module synchronization — 2026-11-15

The source synchronization is deployed in release `0.9.1-20261115-020200`.
Production activation completed on 2026-11-15 at 02:58 Asia/Shanghai.
New API builds, production databases and user conversations are outside this release. The ByteDance model-group icon was separately saved through the
existing application configuration API.

## Changes applied

| Module | Applied update | Local integration |
| --- | --- | --- |
| OpenWebUI | Selected OAuth and audit-body fixes from upstream reference b0e6098e940942281d9c83f3529ea117287a3a22 | Existing conversation/trace, settings, market and file-management UI retained |
| Open Terminal | 0.16.6 to 0.17.13, commit 9c31278f195ecc825c19e967b27389cabc77367a | Session cwd, PTY setup, credential filtering and process limits retained |
| Terminals | Upstream baseline 0.3.1 to 0.4.2, commit 8201ec7b079efb609c0a87a29a5abf493b428d0b | Compatibility overlay retains policy/user/session APIs and existing database schema |
| DSH | Baseline remains 0.2.2-rc.1 | Existing Wanglab UI and runtime overlays retained; no wholesale rc.3 replacement |

OpenWebUI adopts 14c2cad84791580661d44bb6a5f10e09ba53aca5 for transient
OAuth failures and a7e51207c01769eae2b1bfd88f9bd138832cc99d for request/response
audit redaction. Temporary discovery or token endpoint failures preserve the
stored grant; definitive authorization rejection retains existing behavior.
Detailed records are in 2026-11-15-openwebui-sync.md.

Terminal adopts shared watcher threads and compatible process/start-directory,
setup and image-policy changes. Production Executor images remain local-only;
the generic-terminal image-pull helper cannot pull an Executor image.
The upstream template API and separate-database migration are not enabled.
Detailed records are in 2026-11-15-terminal-sync.md.

The runtime filesystem and subprocess adapters now support a valid session
routing context even when agent.model is absent. Model selection still takes
priority; legacy request-context and request-header routing remain available.
No authentication or workspace isolation checks were removed.

## Model presentation and reasoning

- Provider ordering follows OpenAI, Anthropic, Google, xAI, DeepSeek, Moonshot
  AI, ByteDance and Z.AI. The existing image group remains separate.
- The supplied ByteDance SVG is stored in both existing model-group asset
  locations. Its drawing is centered at 90% scale inside the original viewBox.
  The saved model-group icon uses the same scaled artwork.
- The existing model hover-card description reserves two 18px lines, avoiding
  height changes between one-line and two-line descriptions. Its full text
  remains available through the description title.
- Doubao Seed 2.1 Pro exposes off, low, medium and high through the shared
  model reasoning policy. On Chat Completions routes, the existing adapter
  maps this to thinking.type and reasoning_effort. Manufacturer metadata does
  not select a protocol. Existing explicit deployment overrides are retained.
  This validates local configuration/serialization; it is not a live paid
  verification of every upstream reasoning level.

## Validation recorded

- OpenWebUI OAuth and audit regression tests: 35 passed.
- Terminal source/runtime suites: 250 passed; the local-only image-policy
  follow-up: 22 passed.
- Cross-module backend contracts: 232 passed; runtime Node tests: 21 passed.
- Shared model reasoning policy tests, including Doubao: 29 passed.

These are focused source and mocked-interface checks. Production build/startup
evidence is added after release activation. Terminal overlay replay was
verified in its separate synchronization record.

## Plugin backports in the current release

The dedicated 6.1-sol review verified the local reference HEADs against remote
default HEADs: DSH 39163dd30f703a79079e2d2446545cff3c453738, desktop
d7f1cb363b5e7320d2d3ed17c2a82d8ef6d4149f and graph-memory
5841b1987c3967998818764c9d4238add5f3aa7c.

| Backport | Useful change | Preserved integration |
| --- | --- | --- |
| Compaction, 9ebb02afb7 and 77e491f9b0 | Route summaries through the last answering model after a smaller model rejects the context | Preserve local model selection, session routing and persisted request metadata |
| Fetch, 02e5c89fdd, 38921fcac5, 2e65fefdd9 and c20a2bee3a | Bounded transport-cause diagnostics and clearer localized failures | Retain our search/fetch switch, tool pricing and network policy |
| Skills, 514ceb0438 and 4f62401683 | Distinguish missing skills, invalid definitions and read failures | Port call sites together; retain scoped restrictions and office skills |
| Subagents, d2d79aae65 | Distinguish provider/model/workspace and continuation failures | Update error codes and throw sites together |
| Web arguments, 6b87d9ce22 and 4f62401683 | Report blank URLs and invalid tool arguments consistently | Integrate with the existing web tools instead of adding a second tool path |

Graph-memory already has a localized Python implementation with per-user graph
construction, personalized PageRank and reciprocal-rank fusion. Directly
installing the Node plugin would duplicate that integration. Desktop installer,
window and OS-specific launch changes do not apply directly to this cloud web
service. This review checked relevant code/history and default HEADs; it was
not a full audit of every plugin or proof of production plugin activation.

## Release packaging

The release rebuilds the OpenWebUI frontend/backend, the complete deployed DSH
runtime closure and the Executor source. All three image roles use release
identity `0.9.1-20261115-020200`. The retained DSH browser-resource archive
contains 2,233 URLs, including the previous archive and all four current
Workers. The Executor overlay pins the newly required desktop Python packages
and their missing dependencies to the versions exercised by the Terminal
synchronization environment; image dependency checks and the isolated
entrypoint/browser smoke passed. This does not enable a separate desktop
service or upstream Terminal database migration.

The existing tool row and localization dictionaries display classified HTTP
fetch transport failures. The shared Search title/icon and existing expansion
behavior remain. The focused UI suite passed 25 tests. Hosted gateway billing
and search/fetch routes retain their own transport behavior.

The separate [DSH version recommendation](2026-11-15-dsh-rc2-recommendation.md)
explains the rc.2/rc.3 migration tradeoffs. The baseline stays rc.1 with recorded
backports rather than a renamed or partially overlaid rc.2 baseline.

The idle-release helper now invokes the canonical production Compose instead
of its cached copy, including recovery commands. Its 16 focused tests passed.
Only the four DSH Workers and WebUI are named, with `--no-deps`; the Executor
image is selected through the existing application configuration and idle
replacement behavior.

The final Worker image is `sha256:b9bc292dbefa61ca144228099f22c4c4481a1cb1c5326e5bf57a2d3354ae5bfa`.
Its isolated startup smoke passed session creation, model selection, history,
search and WebSocket access with zero inference requests. The deployed closure
contains no broken scoped aliases; 88 browser packages, 99 factories and nine
asynchronous chunks passed artifact loading checks. The final DSH build passed
all ten build gates. Activation waits for zero running conversations, jobs and
native Worker runs; browsing users may remain online.

Detailed plugin behavior and focused test evidence are recorded in
[the plugin backport audit](2026-11-15-dsh-plugins.md).

## Production activation

The canonical production Compose selected the three final image roles. After
all running conversations and jobs ended and all four native Workers were
idle, the release replaced WebUI and the four Workers using explicit service
names and `--no-deps`. All five containers are healthy. `/api/version` reports
release, deployment and build identity `0.9.1-20261115-020200` with wire version
`rc1`. The WebUI image is `sha256:5fa9dd2eeff01065d352d0c0cc867fe6d28f5cbd9e35f4d29fdb25ab48f34d6b`;
the Executor image is `sha256:acab623f07976affb5e0d42ba49441544583774e239496257dd85ab7598fa663`.
The first confirmation exposed old Compose build environment values despite
new container images; correcting those three values and refreshing WebUI
completed release identity verification. PostgreSQL and Redis retain their
exact container identities and startup times. The configured Executor image
matches this release; existing Executors follow their normal idle replacement
behavior. No production migration, backup or New API build was performed.
