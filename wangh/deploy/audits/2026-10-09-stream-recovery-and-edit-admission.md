# Responses recovery and editing admission

The reported `gpt-6-astra` conversation recorded an interrupted upstream stream
and a temporary-service error. Both were classified as `PI_AI_ERROR`, with no
`llm/retry` event. Pi SDK 0.87.1 flattens Responses failure events into text without
an HTTP 5xx status; the previous classifier, also present in upstream DSH, missed
these two wordings. Gateway EOF/receipt entries do not establish successful model
completion when the durable session records an in-band failure.

The provider maps explicit upstream stream-read interruptions to `TRANSPORT`
and temporary service unavailability to `SERVER`. This uses the existing retry
plugin and provider policy without new retry limits, request state or frontend
controls. Authentication, quota and invalid-request classification still takes
precedence. Failed partial attempts remain separate from the successful reply
and do not execute partial tool calls. Recovery can still exhaust its policy
when the upstream remains unavailable.

Two other runs in the affected history failed before model execution: an edit
fork was bound to AgentRun while AgentSession deliberately retained its source
until prompt admission. The executor rejected the differing IDs when admission
requested workspace context. Both executor endpoints now share one predicate
that permits only the current owned editing run with a valid lease and matching
encrypted native-edit source/checkpoint and bound child plan. Unrelated, stale,
cancelled or expired requests still fail. Normal matching requests require no
payload read; edited tool calls reuse the authorization snapshot. Attachment
rejection keeps the source history and title state unchanged.

The spelling screenshot contains model-authored `~~incorrect spelling~~`.
Its strikethrough is expected. The parser already disables single-tilde
strikethrough, so no renderer change is required.

Verification used real Pi SDK Responses parsing against a local HTTP 200 SSE
server and the existing retry/Loader suites: 183 passed across four files,
including nine cases reproduced before the repair. Scoped lint, bilingual
pairing and the provider TypeScript/bundle builds passed. Backend executor
route/tool/admission checks passed 89 cases, including actual prepare/context
admission/publication and rejected-attachment sequences. Those checks ran in a
disposable container with read-only source/test dependencies, private SQLite
and no production mounts or network. Four existing streaming/settled Markdown
checks passed. This is focused P0 verification, not a new full GUI pass or a
live upstream-availability test.

Release `0.8.0-20261009-212302` retains the preceding Worker dependency tree and
client artifacts, replacing only `dsh-llm-pi-ai/lib/index.js`. WebUI packages the
frozen backend and frontend with matching release metadata. Executor remains
`0.8.0-20261007-203800`; no schema or production-data migration is required.
Source hashes, artifact checks, pinned images, deployment/rollback records and
health/identity results are stored in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261009-212302`.
Incident evidence is stored in
`/home/wanglab/.cache/wanglabai/incidents/20261009-stream-failure` and
`/home/wanglab/.cache/wanglabai/incidents/20261009-edit-executor-admission`.
Original conversations, uploads, workspaces, volumes, formal backups and
`VERSION_NOTES.md` are preserved.
