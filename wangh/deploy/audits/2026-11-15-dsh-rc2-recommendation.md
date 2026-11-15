# DSH 0.2.2 release-candidate recommendation

Keep the deployed baseline at **0.2.2-rc.1 with selected plugin backports** for this release. A complete rc.2 migration is not required to receive the plugin fixes requested here. The local reference also contains rc.3, so a future complete migration should compare the then-current stable release or release candidate instead of treating rc.2 as a necessary intermediate stop.

Verified reference tags:

| Version | Commit | Date |
| --- | --- | --- |
| rc.1 | `66491b05e3f05ad35bcdd4f6cd7ed26041d9e3db` | Current Wanglab baseline |
| rc.2 | `ddac96760b6edf8fa0fe17cbdcf0b512f4c12b2c` | 2026-11-11 |
| rc.3 | `38a6a5c965aa99ab525161efb7cc5cf1fe62fced` | 2026-11-13 |

## Useful candidates for the next migration

- HTTP failure classification (`d1711894c8`): classify a gateway 500 by its leading status even when its body quotes an upstream 401. This avoids reporting a transient server error as an invalid API key. Our adapter has additional local quota, oversized-body and truncated-stream classifications that must remain.
- Agent lifetime and input admission (`dd54a745a6`, `681d947cad`, `0e5c4765e6`, `a11de46bfd`): prevent late wake-ups during teardown and settle cancellation reliably. These need cloud Worker, dormant-session wake-up, executor and queued-message regression coverage together.
- History loading (`e48c9cc529`, `0a228f0a6a`): explicit earlier-history intent and stable prepend anchors. Wanglab already has `loadOlder`, `loadEarlier`, prepend handling and an embedded-page loading adaptation; compare behavior before replacing those paths.
- Read-only tool concurrency (`270e7c5a56`): useful for independent file reads, after checking our remote executor and tool ordering.

## Changes requiring coordinated adaptation

rc.2 changes Session append publication, Agent lifecycle and the shared error package. These affect plugins, the OpenWebUI BFF and `wangh/runtime` adapters as well as DSH. A version-number replacement alone would not establish compatibility. Keep old conversation/trace rendering, model/protocol selection, session routing, workspace operations, tool billing and retained browser resources together during migration.

Do not replace our localized frontend, Gemini adapter or cloud account/settings flows with upstream defaults. Desktop installers, window controls and local credential/account UI do not directly improve this hosted service. Graph-memory already has a localized Python integration; installing its Node counterpart would duplicate it.

The current full recorded-session corpus is not a clean migration gate: a replay
invocation whose `--` separator prevented the intended filter ran 243 cases,
with 189 failures, 52 passes and 2 skips. Those failures have not been individually
attributed; they must not all be described as pre-existing or as plugin
regressions without comparison. Focused plugin tests and the newly authored
transport-failure replay are reported separately. Before a whole-kernel upgrade,
reconcile the applicable conversation/trace, prompt/schema and wire snapshots
and validate historical session migration using synthetic fixtures.

This recommendation is based on local tagged source and commit comparisons. It is not a claim that a complete rc.2/rc.3 runtime was exercised in production, or a benchmark predicting faster model responses.
