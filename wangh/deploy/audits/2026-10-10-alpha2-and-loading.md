# Selected alpha.2 fixes and navigation latency

This release applies independent fixes from DSH `v0.2.1-alpha.2` to the existing
WangH integration. It preserves the OpenWebUI host, native DSH conversation
runtime, Executor boundary, current UI and durable sessions. Application code
lives in `wangh/dsh`, `wangh/runtime`, `backend` and `src`; `subproject` was used
only for reference and has no changes. `VERSION_NOTES.md` is unchanged.

The locked upstream base remains `5badb15009ae1756c3afe0ae0cef1faafc290ccc`
(`0.2.1-alpha.1`). The reviewed alpha.2 target is
`d743267388641bc76f17c45ce8b4c231aed1d32c`. Their comparison contains 512 non-merge
commits and 3,226 changed paths. Of the existing 779 local overlay paths, 223
overlap upstream changes; the existing synchronizer's non-mutating dry run
reports **84 conflicting paths**. These are different counts. This release
does not claim a complete alpha.2 rebase or change the persistence format.

## Changes adopted

| Area | Result and ownership |
| --- | --- |
| Stream idle timeout | Reuse alpha.2 `dbb150ff0e` and its retention correction `99670bab72`: each pending iterator read races its own deadline. The DeepSeek and Pi adapters abort and detach cleanup instead of awaiting a generator return queued behind the stuck read. Existing bounded retry owns recovery. |
| Pi transient failures | Map explicit provider overload/server/upstream errors to `SERVER` and stream-forwarding failure to `TRANSPORT`. Authentication, quota, rate-limit and invalid-request checks retain precedence. The previous Responses interruption repair remains. Alpha.2's `stream.ts` does not contain these local fixes. |
| Model directory | Preserve a pending catalog on an embedded target change only when its host-authored authority/revision match. Root unary HTTP reads can finish across a streaming connection reset. A failed old-route read gets one replacement attempt on the current accepted generation; credentials/settings changes still revoke stale results. |
| Chat/Work roster | Reuse successful reads within one connection generation as well as concurrent reads. Failed reads are not cached. Generation, relevant settings, custom declarations and trusted parent default-mode changes invalidate the result. Target changes still read a fresh roster. |
| Billing readers | Borrow the Context plugin's subscription-lifetime principle in the existing `BillingSource`: stop timers after the last UI subscriber leaves and refresh on return. Keep the result, binding, current request and account/path checks. Server settlement and reconciliation continue independently. |
| Deferred plugin UI | Register the existing Plugins panel, locale, controller and navigation synchronously; load its renderer through the existing module loader when selected. Keep loading/error/retry behavior, publish the new chunk, and inject existing pure helpers without duplicate implementation or a module cycle. |
| Route preparation | Remove a second canonical-model deduplication and move profile/signature preparation into the existing thread step. Authorization reads, worker locks, payload signatures, cancellation shielding and reconciliation remain in their existing owners. No new cache is introduced. |
| Remote event replies | Read the browser's native `payload.args` in the existing proxy and send the same named-argument envelope from `HarnessClient.respond`. Keep user/chat/client/event ownership, pending checks and replay rejection. Valid browser replies no longer become false 403 responses; server-originated replies no longer fail Host argument validation. |
| Resident recovery | Keep the active rebind request while a retryable error is displayed, allowing its matching recovery acknowledgement to restore the existing frame. New navigation and Retry still replace that request; stale acknowledgements and wrong session/root values remain rejected. Evaluate the existing busy expression after reactive rebind operations. |
| Workspace header | Measure the existing overlaid host controls through a same-origin iframe action and pass their footprint to the existing dock strip's end inset. Reserve space in the right dock header without changing the file toolbar, icons or interaction protocol. |

The image dependency tree and Pi SDK version are retained. New client chunks
must ship with their package manifest; source-only tests cannot establish that
the packaged module graph loads.

## Upstream changes intentionally kept separate

