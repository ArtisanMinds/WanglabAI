# File reads, initialization and upstream review

Release `0.8.0-20261013-224151` packages the WebUI, DSH Worker and new Executor from the current application sources. Reference repositories under `subproject` are read-only inputs. The DSH base stays at `5badb15009ae1756c3afe0ae0cef1faafc290ccc`, version `0.2.1-alpha.1`, with the existing selected alpha.2 fixes and the recorded WangH overlay. Session format and `VERSION_NOTES.md` are unchanged.

## Repairs

| Path | Behavior |
| --- | --- |
| Native text reads | The existing signed Executor filesystem route can stream authorized UTF-8 bytes. The client decodes chunks without a full-file JSON allocation. Descriptor ownership, cancellation, binary rejection and legacy JSON responses remain supported. |
| File tree | Refresh the root and already-expanded descendants concurrently while retaining cached rows, scroll position, watches and cancelled-subtree cleanup. |
| Office preview | Query renderer generation and authorized source metadata concurrently; keep source/version checks and the existing conversion cache. The preview header timeout now accommodates the converter's queue and process deadline, and transport failures return native preview errors. |
| Native history | Retain the requested history as soon as its catalog row arrives instead of waiting for the complete catalog refresh. Superseded navigation removes its listeners and cancels its own wait. |
| Draft creation | Run managed-model synchronization alongside native session creation. Join synchronization before model selection, capability initialization and the readiness acknowledgement. |
| Authentication | Redis revocation-lookup outages return HTTP 503 rather than being treated as invalid credentials. First-entry authentication retries only transient failures; healthy authentication still makes one request without a retry timer. Only HTTP 401/403 removes the saved token. |
| Browser lifetime | Dispose the root layout's subscriptions, event handlers and timers. Abort checks prevent delayed settings/version responses from starting work after disposal. Account-profile refresh failures retain the current user. |
| Responses relay | A nonstream request owns its upstream post/read and a downstream-disconnect watcher. Disconnect cancels I/O, closes the response and joins the watcher without inventing usage or extending search deadlines. |

Raw streaming is available to newly created Executors. Existing Executors retain their JSON compatibility path until normal replacement. Directory/preview and initialization changes apply with the new WebUI and Workers.

## Timing evidence

The isolated real-HTTP file measurement used a synthetic 32 MiB UTF-8 file, three runs per implementation, identical line counts and two requests per run. Median full read/scan fell from 365.1 to 160.1 ms; the first decoded chunk fell from 349.5 to 57.5 ms. Client RSS growth fell from 159.2 to 41.6 MB. These establish the large-file stream benefit, not production click latency.

Controlled dependency measurements preserve request counts. With an injected 80 ms request delay, a three-level directory refresh fell from 241.7 to 81.1 ms and Office metadata preparation from 322.4 to 161.0 ms. Controlled BFF creation medians were 544 to 344 ms for a cold default draft and 343 to 263 ms for warm New Chat. A compiled-source browser simulation reduced history readiness from 680 to 276 ms. These measurements expose removed serial waits and must not be presented as production speedups.

Actual-image navigation uses isolated accounts, synthetic history and a mock provider with zero prompt requests or implementation mounts. Three alternating samples per image followed one excluded warmup. All 18 measured actions passed their effective-editor, expected-model, retained-iframe and persisted-history assertions, with zero page/console errors and 18 real follow snapshots.

| Effective-editor median | Previous image | Candidate image |
| --- | ---: | ---: |
| Fresh browser, ready services | 1,138.6 ms | 1,190.8 ms |
| Short native history | 226.2 ms | 231.5 ms |
| New Chat from history | 171.4 ms | 166.2 ms |

Fresh-browser ranges overlap: 1,132.8–1,348.7 ms and 1,153.3–1,394.2 ms. These small samples establish final-image readiness and retention, not a broad end-to-end speedup. The built Web profile still loads 59 entries. Remaining first-entry loading work is not claimed as solved. Exact assertions, images and results are in `navigation-image-comparison.json` under the investigation directory.

## Startup log findings

Docker and nginx evidence covers 2026-10-12 15:55:28.823603835 UTC through 2026-10-13 14:24:31.709657 UTC. Native event counts use the frozen 14:17:05.032153 UTC snapshot; later reseeded stores do not replace those counts.

Two Redis revocation lookup timeouts and five Office-preview header timeouts motivated the local repairs. No inspected current WebUI, Worker or Executor had an OOMKilled state or restart. Startup-transition nginx errors, empty-message watch endings and send-after-close warnings do not establish one common application failure.

