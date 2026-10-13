# Conversation loading and mobile controls

Release `0.8.0-20261014-001806` removes serialized navigation waits and fixes
mobile view-tab overlap after resident conversation transitions. It retains
the existing Session follow, model initialization, ownership checks and iframe
reuse. Application changes are in the main repository, with the DSH overlay
recorded and replayed; `subproject`, Session format and `VERSION_NOTES.md` are
unchanged.

## Changes

| Trigger | Result |
| --- | --- |
| Ordinary history click | The resident Chat starts its existing history request while SvelteKit loads the route. Route commit deduplicates that request; latest-target cancellation, failed-route recovery and modified-link clicks retain their existing behavior. |
| Native history open | The Host-authored ordinary Session address can be followed before catalog discovery completes. The Host still verifies existence and ownership, and readiness still requires a successful current-target snapshot. Unknown bare IDs remain rejected. |
| New Chat | Unary Session creation overlaps push connection setup. One activation joins creation, model initialization, the current connection generation and a successful native follow snapshot before displaying the draft or acknowledging readiness. Pending references observe the existing navigation cancellation signal; supersession, disposal and reconnect release them. |
| Initial reasoning preference | Persistence runs outside the Python event loop. The locked current preference map is compared before writing; unchanged preferences skip UPDATE, commit and refresh. Real changes retain unrelated settings and failure propagation. |
| Session list arrives before model control | After filtering owned rows, list/search responses apply the same authorized native-to-public model mapping as snapshots and control frames. Projection kind and watermark stay intact. The existing catalog lookup runs outside the event loop, with no additional RPC; filtering and preset/model rewriting share one decoded payload. |
| Mobile history → New Chat → history | The existing leading Navbar container stays mounted, so the existing ResizeObserver retains its target and updates the native header inset. Existing controls, icons, colors and desktop/mobile geometry are reused. |
| First entry without HTML preview | The HTML body and DOMPurify load through the package-private lazy chunk already used by other previews. Registration and matching stay eager; sanitization, CSP, iframe sandbox and relative-file authority are retained. |

The HTML entry falls from 276,899 to 191,609 decoded bytes, removing 85,290
bytes from first entry, or 1.3991% of the baseline application batch. This is
a modest payload reduction, not proof that transfer caused the reported
2–5 second wait. The private HTML chunk contains its sanitizer and license,
with no unsupported synchronous dependency on a sibling chunk.

## Actual-image acceptance

Both navigation fixtures run the actual packaged WebUI and Worker images,
without implementation mounts. They use isolated accounts, identical synthetic
1/30/60-turn histories and a mock provider; no production dialogue or uploaded
file is copied. The complete seed content and model are independently verified.
An initial candidate attempt used the generic DSH chat GET projection, which
omits history. That produced an empty synthetic history and is excluded. The
corrected fixture imports complete raw synthetic payloads without copying
source Session bindings.

The final native ordering check passes fresh → short history → New Chat.
Creation starts before socket open and push readiness. Short-history follow
starts 37.9 ms before catalog response, and its successful snapshot arrives
13.8 ms before that response. Target/model acknowledgement, retained iframe,
history marker and enabled unsent draft all pass. These single-group timings
verify removed dependencies; they are not a performance benchmark.

Mobile actual-image acceptance passes 28 records: 24 combinations of English
and Chinese, light and dark, and 320/375/390/430/768/1440px, plus four warm
history → New Chat → history transitions. View tabs and both sidebars remain
clickable, with zero collisions, browser errors or model requests. Warm
transitions keep the left inset at 44px and retain the same iframe. The previous
image reproduced a 44 → 0px inset and 16px overlap at 390px after that transition.

The first matched navigation matrix accepted 83 of 84 measured actions. Its
last candidate New Chat at controlled 4× CPU timed out waiting for the requested
public model, although creation, the native follow and editor visibility
succeeded. That observer combined model ID and label without retaining either
separately, so the failure remains unclassified. One additional matched pair
and eight long-history/New Chat pairs passed; these are separate diagnostics
and do not replace the failed observation.

