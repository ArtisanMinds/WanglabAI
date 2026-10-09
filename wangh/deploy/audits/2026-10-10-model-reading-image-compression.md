# Model reading image compression

Follow-up to the deployed alpha.2 backports in `0.8.0-20261010-022242`.
The WebUI follow-up build is `0.8.0-20261010-034735`; Worker and Executor
artifacts retain their deployed revisions.

## Behavior

The existing model editor now offers Image Compression and the choices
320 / 480 / 640. Compression defaults to enabled at 480, including models
whose stored metadata predates these fields. An explicit disabled setting is
retained, and disabling the control preserves the selected size. The controls
reuse the existing Capabilities fieldset, Checkbox and select styling, with
English and Simplified Chinese translations.

The existing Pi request budget is an area: the selected number squared.
It preserves aspect ratio, avoids enlargement and does not force a square
canvas. For example, a stored 1920×1080 image becomes 640×360 at the default
480 tier. Disabling the extra compression restores the existing request
baseline of 2048² pixels and the 1 MiB per-image target. Permanent attachment
normalization and stored originals are unchanged.

`ModelMeta` validates a strict boolean and the three offered sizes. The shared
`_dsh_profile_overrides` maps them to the existing `requestImagePixelBudget`
for both managed catalog and runtime profiles. Parent and Flash child routes
read their own model policies independently. No new adapter, token estimator,
image processor, preference bridge or component is introduced.

Standalone image models disable these controls and are excluded from the new
policy at the backend. Their existing processing remains unchanged. A chat
model's `generate_image` tool continues to use the separate authorized original
file path, generation options and durable output saving. The reading budget
does not resize its reference file, generated output or download.

## Verification

- Existing model settings suite: 32 passed.
- Reading and generation tool/relay/native cases: 111 passed.
- Pi geometry, image cache, context and configuration: 64 passed.
- Expanded model/profile contracts: 299 passed, one unrelated case deselected.
- Real Svelte/Chromium editor probe: six groups passed, including three-tier
  save/reload, missing metadata, disabled size retention and image-model exclusion.
- Actual Pi context probe covers uploaded images and `read_image` results at
  all three tiers, portrait/landscape/thin/small images, disabled baseline,
  unchanged original SHA256 values and cached derivative reuse without writes.
- Generation tool tests compare original 1600×900 reference bytes and the
  generated 1024×1024 bytes exactly at every reading tier.

The deselected terminal lease fixture fails because its temporary database lacks
`agent_session`. Removing the complete new runtime branch in an isolated copy
reproduces the same failure; the traceback is retained. This is not presented
as a full backend-suite pass. No paid provider call or production test record
is required for these checks.

The Claude context settings remain 256000/220000. This compression setting
does not establish that Kiro's unusual reported image usage is fixed; the
upstream accounting and local Pi image-estimation issue remains separately
documented in the preceding audit.

Evidence is retained under
`/home/wanglab/.cache/wanglabai/investigations/20261010-alpha2-latency`.
The build, packaged-file checks and activation record are under
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261010-034735`.