- Alpha.2's working-directory service affects hundreds of consumers, runtime
  context and durable events. Its compaction/admission context refresh must be
  adapted with the complete API and WangH's remote Executor directory ownership.
  Copying only the new system-prompt or agent-loop call site is incomplete.
- Agent/subagent teardown changes require the final lifecycle implementation,
  projection disposers and concurrent shutdown coverage. An intermediate Cordis
  cross-fiber change was reverted upstream; it must not be cherry-picked alone.
- Pi SDK `0.87.1` to `1.0.2` also upgrades OpenAI/Anthropic SDKs and tool/prompt
  conversion. It does not fix the observed flattened error classification or
  Claude image estimates. Local Responses, Gemini, Anthropic, compaction and
  New API compatibility must survive a separately validated SDK migration.
- Alpha.2's ChatFlow layout changes form a structural group. Its selector
  optimization addresses that new structure; both versions still mount all
  loaded transcript nodes. It is not a ready-made virtualized history list.
- Desktop/Tauri, voice, official account setup and standalone DSH-web UI do not
  replace WangH surfaces. The relevant Web profile entries remain disabled.
  The optional native Codex/Claude provider bundles are already absent from
  the deployed closure; deleting reference source would not reduce startup.
- Do not remove old Session readers or migrations: both releases use format 4,
  but alpha.2 also introduces event kinds. Equal format numbers do not establish
  safe downgrade or permit deletion of older readers.

## Plugin review

`dsh-context` 0.66.1 provides useful reader/cache lifetime and animation fixes.
WangH already owns native usage projections and New API receipts, so only the
relevant subscriber lifetime behavior is applied to that existing reader.
No second context or pricing store is installed.

The reference browser plugin's neighboring-page, wait and Electron timeout
fixes are outside WangH's native Web browser path; the last timeout change is
post-0.4.6 HEAD and must not be mislabeled as released in 0.4.6. Rewind's alpha.2
working-directory adaptation is reference material, not a reason to add a
competing checkpoint/filesystem implementation. Dream Skin's Windows titlebar
canvas correction is outside this embedded Web surface. Univer Office runtime
changes do not justify replacing the existing preview engines. Drama skills
0.8.1 and the Smart Charts resources are already synchronized; the inspected
reference changes do not require another resource import.

## Intermittent session failures and header overlap

The current production log window contains 25 `$events/result` HTTP 403 replies
for one anonymized draft. Source inspection in both the deployed container and
the checkout confirms that the browser sends `payload.args` while the proxy
previously looked for correlation fields directly in `payload`. The proxy then
looked up `None/None` instead of the registered client/event. The real Client
Remote Events and Connection Controller probe confirms that a rejected reply
can abort the event generation and reconnect the carrier.

The same final proxy fixture fails before the repair for all three legitimate
reply outcomes. After repair, the complete transport file passes 27 checks,
including actual downlink ownership registration, HTTP forwarding, replay and
cross-scope refusal. Two additional before/after cases cover the analogous
server-side `HarnessClient.respond` envelope. The public interaction API keeps
its existing `{value}` request. No permission check is removed.

A separate Svelte/Chromium case reproduced a recovered iframe remaining under
the host's Retry overlay. Seven focused browser groups now cover recovery after
rebind error and health failure, stale/wrong acknowledgements, explicit Retry,
new navigation, resident iframe retention and unsent text/files. This repair
retains the original target and request ownership instead of introducing a
second connection or readiness state.

The screenshot's upper-row overlap was reproduced at 1440, 1024, 768 and 390
viewport widths. The exact new action and scoped CSS remove the host/native
overlap in all four cases, preserve a six-pixel gap and respond to resize,
toolbar visibility and iframe load. The lower file toolbar was already inside
its bounds in the candidate and its geometry remains unchanged. These source
geometry checks accompany 63 focused dock/sidebar checks; final image evidence
is recorded separately.

The logs also contain seven WebSocket `RuntimeError` records and an older
snapshot with repeated reconnect/initialization traffic. Their messages and
close codes were not recorded, so they cannot all be assigned to this defect.
One legacy dot-form history route refusal and three asset authentication
failures likewise lack enough evidence for attribution. No container restart
or OOM was observed in the current window. This release does not claim to have
explained every historical intermittent failure.