A source review found a separate deterministic readiness gap: a confirmed
draft could display and acknowledge before its native follow completed. The
corrected activation waits for the existing reference readiness, rejects a
failed opening snapshot and releases a pending draft on cancellation. Creation
and carrier setup remain parallel, with no new request or timer. The focused
real-controller check covers creation-first and snapshot-first order, model
projection availability, failed follow, cancellation and retained binding
identity. This correction does not establish the cause of the earlier timeout.

Normal-CPU medians in the first matrix were 1,122 → 1,092 ms for fresh entry,
159 → 135 ms for short history and 121 → 104 ms for New Chat after short history.
Most ranges overlap. Larger histories spent approximately 130–177 ms in an
individual render task, rising to 508–616 ms under controlled 4× CPU. The
reported production 2–5 second wait was not reproduced. Those throttled samples
are a diagnostic, not an estimate of production speed; aggregate CPU counters
do not identify the responsible function. Final-image checks are recorded
separately and retain this original failure.

The final WebUI image `ed0cc6b687ea` and unchanged Worker `cbfbe286d3d9`
pass the complete matched matrix: 84 measured actions and 28 warmup actions,
with zero failed readiness checks, browser errors or provider prompts. The
baseline is the deployed `0.8.0-20261013-224151` image. Each CPU condition has
three samples per version, with identical synthetic histories and alternating
version order. Mobile verification was completed before this matrix. Its fresh
final-image run also passes all 28 records and saves 48 screenshots, with no
collisions or browser errors.

| Normal-CPU action | Baseline median | Final-image median |
| --- | ---: | ---: |
| Fresh entry | 1,137 ms | 1,160 ms |
| Short history | 158 ms | 152 ms |
| New Chat after short history | 141 ms | 156 ms |
| Medium history | 363 ms | 304 ms |
| New Chat after medium history | 144 ms | 149 ms |
| Long history | 266 ms | 253 ms |
| New Chat after long history | 146 ms | 137 ms |

Fresh entry and some New Chat medians are slightly slower; these small samples
do not establish an overall production speedup. Controlled 4× CPU confirms all
readiness checks and lower median history times, but fresh-entry medians remain
similar at 3,138 and 3,167 ms. The production 2–5 second wait remains unlocalized.
Removed serialized dependencies and preserved readiness are the supported
behavioral conclusions. Original failed matrices remain retained.

The exact previously failed draft now returns the same public model identity
from list, projections and catalog/default. The list remains cached at sequence
3, and the projection watermark is unchanged. Final evidence is recorded in
`actual-paired-model-list-final/comparison.json`,
`actual-mobile-model-list-final/report.json` and
`model-list-mapping-final-endpoint.json` under the private investigation root.

## Claude image usage

No corresponding reliable upstream fix was found in the reviewed Pi, DSH or
New API updates. The anomalous single-call input already exists in the upstream
response: 45,703 uncached + 50,181 cache read + 255,857 cache write = 351,741.
Local normalization and streaming replacement do not double-count it. Current
context pressure uses the latest successful call and subsequent surface delta,
not cumulative session billing.

The personal reading-image policy is already applied before serialization.
Its default 480 tier is a 480² total-pixel budget with proportional resizing;
1600×900 becomes 640×360. Generated images are exempt. The old anomaly predates
that policy. This investigation makes no new provider call and cannot establish
the unknown Kiro gateway's counting algorithm. Image estimation, billing,
context capacity, compaction thresholds and existing safety compaction are
unchanged; no guessed token formula or provider-specific truncation is added.

## Validation and limits

Both production builds, runtime closure, offline DSH overlay replay, leaf
TypeScript checks and affected documentation pairs pass. Full GUI unit tests
pass 10,239 cases with one skipped. Focused native checks pass 202 cases and
backend model/RPC checks pass 296. Six compiled host-navigation race scenarios
and the existing resident-surface regression pass.

