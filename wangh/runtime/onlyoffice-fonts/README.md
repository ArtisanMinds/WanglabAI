# ONLYOFFICE document fonts

This derives from the existing `onlyoffice/documentserver:9.2.1` image, pinned
to its current digest. It uses the vendor's `documentserver-generate-allfonts.sh`
and preserves document font declarations, the selected vendor fonts, and embedding rights.
No Windows or Office font download is added.

The native font combo offers 15 common logical families. Chinese families
show both their Chinese and English names, and the existing combo searches
either name (including the old FangSong/KaiTi GB2312 aliases). This affects
only the native UI collection. The rendering catalog retains the requested
families and measured CJK, Latin, symbol and math fallbacks for older documents.
Removed families continue through the native fallback mechanism without
rewriting their document declarations. The selected logical name is written through
the native font setter. On first font load, its existing completion callback
keeps that logical name instead of replacing it with the physical fallback's
name. Existing document declarations are not globally changed.

| Requested family | Installed match in this image | Source and license |
| --- | --- | --- |
| SimSun / 宋体 | Noto Serif CJK SC | Ubuntu `fonts-noto-cjk`, SIL OFL |
| DengXian / 等线 / DengXian Light / 等线 Light | Noto Sans CJK SC | Ubuntu `fonts-noto-cjk`, SIL OFL |
| SimHei / 黑体 | FandolHei | Fandol from Ubuntu `texlive-lang-chinese`, GPL with font exception |
| Microsoft YaHei / 微软雅黑 / Microsoft YaHei UI / 微软雅黑 UI | Noto Sans CJK SC | Ubuntu `fonts-noto-cjk`, SIL OFL |
| FangSong / 仿宋 / FangSong_GB2312 / 仿宋_GB2312 | FandolFang (ONLYOFFICE name: FandolFang R) | Fandol from Ubuntu `texlive-lang-chinese`, GPL with font exception |
| KaiTi / 楷体 / KaiTi_GB2312 / 楷体_GB2312 | FandolKai | Fandol from Ubuntu `texlive-lang-chinese`, GPL with font exception |
| Calibri | Carlito | Existing vendor `core-fonts/crosextra`, SIL OFL; metric-compatible replacement |
| Aptos | Carlito | Existing vendor font; style substitute, not metric-identical to Aptos |
| Arial | Arial | Existing vendor image `msttcorefonts`; no extra proprietary file copied |
| Times New Roman | Times New Roman | Existing vendor image `msttcorefonts`; no extra proprietary file copied |
| Cambria | Caladea | Existing vendor `core-fonts/caladea`, SIL OFL; metric-compatible replacement |
| Garamond | EB Garamond (ONLYOFFICE name: EB Garamond 12) | Ubuntu `fonts-ebgaramond`, SIL OFL; style substitute |
| Cambria Math / Asana Math | Asana Math | Existing vendor `core-fonts/asana/ASANA.ttc`, SIL OFL, OpenType MATH table |

The CJK families, Aptos and Garamond use explicit style substitutes; their
metrics can differ from the requested Microsoft fonts. DengXian Light uses
Noto's regular face, not a matching Light weight. Carlito and Caladea are
metric-compatible alternatives for Calibri and Cambria. Fandol provides
common Simplified Chinese FangSong, Hei and Kai glyphs; unsupported
characters retain the renderer's existing glyph fallback. Latin text and mixed
Chinese in a Latin-only font retain existing per-glyph fallback. Asana Math
supports native OOXML/OMML math, including stretchy radicals and fractions;
different math fonts can still change equation spacing. Existing document
declarations and source files are never rewritten.

The local `gongwen-skill` font file was inspected but is not copied: its project
MIT license does not establish an independent redistribution license for that
font. The Fandol fonts and their README/COPYING are extracted from an authenticated
Ubuntu package. Noto, EB Garamond and Fandol license notices remain in
`/usr/local/share/licenses/office-fonts/`; vendor notices remain in place.

ONLYOFFICE does not use fontconfig alone to pick its document fonts. Its
generator writes the same native font-selection records into
`font_selection.bin` and both browser/converter `AllFonts.js` files. The small
`font-aliases.py` adapter uses the existing alternate-family field from
`ONLYOFFICE/core` `DesktopEditor/fontengine/ApplicationFonts.cpp` serialization,
then lets the original generator build JS caches. It changes no font bytes,
file IDs, glyph ranges, original families, metrics, or embedding restrictions.
If a genuine requested family is installed, its name takes precedence and the
fallback alias is omitted. A format change fails the image build rather than
silently emitting incompatible caches. The script also runs after font-list
generation at normal startup, so later approved local fonts remain supported.
Fontconfig corrects FandolHei Bold's upstream weight metadata during scanning
so regular text selects the regular face; the font file itself is unchanged.

`font-prune.py` removes unused physical font files from the product image,
including unused bitmap fonts, and removes all old numbered browser-font
outputs before the vendor generator rebuilds them. It keeps the complete
shared Noto CJK collections without modifying font bytes. Besides the chosen
families, real DOCX/PPTX conversion requires Droid Sans Fallback, NanumGothic,
Noto Sans KR and DejaVu Sans; generic serif/sans/mono and Office symbol faces
also remain. The per-file reasons, hashes and before/after counts are recorded
in `/usr/local/share/licenses/office-fonts/inventory.json`.

