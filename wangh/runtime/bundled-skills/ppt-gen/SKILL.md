---
name: ppt-gen
disable-model-invocation: true
user-invocable: true
description: Design, create, and revise presentations with editable PowerPoint slides. Deliver a self-contained PPTD project directory, its downloadable source archive, a .pptx file, and rendered review images using local tools. Supports product presentations, research updates, thesis defenses, teaching, and technical reports.
---

# PPT_Gen

Create finished, editable presentations in the current workspace. The workflow is **PPT_Gen**, displayed as **PPT Generator** in English and **PPT 生成** in Chinese. The command is `/ppt-gen`. Reply in the user's language.

## Environment and Files

Resources live in the read-only directory `/opt/wangh/bundled-skills/ppt-gen`. Resolve `reference/` and `scripts/` relative to that directory. Keep generated projects, images, notes, and exported files in the current session's working directory. Do not change or delete the user's source files.

The Executor supplies `drawio2pptx 0.0.7`, `python-pptx`, PyYAML, Pillow, LibreOffice Impress, Poppler, Fontconfig, and Noto CJK fonts. Conversion and rendering run locally and require no presentation-service account. Do not install dependencies during a task. Report a missing runtime dependency precisely.

Use the registered file tools to write project files and the Shell tool to run the supplied scripts. Localhost addresses inside the Executor are not user-facing preview URLs. Deliver normal absolute workspace file links for the PPTX and source project.

## 1. Establish the Content

- Use the user's topic, audience, duration, slide count, language, and source material. Infer routine choices from the request; ask only for information necessary to produce the requested presentation.
- For research, read the supplied paper or notes first. Retain actual methods, measurements, sources, and limitations; never invent experimental results or citations.
- For a thesis defense, give methods and evidence adequate time. A requested slide count takes precedence over a generic template.
- For an existing PPTX, inspect it with `python-pptx`; preserve the original and create a new output. Extract a user-provided template's style into the workspace with `scripts/analyze_pptx.py INPUT.pptx OUTPUT-style.md`.
- For an existing PPTD project, read [the format reference](reference/pptd.md) and the [local export support](reference/local-export.md). Edit a copy of the project and export it locally. Unsupported features produce an error naming the page and element; resolve them deliberately and report any remaining limitations. Do not claim lossless conversion of arbitrary PPTD/PPTX files.

## 2. Choose and Apply a Design

Read [slide categories](reference/slides_categories.md), the applicable guide in `reference/slides_categories/`, and one relevant theme from `reference/design_system/`. These resources define composition, visual hierarchy, colors, and typography; adapt their coordinates to the chosen canvas.

Local Draw.io examples are available for [classic academic](reference/style1-classic-academic.md), [minimal typography](reference/style2-minimal-bigtype.md), [warm academic](reference/style3-warm-academic.md), and [modern technical](reference/style4-tech-modern.md) layouts. They are design references, not fixed page counts or mandatory palettes. User-supplied brand and template choices take precedence.

- Give each slide one clear purpose. Vary layouts to fit evidence, comparisons, methods, and conclusions.
- Use real diagrams, plots, source images, and product or experiment imagery when they communicate the subject. Download referenced images into the project's `media/` directory before conversion. Use the model's registered web tools for research and retain source URLs; the exporter does not fetch external resources.
- Keep text, lines, and shapes editable. Do not flatten every slide into a screenshot to simulate a presentation.
- Preserve whitespace, alignment, and consistent margins. Reduce or split content instead of shrinking body text to fit an overloaded page.
- Complex charts can be generated with the installed plotting tools and inserted as images, with the editable chart source included. Do not represent raster charts as native editable PowerPoint charts.

## 3. Write a Complete PPTD Project

The default deliverables are a complete, editable **PPTD project directory** and
its **PPTX file**. Only skip PPTX generation when the user explicitly requests
PPTD alone. A ZIP of the project makes the editable files easy to download.

Read [local-export.md](reference/local-export.md) first for the supported native
elements and [pptd.md](reference/pptd.md) for the full source schema. Use one main
`.pptd` file, one `.page` file per slide, and relative paths to local media:

```text
presentation/
  presentation.pptd
  pages/
    01-cover.page
    02-content.page
  media/
    product.jpg
```

Use `version: v2` and a consistent `size: [960, 540]`. PPTD uses 1 px = 1 pt;
titles around 36-48 pt and body text around 18-24 pt suit this canvas. Theme colors
and text/table styles belong in the manifest. Keep text, figures, and media in
the current working directory. Put requested speaker notes in each page's
`notes` field, or supply a Markdown notes file during export.

For product presentations, a self-contained, runnable example is provided in
`examples/product-brief/`. Copy it into the workspace before editing or exporting;
the bundled directory is read-only. It contains a full-width product photograph,
editable specification table, source link, notes, and four entrance effects.

