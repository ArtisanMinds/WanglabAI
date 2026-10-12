# Copied equation numbers — 2026-10-12

The user's Word paste split `(17)` and `(18)` across lines, and one label
continued on the next page. The shared clipboard table reserved only 8% for
the label and permitted both text wrapping and row splitting.

`ui-primitives/clipboard-html.ts` keeps the existing editable MathML and
original TeX. Numbered equations now reserve equal point widths on both
sides, leave the remaining width for the centered equation, and keep the
right-aligned label together. HTML nowrap, CSS and Office-specific attributes
are serialized directly so the browser preserves them. The table row retains
the legacy `page-break-inside:avoid` spelling recognized by Office importers.
Internal mathematical tables are unchanged. Existing file and assistant copy
entry points share this implementation.

## Verification

- Focused formula, cache and image-copy regressions: 21 passed.
- GUI unit lane: 631 files, 10,218 tests passed; one skipped.
- DSH client TypeScript, client bundles and both frontend builds passed.
- Built math browser replay passed with the existing golden.
- Actual Chromium clipboard: 12 scenarios passed with no page or console
  errors. Formula clicks, partial selections and whole-file selections retain
  `(17)`, `(18)`, `(123)` and `(12345)`, original TeX and MathML. At 320px and
  24pt, all four labels remain complete on one line and right-aligned; the
  middle cell and outer MathML container remain centered. Both written and
  read-back clipboard HTML retain the Office and legacy page-break attributes.
- LibreOffice imports of the actual clipboard tables at 320px and 180px keep
  all four labels on one line and export four `w:cantSplit` rows. Its HTML
  importer flattens MathML, so this verifies table geometry only. Native
  Microsoft Word paste was not tested on this Linux host. Very wide equations
  can still exceed an unusually narrow destination column.
- The root type check was not repeated. Its previously recorded baseline is
  315 errors; this release does not claim a passing root type check or complete
  browser acceptance.

## Deployment

WebUI and four Workers run `0.8.0-20261012-233122`. Packaged file verification
matched 5,006 WebUI files and 28,393 Worker files. The activation helper
verified the running images, healthy services, main/public release identity,
published client files and identical persistent mounts and memory limits.
Executor remains `0.8.0-20261007-203800`; there is no session or data migration.
`VERSION_NOTES.md` is unchanged.

The first activation's live verifier returned a bare hash map where the
activation helper expected a `hashes` envelope. Its failed verification
automatically restored the preceding release. The corrected verifier was
tested against the pinned image before the successful activation. Both
attempts remain recorded in the release evidence.

Build and deployment evidence:
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261012-233122`.
Clipboard and Office geometry evidence:
`/home/wanglab/.cache/wanglabai/investigations/20261012-word-equation-nowrap`.