## Measured loading and click ownership

Evidence uses the actual `0.8.0-20261009-212302` WebUI/Worker images with no
checkout, runtime or frontend overlays, an isolated database/network/identity,
and synthetic histories. No provider prompt or production conversation was
used. Three fresh browsers follow one excluded server warmup. The bounded
long history has 16 turns, 32 messages and 56,426 UTF-8 content bytes.

| Baseline action | Median effective editor | Median content observation |
| --- | ---: | ---: |
| Fresh browser, warm services | 1,156.7 ms | 1,196.0 ms |
| Existing short history | 224.2 ms | 243.6 ms |
| New draft from history | 168.3 ms | 182.4 ms |
| Bounded long history | 370.2 ms | 504.2 ms |

An additional isolated Worker restart took 2,209.6 ms to health. The fresh
browser then became effectively editable in about 1.23 s. This is a first
entry after a ready process restart, with warm OS caches; it is not a machine
cold-boot or external-network measurement.

The warm short-history HTTP exchange takes 22–23 ms, response-to-rebind about
3–5 ms, and parent acknowledgement-to-unblocking about 2–3 ms. The larger
131–149 ms interval is within the DSH rebind/readiness path, which combines
iframe work, native connection/catalog/follow, WebUI proxy work and rendering.
The folder case retains its Session and uses one workspace PUT; its rebind
portion is about 5–6 ms. The parent is not waiting for a 250 ms sidebar
animation during ordinary desktop navigation.

For first entry, the OpenWebUI asset/settings/mount stage precedes the iframe
request by 330–530 ms from page navigation. DSH subsequently loads 59 entries
in two batches, approximately 1.49 MB transferred and 6.25 MB decoded. Long
history creates about 4,907 iframe elements versus 365 for the short history.
There is material browser work as well as request/connection waiting.

These traces include automation and observers. Their action clock starts
before Playwright dispatches the click; it is not the DOM click timestamp.
WebSocket callback delivery can be delayed by rendering and is not a native
CPU span. Renderer totals combine host, iframe and probe work. Thus they
locate stages but cannot assign all remaining milliseconds to Svelte, React,
the proxy or native replay. No WAN, production p95 or compositor-paint result
is claimed.

Actual traces show a second sequential `agentPresets.list` on new-draft return
and long-history opening; the roster repair addresses that redundant read.
Previously restored resident iframe, ready-catalog reuse, parallel metadata
reads and blank-draft snapshot fast path remain present. Alpha.2's module
loader has no runtime change that would automatically remove these waits.

Three matched final-image samples, following one excluded warmup, passed every
navigation assertion without model requests or page/console errors. Their
median times to an effective editor are:

| Action | Baseline | Final candidate |
| --- | ---: | ---: |
| Fresh browser, warm services | 1,156.7 ms | 1,156.2 ms |
| Short history | 224.2 ms | 218.4 ms |
| New draft from history | 168.3 ms | 170.9 ms |
| Bounded long history | 370.2 ms | 344.2 ms |
| Folder A | 130.9 ms | 130.4 ms |
| Folder B | 111.7 ms | 103.5 ms |

First entry is effectively unchanged in this small sample. The long-history
content checkpoint changes from 504.2 to 469.8 ms. These results support modest
warm-path improvements, not a broad cold-start speed claim. Plugin transfer
falls from 1,493,199 to 1,473,040 bytes and decoded payload from 6,255,491 to
6,149,563 bytes. Every measured candidate action reads the preset roster once;
the baseline sometimes reads it twice. The delayed plugin-management renderer
is absent from initial loading.

The isolated route preparation benchmark measures modest CPU savings: for
1/20/100 synthetic models, hot synchronization medians change from
0.163/1.607/7.539 ms to 0.132/1.369/6.550 ms. Profile building leaves the event
loop. These numbers are not a claim of seconds saved in navigation.