When the user requests element entrance animations, use page-level `animations`
with `appear`, `fade-in`, `fly-in`, or `zoom-in`. Set `onClick`, `withPrevious`, or
`afterPrevious` to match the intended delivery. Use a few meaningful groups and
preserve readable static slides. Do not add unsupported motion paths, emphasis,
or exit effects and silently replace them with slide transitions.

## 4. Generate the PowerPoint File

Run the converter directly through the Shell tool or Terminal:

```sh
python3 /opt/wangh/bundled-skills/ppt-gen/scripts/export_pptx.py \
  presentation/presentation.pptd --output presentation.pptx \
  --project-archive presentation-project.zip
```

Add `--notes speaker-notes.md` only when a separate notes file is used. The
converter preserves per-page notes, uses editable PowerPoint elements, packages
the referenced source files, and reports unavailable fonts and conversion errors.
Use a new filename for revisions; `--overwrite` is only for explicitly replacing
a generated output. The source project is never overwritten.

For revisions that must retain a supplied PPTX template's exact masters or native
chart objects, edit a new copy with `python-pptx` and retain the generation script.
Do not round-trip those objects through a less expressive format. Deliver the
original-format source and disclose this exception to the usual PPTD output.

### Existing Draw.io Projects

The same converter continues to accept `.drawio`. Use this path for an existing
Draw.io deck or editable complex diagrams; a new general presentation should use
PPTD. Include the Draw.io project when it is the actual source.

Use one uncompressed `.drawio` XML file with an `<mxfile>` root and one `<diagram>` per slide. Each diagram has its own `<mxGraphModel page="1" pageWidth="1920" pageHeight="1080">` and root cells `0` and `1`. Element IDs are unique within each diagram. Preserve the same page size across all slides.

The default canvas is 1920 by 1080. Its PowerPoint size is 20 by 11.25 inches, so a 40 pt body font has the visual scale of about 27 pt on a conventional widescreen slide. Use roughly 40 pt body text, 48-54 pt headings, and 24-30 pt captions at this canvas size. Adapt these values when the user supplies a different size.

Use `whiteSpace=wrap;html=1;` for text. Encode XML attribute line breaks as `&#xa;` or escaped `<br>`; literal newlines in attributes become spaces. Build XML with a structured XML API and escape text and attributes.

```xml
<mxfile>
  <diagram id="slide-1" name="Title">
    <mxGraphModel page="1" pageWidth="1920" pageHeight="1080">
      <root>
        <mxCell id="0"/>
        <mxCell id="1" parent="0"/>
        <mxCell id="s1-title" value="Research update" style="text;html=1;whiteSpace=wrap;fontFamily=Noto Sans CJK SC;fontSize=64;fontStyle=1;fontColor=#18252B;align=left;verticalAlign=middle;" vertex="1" parent="1">
          <mxGeometry x="120" y="180" width="1680" height="160" as="geometry"/>
        </mxCell>
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>
```

Prefer `Noto Sans CJK SC` for Chinese and `DejaVu Sans` for Latin text unless the user's chosen font is installed. The original font-design guide is [available here](reference/fonts.md); it does not mean every listed font is installed.

Keep the `.drawio` source, downloaded media, and optional speaker notes together.
Embed images in Draw.io as data URLs. Speaker notes use `## Slide N` or
`## 第 N 页` headings. Conversion uses `drawio2pptx` for editable shapes and text,
repairs Chinese wrapping, and adds the notes and slide-level fades.

```sh
python3 /opt/wangh/bundled-skills/ppt-gen/scripts/export_pptx.py \
  presentation.drawio --output presentation.pptx --notes speaker-notes.md
```

Omit `--notes` when none were requested. Do not insert another Skill command or
invoke the paper-writing Skill unless the user also requested it.

## 5. Check the Actual Slides

Render the generated PPTX using LibreOffice and Poppler:

```sh
python3 /opt/wangh/bundled-skills/ppt-gen/scripts/export_images.py \
  presentation.pptx --output-dir presentation-review
```

The output directory must be new. Rendering produces page images and `overview.png`; previous review evidence is preserved. Open the overview and representative full-size pages using the image-reading tool when the selected model supports images. Check long titles, Chinese wrapping, clipping, overlaps, contrast, image proportions, and page boundaries. Revise affected slides and export again before delivery.

For an additional text-fit estimate, run `scripts/render_check.py presentation.pptx --no-render`. Font measurements are not a substitute for checking rendered slides. If rendering or visual inspection is unavailable, state that limitation rather than claiming visual verification.

## 6. Deliver

Verify that the PPTX opens, its slide count matches the request, its referenced
images render, and the intended text remains editable. Deliver the `.pptx` and
the PPTD project ZIP through workspace file links; keep the editable project
directory in the workspace. Include requested notes and review images. For an
existing Draw.io or PPTX revision, deliver its actual source instead of claiming
to have produced a PPTD project.

Mention remaining font substitutions or unsupported effects. Static review
images cannot demonstrate animation playback. Do not claim fonts are embedded
unless the generated file actually contains them.
