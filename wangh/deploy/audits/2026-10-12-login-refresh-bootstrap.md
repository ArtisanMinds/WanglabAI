# Login/refresh first-entry draft repair — 2026-10-12

The user confirmed that the persistent loading state occurs after login or a
homepage refresh, and that clicking New conversation can recover the interface.
The homepage retains a browser draft identity and selected model. Native session
state is durable, whereas the WebUI draft metadata is process-local and expires.
A restored identity can therefore be sent the account's current default preset,
which conflicts with that native session's immutable preset. Existing logs do
not prove this explains every reported loading incident.

## Repair and latency boundary

- Retain the existing resident iframe and rebind protocol. Retry a matching
  initial homepage draft once after settled startup failure; never automatically
  retry a historical conversation, mismatched identity, fatal auth/version state
  or superseded navigation. A second failure retains the existing manual Retry.
- Bound initial creation to 25 seconds including metadata discovery, ownership
  lock queuing, upstream creation and initial selection. The existing 30-second
  host watchdog remains a failure boundary; healthy startup does not wait for it.
- Preserve the authoritative native preset and authorized model aliases. Do not
  replay capability defaults into an existing durable session.
- Keep additional recovery reads out of healthy plain-draft creation and
  initialized-session paths. An exact owned agent-preset/conflict triggers one
  authoritative projection read and one create retry inside the same 25-second
  budget. Other errors, foreign identities and repeated conflicts never trigger
  that retry. Capability-default discovery retains its existing preflight read.
- Keep catalog resolution off the event loop when it is necessary, preserving
  the warm cached-model fast path with neither a catalog lookup nor thread
  dispatch for unchanged model/modelId.

## Focused validation

Backend regressions passed 216 cases; two existing isolated fixture defects were
excluded (an incomplete fake workspace context and a missing SQLite agent_session
table). Tests ran with isolated temporary data and no production data mounts.
Frontend contract checks passed 33 cases. Twelve focused Chromium scenarios
using the real compiled Chat and DshSurface passed, with unrelated services
inert and no production model calls. Healthy entry generated no recovery REST;
resident iframe/text/file fixture ownership and automatic/manual recovery were
checked. These checks do not constitute complete GUI or all-P0 acceptance.
The production frontend build for 0.8.0-20261012-184649 passed.

Same-target native rebind cannot restart a browser-network request that remains
pending indefinitely. Backend deadlines settle normal upstream failures; the
host watchdog provides a bounded visible error, not proof of arbitrary network
recovery. Initial off-screen temporary scopes can release attachments on
failure; preservation is asserted for the resident editor only.

## Deployment and evidence

Only WebUI is replaced. The four existing DSH worker containers, Executor image,
persistent mounts, uploads, workspace files and conversations are retained.
No database migration, provider capacity change or VERSION_NOTES.md edit.

- Investigation: /home/wanglab/.cache/wanglabai/investigations/20261012-login-loading
- Browser evidence: browser-verification.json (12 scenarios)
- Release: /home/wanglab/.cache/wanglabai/builds/0.8.0-20261012-184649
- Isolated image and live packaged-file verification: 5,005 hashes matched.
- Local/public API version: 0.8.0-20261012-184649; all five services healthy.
- Worker container identities and all persistent mounts match the pre-update
  snapshot; WebUI restart count is zero and it has no OOM indication.
- The first activation startup check found no traceback/ERROR/CRITICAL
  signatures. Two relay
  chat-completions requests returned HTTP 409; access logs do not expose their
  error details, so they are recorded without attributing them to this repair.
  This observation does not prove every live model request succeeds.
- Production clicks and real model latency were not measured in these focused
  fixtures. The change eliminates added recovery RPCs on the healthy path; it
  does not claim a quantified reduction of all end-to-end navigation latency.

The final backend fast-path patch is packaged as
`wanglabai:0.8.0-20261012-184649-r2`, sharing the unchanged compiled frontend
identity `0.8.0-20261012-184649`. Initial activation evidence and its rollback
Compose are preserved in the release directory; the final patch also has its
own immediate rollback to that initial activation.

The final patch startup check separately found one local Agent failure:
`session.setTools` reported that the native agent already had active work.
This is not attributed to first-entry recovery and is assigned for a separate
runtime admission review; no all-request-success claim is made.