The final stage reuses this repository's `Dockerfile.runtime` rootfs-copy
pattern. It retains the pinned vendor's runtime environment, entrypoint,
ports, volumes, labels and effective working directory, while omitted lower
layers no longer carry removed font bytes. A normal `RUN rm` alone would not
remove those bytes from a distributable image. The fonts.3 comparison reduced
source fonts from 665 files / 303.6 MB to 67 / 161.4 MB and generated web fonts
from 231 / 286.8 MB to 53 / 157.6 MB. Image sizes are uncompressed layer totals;
retaining rollback images does not immediately free host storage.

Actual cold-browser measurements reduced the compressed font catalog from
34,060 to 17,389 bytes. Used-font payload did not decrease: the 28-name DOCX
requested about 106.4 MB and the PPT about 19.3 MB both before and after. Unused
font files were not downloaded previously, so a smaller font pool is not a
claim of faster document opening or lower whole-page transfer.

Build and validate from the repository root:

```sh
docker build -t wanglabai-onlyoffice:9.2.1-fonts.5 \
  -f wangh/runtime/onlyoffice-fonts/Dockerfile wangh/runtime/onlyoffice-fonts
python3 wangh/runtime/onlyoffice-fonts/verify.py \
  wanglabai-onlyoffice:9.2.1-fonts.5 /tmp/onlyoffice-font-verification
```

Verification adapts the repository's existing DOCX rendering fixture into 28
pages, one per requested name, retains all requested font declarations, adds
normal/bold/italic/bold-italic text and native OMML. It runs
the real `x2t` PDF converter in a temporary container with networking disabled,
checks embedded PDF families by page, Chinese and math text, the unchanged
source hash, and produces a PDF, equation PNG, and JSON report. It needs the
host's existing `pdffonts`, `pdftotext`, and `pdftoppm`.

For production, update only the canonical Compose `onlyoffice.image` to the
built image and recreate that service through
`wangh/deploy/production/compose.json`; preserve its JWT configuration, network,
and existing data mounts. The parent release owns that change. Do not mount an
old generated `fonts/`, `AllFonts.js`, or `font_selection.bin` over the image.
Build and startup derive the vendor cache tag from the font index, native UI,
three SDKs and the Word and presentation editor entry pages.
The three SDKs retain their native spellchecker with a Han-only word filter;
English and mixed words continue through the existing proofreading path.
The Office relay passes through the Docs cache headers. The bootstrap
`api.js` uses `no-store` and versioned editor resources use the browser cache.
The runtime manifest is `/var/www/onlyoffice/documentserver/font-fallbacks.json`.

The image precompresses Word and PowerPoint scripts, styles, locales, the
font engine and browser fonts with Brotli quality 9. Ubuntu's static Brotli
module negotiates the response in the Docs container. The WebUI and host
Nginx forward the encoded bytes. Clients can also request gzip or identity.
After native font regeneration, a numbered font reuses its prebuilt encoding
only when its contents match. New custom font bytes use the vendor's gzip
path. User documents and save callbacks use their existing transport.

The production Docs container stays running between Word and PowerPoint
sessions. The native editor pages preload their own application script and
the two SDK scripts when a document opens. RequireJS runs them in its original
order. Each editor hides the header logo and the About button and panel.
The standard `DocsAPI.DocEditor.warmUp` page (`api/documents/preload.html`)
keeps only the Word and PowerPoint SDKs, application scripts and styles, and
the shared vendor scripts; Files opens spreadsheets with Univer. The build
asserts the removed spreadsheet and Visio lines, rewrites its gzip copy and
adds the page to the cache-prefix hash. Its native font call still loads 17
Latin font files (about 2.9 MB Brotli), not the CJK collections. In fonts.6
the page transfers 5.7 MB besides those fonts, down from 28.6 MB, and a
following Word editor shell loads 0 network bytes.
To measure first open, use a fresh browser context, click a document in Files
and time until the native document-ready event. Repeat in the same context
to measure reopening. Compare the same documents at the same network speed.

Independent browser verification used a new isolated Docs container and a
read-only test-document service, with no user credentials or production files.
The browser's actual native font picker matched all 28 requested names to
the PDF families (using the native names FandolFang R and EB Garamond 12),
and returned font resources for all 112 normal/bold/italic/bold-italic picks.
The isolated HTTP editor loaded the specimen with `Editor.bin` 200 and no
failed requests. The PDF's native OMML fraction and stretchy root were also
checked visually. Substitution does not promise matching Microsoft layout.

Native edit/save verification clicks the font combo, selects 宋体, 仿宋 and
Times New Roman, types text, and saves through a signed ONLYOFFICE callback.
The resulting DOCX retains those exact logical names in `w:rFonts`; reopening
the saved file with a new document key shows those names in the toolbar.
Keyboard searches for SimSun/FangSong/Times and browser IME composition for
宋体/仿宋 select the corresponding native combo entries. The build refreshes
both `app.js` and its gzip sibling and includes UI source in the cache hash.
