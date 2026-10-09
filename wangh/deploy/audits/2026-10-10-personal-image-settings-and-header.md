# Personal image settings and consistent workspace controls

Deployed release: `0.8.0-20261010-041924`. This follows the deployed
`0.8.0-20261010-034735` image-reading setting and retains the alpha.2 backports
already deployed in `0.8.0-20261010-022242`.

## Personal image policy

Image Compression belongs to each user's General settings. The controls reuse
SettingRow, SettingLabel, Switch and SegmentedControl, with English and Chinese
copy. Compression defaults on at 480; the available tiers are 320/480/640.
Disabling it retains the chosen tier. The administrator model editor contains
only its existing generation quality and aspect-ratio capabilities.

The existing account fields are `ui.imageCompression` and
`ui.imageCompressionSize: {width, height}`. Valid numeric tiers remain readable.
Only explicit false disables the extra compression; absent/malformed legacy
values use the same enabled default in the interface and backend. A tier is
the square root of the existing Pi total-pixel budget, preserving aspect ratio
and small images. Disabled requests retain the existing 2048²-pixel and
1 MiB-per-image baseline. Originals, generation references/results/downloads,
Claude capacity and the Pi adapter are unchanged.

Native prompt admission creates an authenticated AgentRun. Before its prompt,
the executor reads current saved preferences, writes and binds that run's
private provider, and applies the same snapshot to Flash children. Shared
catalog routes carry only the baseline, including an explicit replacement for
the previous release's shared 480 value. Account preferences never overwrite
another account's provider. An active run retains its snapshot; a newly admitted
run reads the latest saved preferences without an extra queue/steer RPC.

Manual context compaction binds the account's private provider before invoking
the native command. Automatic compaction uses the active route; both summary
requests and the next prompt prepare retained image references through the same
Pi image policy. This includes images read by tools, while generation inputs,
generation dimensions, output originals and downloads retain their own paths.
No extra compaction implementation or image-token estimator is introduced.

The joint check passed all eight tier-by-manual/automatic cases using the real
compaction engine, Session, TokenMeter, Pi conversion and attachment store, with
an isolated mock model. A 1600×900 source produces 426×240, 640×360 or 853×480
reading copies; disabling the extra policy retains that small source's original
bytes under the baseline limits. Separate backend execution checks confirm that
the next run reads a changed preference and model without altering the previous
run's policy or source attachments. Reading/manual-compaction checks passed 81
cases and the existing native regressions passed 270 cases. These checks made no
paid requests and do not establish exact image token counts: Pi's existing
image-price estimate and Kiro's reported usage remain separate limitations.

## Header and settings reuse

The native Split/Terminal/Fullscreen and host workspace toggle reuse existing
buttons and icon artwork: 28px targets, 15px glyphs, 8px corners and gaps, equal
vertical centers and matching resting/hover colors. Custom fullscreen SVGs
are removed. The mobile main-sidebar control belongs to the measured host
toolbar so it cannot cover native Fullscreen. Existing actions and lower file
toolbar remain available.

OpenWebUI commit `881f7c940087c08a7bd84644a3bd4ad076abd578` supplies the settings
correction: save changed UI keys instead of a stale complete snapshot. The four
model-control entry points and the shared settings writer retain optimistic
local updates, serialization, rollback and the existing model-preference
version guard. Changing model pins/defaults and image settings from different
tabs therefore does not overwrite unrelated preferences.

## Other upstreams inspected

| Component | Current / inspected latest | Result |
| --- | --- | --- |
| Pi AI | 0.87.1 / 1.1.0 | Catalog, provider and stream API changes require a separate migration; no demonstrated Kiro image-accounting repair. |
| OpenWebUI | WangH 0.8.0 / reference 0.11.4 | Adopt the partial-settings repair through current owners; retain native chat and existing restored behavior. |
| agent-browser | Executor 0.33.2 / 0.39.0 | Daemon cancellation and selector snapshots are relevant future Executor upgrades, not included in this release. |
| Codex CLI | Optional child 0.153.4 / 0.162.1 | App-server startup changes affect Codex children; no ordinary chat loading improvement is claimed. |
| OpenCode | Not composed / 1.18.35 | Its AI SDK provider patches do not apply to the current Pi provider. |
| OpenTerminal | 0.14.0 / 0.14.0 | MCP authentication fix is already present. |
| Smart Charts | Imported skill 8.4.0 / plugin 8.4.1 | Skill content is unchanged; the update concerns an unused standalone dependency graph. |

The Context, Electron Browser and Univer standalone runtimes are not composed;
their new module/viewer implementations are not imported as duplicate owners.
Reference checkouts under `subproject` remain unmodified.

## Real Sonnet image request

One real `Claude sonnet 5` request used the isolated full OpenWebUI/DSH native
upload and session path, built from the deployed 034735 images, with the real
authorized New API connection. No real user's identity or conversation was
used. Sonnet correctly identified the synthetic title, code K7M42 and the
red square 42, blue circle 7 and green triangle 3.

The permanent PNG remains 1600×900 and 44,887 bytes. The execution-time Pi
request cache contains the corresponding 640×360 JPEG of 21,750 bytes, verified
by the actual variant ID and source/derivative hashes. The final HTTP image
payload was not captured; this is evidence of the prepared request copy.

One request and settlement recorded uncached input 1,302, cache read 0, cache
write 9,420 and output 115: 10,722 total input tokens. New API quota was 16,007;
the WangH fee was 0.0336147 credits. Native execution took 6.417 seconds and the
model step 4.911 seconds. The temporary provider configuration and egress
network were restored. This successful sample does not establish the cause
or resolution of the earlier Kiro image usage anomaly.

## Evidence

The source GUI lane passed 10,205 tests with one skipped across 631 files.
Personal runtime checks passed 373 cases plus 32 child-provider cases; the
final legacy-boolean correction passed its 54 focused cases. The unrelated
terminal fixture with a missing `agent_session` table remains separately
recorded and is not described as a backend-suite pass. Header checks passed
159 cases; actual source editor save/reload and setting isolation checks passed.

Builds, expected file hashes, final image acceptance and deployment results are
recorded under `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261010-041924`.
Detailed investigations and the anonymized Sonnet evidence remain under
`/home/wanglab/.cache/wanglabai/investigations/20261010-alpha2-latency`.
No version notes, production data migration or Executor replacement is needed.

Final artifact verification matched 4,671 WebUI files and 363 Worker files.
The final packaged browser checks passed all eight light/dark header geometry
cases at 1440/1024/768/390 widths, including hover styles, containment and the
existing file actions. Personal settings passed actual database writes, reload,
disable/reenable, English/Chinese search and unrelated-key preservation; the
isolated fixture's exact original settings were restored. Light and dark
screenshots were inspected. Ten startup errors from `crypto.randomUUID` on
the plain-HTTP isolated origin are recorded as a secure-context limitation;
these targeted checks are not described as a full browser-lane pass.

Deployment replaced WebUI and all four Workers using pinned images. All five
services became healthy; local and public version identities match the release,
and every persistent mount matches its predeployment snapshot. The previous
release Compose remains available for rollback. Source and version-note hashes
were rechecked immediately before activation.

After deployment, the isolated fixture containers/network and nine exact
task-owned temporary paths were removed, reclaiming 1,609,322,496 allocated
bytes. The unreferenced 022242 WebUI image was also removed. Current and rollback
images, production conversations/uploads/workspaces, persistent volumes, formal
backups, source and sanitized investigation/release evidence remain available.
Cleanup ownership, mount checks and results are recorded in the release folder.