## Claude/Kiro image usage investigation

The two supplied examples belong to different Sessions. The latest request's
input buckets are `45,703 + 50,181 + 255,857 = 351,741`, plus 142 output tokens.
The earlier request has `45,532 + 174,673 + 96,285 = 316,490` input tokens.
Relay usage, New API logs and native usage agree. Each request has one WangH
settlement. The latest debit is exactly `440235 / 500000 * 1.05 = 0.9244935`.
The production New API revision's cache assignment/patching and quota formula
do not provide evidence of duplicated accumulation.

There is a verified local estimation gap: the Pi/Claude adapter has no image
pricing override, so the estimator charges the image reference structure,
**71 tokens per image** in these cases. Alpha.2 has the same gap. Actual usage
later calibrates the displayed pressure, but the final model response has no
following pre-step to trigger another automatic compaction.

Automatic image preparation is already enabled. The inspected images were
reduced to approximately 4.2 million pixels and 0.4 MB WebP objects. The request
default is 2048² pixels, 1 MiB per image and 20 MiB total encoded images; an
under-budget image can pass through unchanged. The SDK sends structured image
blocks, not text containing the base64 payload. Distinct recent images remain
after the earlier checkpoint correctly covered events through 263.

The latest pair's base64 length divided by four is 275,808; reported input
growth is 291,660. The earlier added image gives 128,312 versus growth 143,950.
The remainders are 15,852 and 15,638. This is a strong lead for upstream image
conversion/token estimation, not proof of Kiro's implementation. Evidence
establishes that the large counts already cross the New API-to-WangH boundary.
It does not justify deleting recent images or rewriting authoritative bills.
Image estimation and upstream metering need a dedicated compatibility repair;
this release does not claim to fix Kiro's reported counts. At the user's
direction, local image adaptation is deferred to a Pi update.

The existing DSH attachment service already normalizes both uploaded images
and tool-read images with the same 2048²-pixel and 4 MiB storage targets. Pi's
existing request preparation then uses its 1 MiB per-image target. OpenWebUI's
older image compression preferences do not control the native DSH path; no new
compression toggle or preference bridge is added in this release.

The requested alternative Claude capacity of 512,000 with a 460,000 compaction
threshold was reviewed but not applied after the user preferred examining the
existing image compression first. The eight Claude metadata rows retain
256,000/220,000. The current Web presets already reserve 16,384 tokens for
compaction headroom; explicit large completion reservations can lower an
effective trigger. Neither model capacity nor image settings change here.

## Verification and release evidence

The targeted timeout/adapter, provider/retry, billing, model directory, preset,
plugin renderer and backend model-route checks passed. The initial GUI unit lane
passed 10,201 tests with five skipped. The first canonical DSH build found three
new fixture type assertions that its broader client program rejected; these
were corrected without changing business code. The initial build log remains
in the release evidence. Existing repository-wide documentation/type drift
reported during the investigation is recorded and is not presented as passed.

The final header change initially failed the existing pinned-padding contract
because it expected the literal six-pixel inset rather than the equivalent
variable with a six-pixel default. Updating that expectation passed its five
focused checks. The final GUI unit lane then passed 10,205 tests with one
skipped across 631 passing files. Both canonical final builds passed, and
the final images match all 363 Worker and 4,670 WebUI expected artifact files.
The packaged Worker includes the coherent DSH web frontend dist, where shared
dockkit CSS is bundled, as well as the updated sidebar plugin; no standalone
dockkit package is added.

Final image geometry checks at 1440, 1024, 768 and 390 pixels passed all 180
containment, overlap and actionability assertions with no injected CSS, utility
or source overlay. The retained screenshots show distinct host/native controls
and an intact file toolbar. Activation and cleanup are recorded with the
release before the deployment is marked complete.

Detailed source/commit inventories, anonymized incident reports, benchmarks and
browser observations are retained in
`/home/wanglab/.cache/wanglabai/investigations/20261010-alpha2-latency`.
Build and deployment records are in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261010-022242`.
