# 0.8.0 runtime recovery and native image admission

Deployed `0.8.0-20261011-035400` after the bounded 24-hour log investigation.
The audit window was 2026-10-10 03:02:10 through 2026-10-11 03:02:10 Shanghai;
WebUI container retention covered 22h16m and the proxy logs covered 24h.
Request durations were not logged, so the audit does not establish page-load
latency percentiles or attribute delays to memory exhaustion.

## Confirmed local failures and repairs

- Two automatic Host event replies omitted native `args`. Automatic delegation
  and user answers now reuse `HarnessClient.reply_event`; unrelated approval
  events continue to their owning client. The missing-envelope error was
  reproduced before the fix (3 failed, 2 passed); relevant transport/stream
  checks then passed 40 tests.
- Bare `stream_read_error` was treated as non-retryable. It now uses existing
  bounded TRANSPORT retry behavior. Authentication, quota, invalid-request and
  rate-limit classifications retain precedence. Provider/conversion checks
  passed 249 tests and the leaf bundle/type checks passed.
- 1,871 of 1,874 WebSocket 403s belonged to one expired draft. A resident draft
  now restores ephemeral metadata with its owned native session/root, current
  model, mode, filing folder and image generation options, then uses the
  existing rebind/ACK. User-owned root validation supports drafts filed after
  creation, including a changed project. Wrong ownership/identity is rejected
  before metadata is stored. Accepted prompts retire draft recovery. Saved
  history, planned navigation and normal first connection do not trigger the
  recovery REST call. There is no WebSocket constructor or fetch interception.
- Thirty-five WebUI-to-Worker handshake failures previously had insufficient
  diagnostics and only a connect timeout. An overall 12-second handshake
  deadline now excludes the established stream lifetime. Failure logs contain
  hashed owner/scope and classified errors, not credentials or payloads.
- A source-file search timeout escaped as HTTP 500. Search requests now share
  existing cancellation and partial-result handling; queued work skips failed
  Workers. Hover/focus no longer starts history queries. Partial results retain
  available links and Retry, and closing/navigation cancels the request.
- Three attachment failures used the same HEIC bytes mislabeled JPEG. Header
  detection and an off-event-loop maintained decoder normalize only the prompt
  copy to intrinsic PNG. Existing input/pixel/output limits and orientation
  apply. Normal PNG/JPEG/WebP/GIF avoid raster decoding. Uploaded originals,
  file receipts, generated images/downloads and the personal 320/480/640/off
  reading policy remain intact. Decoder dependency is pinned consistently in
  requirements, pyproject, lockfile and the runtime image.

## Focused evidence

- Recovery: 67 backend tests, 33 host helper tests, 105 native lifecycle tests;
  Chromium verifies no normal extra GET, guarded identity/options, one attempt
  per outage until matching ACK, unchanged iframe/unsent text/files, explicit
  Retry and authentication failure handling.
- Source search: 56 backend tests, 18 frontend tests and 5 Chromium scenarios;
  no browser exceptions. The directory-navigation case dispatches the actual
  row handler because the open modal blocks a physical background click.
- Images: 157 regression tests and 53 final focused tests. The public HEIC
  sample passed actual native attachment admission and Pi conversion at every
  personal reading setting. Private failed samples were checked only in memory;
  no original bytes, payloads or conversations were exported. No paid provider
  request was made for this repair.
- WebUI build, native bundles and leaf type checks passed. No full GUI suite
  was rerun or claimed. Offline DSH overlay replay passed without editing
  `subproject/`. Built image contents match 28,386 Worker and 4,960 WebUI file
  hashes; actual packaged HEIC decoding also passed.

## Upstream findings and deployment boundaries

The three Gemini failure histories convert locally to a valid declared
`functionResponse.name=read`, with its matching preceding call. No illegal
local tool name was reproduced, so no speculative renaming was added. Channel
quota/capacity failures remain upstream. Image-token estimation and Claude
256000/220000 context settings are unchanged; this does not claim to fix Kiro
usage accounting.

All five production services became healthy. Local/public build identity is
`0.8.0-20261011-035400`; persistent mounts are identical to the previous release.
Four Worker limits are 16 GiB each, totalling 64 GiB across those containers;
this is not a unified limit for WebUI and all Executors. There is no migration,
volume removal, database restore or Executor replacement. VERSION_NOTES.md
retains its prior SHA256. Rollback Compose and the prior images are retained.

Release evidence: `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261011-035400`.
Detailed audit and browser probes:
`/home/wanglab/.cache/wanglabai/investigations/20261011-24h-errors-latency`.
