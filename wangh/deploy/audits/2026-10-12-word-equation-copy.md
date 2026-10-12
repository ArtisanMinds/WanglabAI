# Markdown file preview equation copying — 2026-10-12

File previews did not use the assistant selection's semantic clipboard path,
and the Svelte formula click copied only TeX. The earlier `taggedEquation`
implementation still exists and is reused without changing its Word layout:
an editable MathML equation centered in a document-width borderless table,
with the author's number right-aligned in the final cell.

The existing DOM-to-Markdown converter and its MIT notice now live in
`ui-primitives`, shared by assistant messages, React Markdown previews and
WebUI's three existing file Markdown preview containers. Selecting part of a
formula retains the complete formula and tag. Copying editable fields or across
different Markdown containers retains the owning control's behavior. Clicking
a Svelte formula writes original TeX and semantic HTML, and reports success
only after a successful clipboard write. Source-page Copy retains raw source.
No additional renderer, dependency, button, model request or startup wait was
introduced. Both image build paths ship the reused converter's license notice.

## Verification

- Focused math/cache/image-copy regressions: 20 passed.
- Complete GUI unit lane: 631 files, 10,217 tests passed; one skipped.
- Existing WebUI file modal edit regressions: five passed.
- DSH primitives/chat TypeScript build and both frontend builds passed.
- Built math rendering browser replay: one passed, with unchanged golden.
- Actual Chromium clipboard: four checks passed for Svelte formula click,
  file-preview formula click, partial formula Ctrl+C and whole-preview Ctrl+C.
  All retain MathML, original TeX, the 8%/84%/8% full-width table and `(3)`
  right-aligned, with no browser errors in these required checks.
- Root `npm run check`: 315 errors and eight warnings across 85 files.
  Changed copy modules and components have no reported diagnostics. This
  release is not a passing root type check or a full browser acceptance pass.
- Native Microsoft Word paste was not tested on this Linux host. Browser
  clipboard serialization preserves the established Word-compatible HTML.
  An optional source-editor check timed out while awaiting CodeMirror; this
  is recorded separately from the four required preview-copy checks.
- Packaged image hashes: 5,006 WebUI and 28,389 Worker files matched.
  Retained Host/runtime files and prior content-hashed browser assets matched.

## Deployment

WebUI and all four Workers run `0.8.0-20261012-223607`. The standard runtime
image targets and activation helper verified healthy services, the main/public
release identity, published file hashes, and identical persistent mounts and
memory limits. Executor remains `0.8.0-20261007-203800`.

No database or session migration, provider request, production file cleanup or
restore occurred. Conversations, uploads, workspace files, volumes and formal
backups remain on their existing mounts. `VERSION_NOTES.md` is unchanged.

Build and deployment evidence is in
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261012-223607`.
Browser evidence and actual clipboard payloads are in
`/home/wanglab/.cache/wanglabai/investigations/20261012-word-equation-copy`.
