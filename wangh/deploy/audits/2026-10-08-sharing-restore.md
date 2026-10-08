# Native conversation sharing restoration — 2026-10-08

## Reused interface and read-only data

Restored the native conversation Share action in the existing sidebar menu.
The existing ShareChatModal, ConversationSnapshot, FileItem preview and share
page remain the interface owners; no second sharing UI or native session is
created. Share availability is separate from legacy clone availability.
Cancelled metadata requests and guarded async state prevent cross-conversation
dialog races; clipboard success is reported only after the actual write succeeds.

Sharing reads the complete native conversation using the same bounded reader as
export, then stores a fixed canonical snapshot. It requires share permission,
not export permission. New source replies do not mutate an existing share;
explicit Update retains the share ID and replaces its snapshot transactionally.
The page retains the existing sign-in requirement and disables interactive
embeds. Source session bindings, execution capabilities and folder identities
are not cloned into the public payload.

## Assets and original-file protection

Only referenced, owner-authorized images and attachments enter the private
asset manifest. Working-directory download references are captured through the
existing owner download path as immutable files, rather than exposing a live
workspace proxy. Internal workspace-file prompts and the private manifest are
excluded from share responses. Asset reads validate the current source/share
relationship and the exact manifest key on every request and use private,
no-store responses. Limits are 50 MB per copied file, 512 MB total assets and
32 MB snapshot text; empty files and long display names remain supported.

Source-row locking and share-ID compare-and-set serialize snapshot replacement.
The transaction returns the actually replaced metadata so concurrent Updates
clean up the correct old copies. Revocation removes sharing access and only
cleans precisely marked snapshot copies. Share-retained owner originals are
excluded from share deletion candidates, including originals without a source
ChatFile link. Neither original conversation content nor original workspace
files are cleanup targets. Metadata-only queries avoid loading the full
conversation on each asset authorization or cleanup.

## Verification and scope

Evidence is retained in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-183606`:

- Initial related backend suite: 150 passed; final focused suite after review:
  52 passed. These suites overlap and are not summed as distinct checks.
- Share dialog and existing API checks: 14 passed.
- Actual Svelte build and WebUI image build completed. All 4,898 packaged
  frontend/backend files matched the recorded build inputs.
- The isolated packaged WebUI browser acceptance used synthetic SQLite data
  and a fake read-only native transport. Real share REST routes and browser
  rendering verified math/images, the reused attachment preview, workspace
  downloads, unchanged old snapshots after later replies, explicit Update of
  the same link, and revocation of both page and assets while preserving the
  source. Final report: passed, no page errors, no provider/model calls.
- Fixture bootstrap failures were corrected using the existing migration
  command, the internal fixture origin and admin-created receiver account.
  The initial failed report is retained; this is a focused sharing acceptance,
  not a claim that the entire GUI lane passed.
- `VERSION_NOTES.md` was not changed; SHA-256 remains
  `3d01a6fc31477775c4c7d1b1bf640ae8d5b62288ed2d71a7de4a6526b29e7af4`.

## Deployment and cleanup

Deployed immediately under the user's authorization:

- WebUI: `wanglabai:0.8.0-20261008-183606`, image ID
  `sha256:841db37b26010527bbcb33860e1c3aef8fedc8c4ba8769c9a217391feb5a4464`.
- Workers remain `wanglabai-dsh-worker:0.8.0-20261008-023643`; all four container
  IDs are unchanged. Executor remains `wanglabai-executor:0.8.0-20261007-203800`.
- Main-port and public version APIs report `0.8.0-20261008-183606`; WebUI and
  the four Workers are healthy. Only WebUI was restarted. Production database,
  uploads, workspaces and data-volume definitions were retained without a
  release-wide migration.

Removed only the precisely owned `wanglabai-share-acceptance-183606` container
and network after checking their `wanglabai.share-acceptance=true` labels, plus
the recorded private fixture directory and this run's temporary log/pointer
files. Verification evidence remains in the release directory. Current and
recovery images, production data volumes, original conversations, uploads,
workspaces and formal migration backups were preserved. The release cleanup
report records the exact removed resources.