The follow-up list mapping check covers native resources, model contracts,
Workspace RPC, RPC transport and current wire handling. Its new four cases
failed on the old mapping and the revised focused lane passes 381 checks.

Built browser checks for draft initialization, embedded history/fork/mode,
cold sessions and startup RPC budget pass all 11 cases on the production-title
artifacts after build and dependency deployment completed. An earlier revised
run passed 10 of 11: reopening an existing blank Session selected the correct
identity but lost its composer. A timestamped single-case diagnostic passed
without service removal or browser errors. The failed run overlapped dependency
packaging, which can change the bundle metadata watched by HMR, but no recorded
reload establishes that as its cause. The original failure remains retained
separately from the final passing lane.

The subsequent actual-image matrix retains separate model IDs and labels. It
accepted 79 scheduled actions before failing New Chat after short history in
the third candidate sample at controlled 4× CPU; four actions were not run.
The successful native snapshot and editable composer selected `gpt-4o-mini`,
but the model control remained `Select model` for the full 60-second timeout.
No browser error, console error or model request occurred. This model-directory
mismatch blocked deployment; the passing built lane did not override it. Its
failed report is retained in
`actual-paired-readiness-final/cpu4-candidate-3/report.json`.

An endpoint audit of that exact draft found `session.list` publishing its
internal managed provider while its catalog and projection endpoint published
the public group. The list branch returned before the shared model mapper.
An unmapped live list value can win a sequence and cause the mapped control
update at that same sequence to be rejected as a duplicate. The historical
list payload was not captured, so its exact ordering remains inferred. Four
deterministic HTTP regressions reproduce the mapping defect for list/search
and sequenced/cached rows. The correction filters ownership first, then reuses
the existing mapper, without changing Client sequence rules or adding a wait.

The private HTML browser check passes on its unchanged artifact: one on-demand chunk request, loading state,
sanitization, restrictive CSP/sandbox and parent isolation. Its teardown is
complete and all five runtime artifact hashes remain unchanged.

The broad 172-file browser lane was interrupted after observed failures; it
is not a full browser pass. The earlier HTML unit registration assertion was
updated to the lazy component and the entire GUI unit lane rerun successfully.
Broad browser failures have not all been classified as inherited, and no
goldens were refreshed to hide them. Activation uses explicit changed-path
browser and actual-image checks, rather than claiming the broad lane passed.

## Deployment evidence

WebUI and four Workers are packaged from the frozen source. The existing
Executor image remains selected; active Executors are not replaced. The release
requires no data migration and keeps persistent mounts and memory limits.
Packaged verification covers 5,250 WebUI, 28,900 Worker and 500 retained Executor
files, plus installed Terminal/OpenTerminal code and versions.

Activation completed on 2026-10-14 at 03:37 China Standard Time. Local and
public `/api/version` both identify `0.8.0-20261014-001806`. WebUI and all four
Workers are healthy; packaged file hashes and unchanged persistent mounts are
verified. WebUI remains unlimited and each Worker retains its 16 GiB limit.
The configured Executor image is unchanged; the pre-activation snapshot had
zero active Executors. The first post-activation log capture records no error
lines, OOM-killed containers or restarts. This is a startup observation rather
than a long-term production result.

Both isolated fixture stacks and their networks were removed after acceptance.
Cleanup removed 42 unused WebUI/Worker image tags and unpublished images while
retaining the current release, immediate rollback release and every image used
by an existing container. No production volume, dialogue, uploaded file,
Workspace or migration backup was deleted. Private reports and failed-run
evidence remain available.

Private evidence roots:

- `/home/wanglab/.cache/wanglabai/investigations/20261013-click-mobile-claude`
- `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261014-001806`

They retain sanitized navigation/mobile/usage reports, matching synthetic seed
proof, request-order evidence, exact commands, initial failed attempts, build
logs, artifact hashes and release verification. Raw dialogue, credentials and
production exports are omitted from the committed audit.