The frozen native snapshot contains 45 failed tool results and one error-ended turn. New API reported 38 channel-error attempts across eight requests: one GPT HTTP 524, six Gemini requests with channel/model-availability HTTP 404/503 errors, and one Claude HTTP 503 that recovered through another channel. These are recorded separately from local application defects; HTTP 200 streaming headers alone are not proof of completion.

The 44 observed native text-read results have p50 100 ms and p95 232 ms; 43 are at or below 569 ms. The single 60,003 ms result was published after two searches in the same step. Durable results are committed in model order, so this does not establish a 60-second disk read. Hosted-search upstream requests can exceed the active preset's 60-second budget. This release removes abandoned local relay work; it does not change the core commit order or increase that search deadline.

## Reference updates

The audit covers DSH, desktop, the available plugin repositories and nine other reference projects. DSH reference HEAD is still `d743267388641bc76f17c45ce8b4c231aed1d32c`, the alpha.2 target already reviewed on October 10. No new core rebase is claimed.

Two maintained Pi fixes are added to the existing `@earendil-works/pi-ai@0.87.1` patch:

- Upstream `4b994d5e5` preserves incomplete/invalid Unicode-style tool text such as `\usepackage` without losing later argument fields, while retaining legal Unicode escapes.
- Upstream `34a8bb38b` converts image blocks only in Anthropic error tool results to the provider-supported text representation. Successful image results and durable history retain their image blocks.

The six existing incremental JSON-delta patches remain. The SDK version, image accounting and user image-compression policy are unchanged. The lockfile records the new patch hash and the production runtime closure contains the patched package.

The OpenWebUI no-cache repair already has a local equivalent. Existing attachment caches already merge concurrent and successful reads by SessionBinding and attachment identity. Desktop-only, unused MCP and unrelated terminal/preview changes are recorded in the review matrix without adding another loader, cache or preview implementation.

## Validation and limits

The GUI unit lane passed 10,227 tests with one skipped. Focused validation includes 225 backend model/RPC cases, 109 workspace client cases, 177 file/Office client cases, 36 Executor Node cases, 43 gateway cases, 97 backend file/Office cases, 57 auth/relay lifecycle cases, 152 Pi cases and nine root-auth API cases. Leaf TypeScript checks and affected translation-pairing checks passed. Root Svelte checking retains its previously recorded 315-error baseline and is not a passed gate.

Seven compiled root-startup scenarios and three disposal probes passed, including disposal while a Socket version request is pending. Healthy authentication added no retry wait or request.

The focused built browser replay passed startup, drafts, cold sessions and embedded-history/fork/reload/mode handling, real Host Office conversion/PDF loading and four Excel cases. Narrow upload runs passed submission, settlement and persisted real-file reads. Four existing test files were aligned with current locale labels, separate folder/file inputs and ordinary accessible removal clicks; product code and goldens were not changed for those test corrections.

The six-file assembled run still has failures: 17 passed and eight failed after the first helper corrections. Remaining document-label and UI/policy goldens describe earlier WangH behavior. Initial and subsequent failing runs, exact source equivalence and screenshots remain recorded in `dsh-built-browser-validation.md/json`. This is not a successful complete browser suite.

All three final images are checked against frozen artifact hashes, including the patched Pi package and runtime gateway. Installed Terminal/OpenTerminal code and versions are also checked. Deployment evidence records image IDs, unchanged persistent mounts and memory limits, local/public release identities and active-Executor preservation. No user-history or workspace migration is performed.

## Production activation

WebUI and all four Workers are running `0.8.0-20261013-224151` and healthy. Local and public `/api/version` return that same build hash and deployment identity. Isolated image checks matched 5,106 WebUI, 28,898 Worker and 500 Executor files; live checks matched all 5,106 WebUI files and 1,488 selected files in each Worker. Persistent mounts and memory limits match the pre-activation record. The running retained Executor kept its container, image and start time; another previously observed Executor was not running at verification, without an inferred expiry cause. New Executor images are selected for normal future creation.

The captured new-startup logs contain no traceback, ERROR/CRITICAL record, restart or OOMKilled state across the five application containers. The captured WebUI access records contain 228 HTTP 200 replies and no other status. This is a bounded startup observation, not a guarantee about future requests. Exact capture times and container state are in `new-startup-log-summary.json`.

Private evidence roots:

- `/home/wanglab/.cache/wanglabai/investigations/20261013-files-loading-upstream`
- `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261013-224151`

The reference inventories, sanitized startup audit, measured JSON files, exact commands, build logs, browser reports, packaged-file verification and activation records are stored there. Exported reports omit credentials, dialogue, uploaded contents and raw session exports.
