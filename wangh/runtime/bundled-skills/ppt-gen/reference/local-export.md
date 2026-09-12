# Local PPTD Export

`scripts/export_pptx.py` accepts PPTD v2 and existing Draw.io projects. It uses the
Executor's installed `python-pptx`, PyYAML, Pillow, Fontconfig, and `drawio2pptx`.
No hosted editor, account, browser, or external download is needed for conversion.

The PPTD manifest, page files, and all referenced media must reside inside the
project directory. References use relative paths. Download remote images before
export and keep their source URLs in the page notes or citations.

```sh
python3 /opt/wangh/bundled-skills/ppt-gen/scripts/export_pptx.py \
  project/presentation.pptd --output presentation.pptx \
  --project-archive presentation-project.zip
```

The directory remains editable. The optional ZIP includes the manifest, every
referenced page and image, and a separately supplied notes file. It can be
extracted and exported again without the original directory. Export refuses to
overwrite existing outputs unless `--overwrite` is explicit.

## Supported Elements

| Element | Local support |
| --- | --- |
| Manifest | PPTD `v2`, title, consistent page size, theme colors and text/table styles |
| Background | Solid color, linear gradient with transparency, local raster image |
| Text | Editable text, paragraphs, line breaks, simple lists, bold/italic/underline/strike, superscript/subscript, hyperlinks, theme styles, inline font/color styles, alignment, spacing, wrapping and vertical text |
| Shapes | Native preset shapes supported by `python-pptx`, geometry adjustments, solid/linear-gradient/image fills, borders, opacity, rotation and flipping |
| Images | Local images, proportional cover/contain, stretch, crop, opacity, preset crop shapes, rotation and flipping |
| Lines | Two-point native connectors, borders and arrowheads |
| Tables | Native editable cells, row/column sizes, merged cells, theme styles, alternating rows, per-cell text, solid/linear-gradient fills, per-side borders |
| Notes | Native speaker notes from each page or a separate Markdown file |
| Animations | Native `appear`, `fade-in`, `fly-in`, `zoom-in`; `onClick`, `withPrevious`, `afterPrevious`; duration, delay, direction for fly-in, easing and repeat |

The default PPTD page is `[960, 540]`; one PPTD unit equals one PowerPoint point.
Draw.io uses its existing 0.75-point pixel conversion and keeps that behavior.
Unavailable fonts are substituted with installed Noto CJK or DejaVu fonts and
listed in the conversion result. Fonts are not embedded.

## Features Requiring Another Representation

Native chart DSL, Font Awesome icon lookup, LaTeX formulas, custom SVG paths,
curved lines, shadows, radial gradients, gradient text, remotely loaded custom
fonts, image-filled table cells, emphasis/exit effects and motion paths are not
implemented by this local PPTD converter. Unsupported fields or element types
raise an error; they are not silently dropped.

Render complex charts/formulas/icons to project images and retain their source
data or generation script. Use existing Draw.io support for editable diagrams,
or `python-pptx` directly when native PowerPoint chart objects are required. For
an existing PPTX template, preserve its native source instead of claiming a
lossless round trip through PPTD.

## Actual Example And Review

`examples/product-brief/` is a complete two-slide product example, including a
photograph, native editable table, source link, speaker notes and all four entrance
effects. Copy it to the current workspace before running it; bundled resources
are read-only. Its README contains the exact export and render commands.

Use `scripts/export_images.py` on the generated PPTX to produce page images and
an overview. Review the actual images for clipping, text flow and missing media.
Static previews show the final slide layout; animation playback must be checked
in a presentation player. The exporter does not claim that a static preview has
tested playback.

The timing structure follows the supplied upstream animated PPTX example;
PowerPoint packaging and editable element generation use `python-pptx`. This is
a local implementation of the stated subset, not a bundled copy of the upstream
hosted converter.
