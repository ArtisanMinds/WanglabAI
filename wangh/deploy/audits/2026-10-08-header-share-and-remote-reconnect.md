# Header, sharing controls and Remote reconnect repair — 2026-10-08

## Existing layout and controls

The native conversation header already owns the Chat/Trajectory row. The host
Navbar was occupying another row above it when DSH utilities were visible.
The existing host actions now overlay the native header using the existing
native-surface marker, which remains stable during loading and switching.
Empty host chrome passes clicks through to the frame; action controls and
banners remain interactive. The old gradient is disabled only in this overlay.
On narrow screens, the existing sidebar opener precedes the right-side actions
instead of overlapping the native tabs. No controls or Worker UI are duplicated.

The sharing dialog uses the existing small Modal shell and ConfirmDialog
spacing/button styling. An existing share exposes its link plus two explicit
actions: Copy Existing Link and Update Share. Copying an existing link performs
no share POST, history read or snapshot replacement. Updating uses the existing
atomic replacement endpoint, retains the share ID and reports success separately
from copying. It never deletes the old share before creating a replacement.
The outdated delete-and-recreate description and its unused dialog DELETE
handler were removed. Revocation remains in Shared Chats management. Chinese
and English labels follow the selected interface language. Cancellation,
generation guards, duplicate-action protection and Safari clipboard handling
remain in the existing implementation.

## Confirmed reconnect fault

Read-only production logs showed repeated initialization-directory requests on
a small set of stationary conversation scopes. The sanitized 30-minute record
contains 2,581 Remote RuntimeError warnings across eight anonymous scopes;
some warnings were followed immediately by catalog requests. Because production
logged only exception types, not all these warnings can be attributed to one
cause, and no production latency improvement is claimed from that sample.

A strict HTTP reproduction identified a definite local protocol mismatch:
automatic delegation of an out-of-scope or unsupported waterfall sent the raw
event result, while the installed Host requires the named `{args: result}`
payload. That rejected RPC raised in the downlink pump, closed the carrier and
could repeat against the same pending interaction after reconnect. The proxy
call now supplies the required wrapper. Scope checks, the existing ownership
filter and forwarding of the current conversation's supported authorization and
question interactions are unchanged. No retry loop or second loader was added.

## Input-area report and evidence boundaries

The user's separate report that an input area sometimes disappears after a
reply was not reproduced. Existing running-to-idle, inspection return,
read-only/editable, settling and hero-to-active checks passed: three files,
11 checks. Current code can omit the composer for a read-only share, hide it
during settling, or fail its renderer slot. Turn/end does not directly hide it.
No speculative composer state or display change was made. The confirmed
carrier failure is repaired, but it is not proven to be the same cause as this
reported disappearance.

Release evidence lives in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-192339`:

- Before-fix strict HTTP regression: three delegating cases reproduced the
  arguments-invalid failure. The failure log is retained.
- After-fix related Remote transport and V4 wire checks: 51 passed, including
  successful continuation of history delivery and preservation of owned
  authorization/question events. No model calls or real conversation writes.
- Focused share dialog checks: 13 passed; direct Svelte compilation had no
  warnings. Existing copying does not call the share API; updating does not
  copy or revoke the link.
- Six Chromium geometry cases, widths 320/768/1440 with sidebar open/closed:
  actual Navbar, Tooltip, UserMenu, Banner and icons against existing DSH header
  CSS. Tabs and avatar centers differ by 0.5 px. Narrowest horizontal clearance
  is 13.22 px. Tab/sidebar/banner clicks, empty-chrome click-through and loading
  stability passed. The frame body is inert markup: this is independent
  geometry acceptance, not a full-site or live-history browser lane.
- The actual frontend build and runtime image build completed; 4,898 packaged
  application files matched the source and fresh build inputs. Source hashes
  remained stable during each build.
- `VERSION_NOTES.md` remains unchanged, SHA-256
  `3d01a6fc31477775c4c7d1b1bf640ae8d5b62288ed2d71a7de4a6526b29e7af4`.

## Deployment scope

WebUI release: `wanglabai:0.8.0-20261008-192339`, image ID
`sha256:b2016643760dcc0ddca5939536243bc6c31783e29948fefaddddd5f25a7ff969`.
Activation updates WebUI only under the user's existing immediate-update
authorization, with rollback to the preceding 183606 WebUI on activation failure.
All four Worker containers remain on 023643, and Executor remains on 203800.
Database, uploads, workspaces, volumes and formal backups are retained; no data
migration or history modification is part of this repair. Final version and
container identities are recorded in the release activation evidence.

Activation completed successfully. The main and public version APIs report
192339, WebUI and all four Workers are healthy, and all four Worker container
IDs are unchanged. The first 124.2 seconds after activation contained zero
Remote stream-failed warnings. This short log observation is neither a
production latency benchmark nor proof that all disappearance symptoms share
the repaired cause.

Artifact hashing used a self-removing, network-isolated container. No persistent
validation container, new network, volume or private credential fixture was
created. The owned temporary header script is removed after its script, reports
and screenshots are preserved in the release directory. No broad
image/volume/cache pruning is part of this UI repair.
