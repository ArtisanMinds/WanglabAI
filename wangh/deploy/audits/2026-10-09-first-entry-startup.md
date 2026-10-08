# First-entry resource and request scheduling repair — 2026-10-09

The Web profile loaded `dsh-client-ui-settings-account` even though that
component registers its UI only when `dshDesktop` exists. Its installed script
is 5,280,086 bytes; this size alone did not establish its actual network cost.
The WangH profile now disables only that UI entry through its existing patch.
OpenWebUI account authentication, the account controller, settings, the native
module bootstrap and the remaining plugins remain available.

The root layout previously started authentication after configuration and
locale initialization. It now starts the same authentication request alongside
configuration and immediately handles rejection. It applies the result only
at the existing configuration/locale gate and authenticates again if the
current token changed in the meantime. Existing expired-login redirects,
OAuth routing, settings application and reconnect behavior are retained.

No new cache, loader, settings gate or DSH source rewrite was introduced. The
third investigated model-catalog optimization is not included in this repair.

## Packaged browser comparison

The same isolated namespace, fixture identity and private database used the
actual `195347` and `012902` WebUI/Worker images without checkout code, build or
runtime overrides. Each phase had one excluded server warmup, then three fresh
browser contexts/processes using the same viewport and locale. No provider
prompt was submitted; production data and credentials were not used.

| Measurement | Before | After |
| --- | --- | --- |
| Effective edit samples, ms | 1221.4 / 1214.7 / 1419.3 | 1166.1 / 1173.1 / 1142.5 |
| Effective edit median, ms | 1221.4 | 1166.1 |
| Plugin transfer bytes | 5,551,127 | 1,682,184 |
| Plugin graph entries | 60 | 59 |
| Plugin script requests | 3 | 2 |
| Config/auth request-start gap, ms | 9.5–15 | 0.2–0.3 |

The effective-edit median improvement is 55.3 ms, or 4.5%; plugin transfer falls
by 3,868,943 bytes, or 69.7%. The candidate's account UI is absent from both the
actual entry graph and its resource batches. All six measured samples passed
with zero page/console errors and zero HTTP/WebSocket prompt requests.

These are small same-machine samples with warm services and observer overhead;
they are neither production latency statistics nor WAN speed estimates. The
two changes were measured together, so their individual timing benefits are
not attributed. The first warmup initially failed because the observer used an
incorrect package name. That fixture-only failure is retained; correcting the
observer did not change the product source.

## Other verification and activation

The actual root component passed seven isolated startup cases: either request
settling first, absent token, failed authentication, failed configuration and
token replacement/removal during configuration. Identity publication respects
the existing gate; rejected requests produce no unhandled rejection. These
checks use inert unrelated child components and do not constitute a full GUI
pass. The production build succeeded and packaged hashes matched 4,898 WebUI
and 951 Worker files. The whole-repository type check failed with 319 errors
and eight warnings in 88 files; it is recorded as failed, not passed.
An additional local attachment check could not start because the checkout
runtime test cannot resolve `@deepseek-ai/cordis`. No dependency was installed
or application code changed to suppress that failure; it is not a passed check.

The existing image targets and activation/rollback helper deploy pinned
`0.8.0-20261009-012902` WebUI and four Workers. Worker runtime artifacts reuse
the exact previous image; the profile is the only changed Worker application
file. Executor remains `0.8.0-20261007-203800`. No release migration, database
restoration or production file cleanup occurs. Main/public identities and five
healthy service images are checked after activation.

Only the owned fixture and this release's extracted runtime are cleanup targets.
Production conversations, uploads, workspace files, volumes, formal backups and
the current/rollback images are retained. `VERSION_NOTES.md` is unchanged.

Evidence, including the failed warmup and full-check status, is retained under
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261009-012902`.
