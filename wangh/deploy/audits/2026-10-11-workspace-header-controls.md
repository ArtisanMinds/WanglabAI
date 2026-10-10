# Workspace header controls — 0.8.0-20261011-045232

The workspace controls and host sidebar buttons now use the original larger
sidebar geometry on desktop and mobile: 32px buttons, 20px glyphs, 8px corners
and 8px gaps between controls. The original vertical alignment is retained.

The mobile sidebar entry reuses the existing `IconButton`. The existing
same-origin host-controls action also shares computed sidebar ink and hover
colors, with cleanup for its theme listener. Explicit theme changes and system
theme changes update the embedded controls without adding polling or another
observer. Resting colors remain gray-600/400; hover backgrounds use the original
opaque gray-100/850 tokens. Disabled Split retains its 0.4 opacity.

At widths up to 360px, the existing tab strip reclaims leading whitespace and
empty flex gaps. Add Tab retains its 28px button, handler and return-to-folder
behavior; fixed controls retain their full size. No new navigation component or
parallel layout implementation was introduced.

Validation used the actual served artifacts in an isolated fixture. Twelve
Chromium scenarios covered 1440/390/320px, both themes, hover colors, sidebar
closing/reopening and opening a file then returning to its folder at 320px.
All target controls had a shared center at y=24px and the geometry above.
The final run had no browser errors or model requests and used no production
data. Earlier failed attempts and their resolutions remain in
`header-size/resolved-failures.json`; this is focused acceptance, not a full GUI
suite result. The fixture containers, network and private state were removed.

WebUI and native builds, focused component checks, offline overlay replay,
28,386 Worker and 4,960 WebUI packaged-file comparisons passed. The full runtime
and its 84 client exports/73 dynamic factories were preserved. The release
snapshot verifies 40 source files, including the prior runtime repairs and the
unchanged `VERSION_NOTES.md`.

Production is deployed at `https://seuai.chat`; local and public version
identities match this release and all five services are healthy. Persistent
mounts, conversations, uploads and workspaces are unchanged, with no migration.
Each Worker retains 16 GiB, totaling 64 GiB; WebUI is separate and uncapped.
Executor remains `0.8.0-20261007-203800`.

Evidence: `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261011-045232`.
