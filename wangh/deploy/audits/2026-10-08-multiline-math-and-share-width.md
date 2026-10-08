# Multiline formulas and share action width — 2026-10-08

The reported formula uses `$$` on the same lines as the opening and closing
`cases` environment. KaTeX already accepts this TeX. The compatibility flow only
accepted same-line dollar blocks, and micromark tried the later-registered
upstream math extension first. That extension interpreted the opening content
as fence metadata and did not close at the trailing `$$`. The block remained
pending and swallowed following inline formulas.

The existing compatibility flow now accepts multiline display-dollar blocks and
runs before the upstream extension. Incomplete formulas still retain readable
source until closed. Original TeX, rich-copy MathML, rendering settings, authored
tags and the shared renderer are retained. No additional parser, renderer,
dependency, model prompt or model request was introduced. The reproduced sample
renders two display formulas and four inline formulas.

Share actions retain the existing dialog, translations, logic and button styles.
Their full-width classes are replaced with the existing horizontal padding;
the footer aligns content-sized buttons to the right and wraps on small screens.

## Verification

- Four focused existing math files: 56 checks passed, including streaming
  incomplete/closed/settled transitions, following inline formulas and copying.
- Existing math DOM parity snapshots: four passed; 44 unrelated cases were
  intentionally filtered out. Bilingual README pairing passed.
- WebUI frontend build and DSH client/web builds passed.
- Packaged WebUI files: 4,898 matched. Packaged Worker files: 951 matched,
  including retained Host/runtime files and fresh frontend assets.
- Main and public APIs identify `0.8.0-20261008-195347`; WebUI and all four
  Workers use the pinned release images and are healthy.

These checks are scoped to this repair, not a full GUI acceptance pass. Earlier
independent GUI failures are not represented as resolved by these results.

## Deployment and storage

The Worker runtime was extracted from the running release image and reused
without rebuilding its Host/native dependencies. Only the fresh frontend dist
was overlaid; two preceding content-hashed assets remain available for browsers
with imports in flight. The standard production image targets and existing
activation/rollback helper were reused for WebUI and the four Workers.

Executor remains `0.8.0-20261007-203800`. No migration, paid provider request,
database restoration or production file cleanup was performed. Production
conversations, uploads, workspace files, volumes and formal backups remain.
The current and rollback images are retained. Only this run's extracted runtime
directory was removed after packaged-file verification. `VERSION_NOTES.md`
remains unchanged.

Evidence is retained at
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-195347`, including the
regression/DOM logs, build records, source and package hashes, activation log,
previous compose and main/public production verification.
