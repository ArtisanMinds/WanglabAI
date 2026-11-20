# Bundled Runtime Skills

These Skills reuse upstream workflows and their reference resources.
Users choose a task example in the market to open a conversation draft in the current folder.
Sending its command loads the workflow. Each workflow entry sets
`disable-model-invocation: true` and `user-invocable: true`; ordinary document
tools do not depend on loading one of these workflows. Image Generation and
Professional Search are the exceptions described under Runtime Adaptations.

## Sources

| Skill | Local upstream repository | Source commit | Imported directory |
| --- | --- | --- | --- |
| `investment-assistant` | `subproject/plugin/ai-app-lab` | `88c983d70a098110fc839f8cd05e29fa7715e6ce` | `demohouse/personal-investment-assistant` (v0.3.1, evidence policy and fingerprint comparison) |
| `investment-assistant` financial analysis | `subproject/plugin/laborany` | `e05f3946c4905a9b7c7352465f8c109086617a33` | `skills/financial-report` (statement analysis, peer comparison, ratios and investment guidance) |
| `investment-assistant` interpretation | SkillHub `@user_d0c0f066/financial-analysis-plus` | v1.0.0 | Signal checklist, judgment wording and conclusion-first structure, rewritten in `references/interpretation.md` |
| `drawio-diagram` | `subproject/skill/best-skills` | `9aa4e555950da6e43e7d98c5f0c7b70264204850` | `skills/drawio-diagram` |
| `excalidraw-diagram` | `subproject/skill/best-skills` | `9aa4e555950da6e43e7d98c5f0c7b70264204850` | `skills/excalidraw-diagram` |
| `smart-charts` | `subproject/plugin/dsh-smart-charts` | `0595787f346e53c81d617ce3f86888ebbd58b5d8` | `skills/smart-charts` (8.4.1) |
| `video-production` catalog | `subproject/plugin/awesome-claude-video-skills` | `b6e11b5c3f34afdc11a2b918214149dd95fa4395` | `data/skills.json` (532 entries) |
| `video-production` rendering resources | `smwbev/framewright` (MIT) | `7d3245abb94c745b8ce7fc06c4ea62ba295c6f12` | Canvas engine, sound and storyboard templates, selected references |
| `short-drama` | `subproject/plugin/drama-skills` | `3d813c30871b4db5f2387d83bdc3a49db8ce7b2b` | `skills` (0.11.2, twelve stages) |
| `paper-write` | `subproject/skill/best-skills` | `88a38bb6443ae29d0b2c6849c80b4d78fbb9b21a` | `skills/paper-write` |
| `patent-write` | `subproject/skill/best-skills` | `88a38bb6443ae29d0b2c6849c80b4d78fbb9b21a` | `skills/patent-write` |
| `wechat-article-writer` | `subproject/skill/best-skills` | `88a38bb6443ae29d0b2c6849c80b4d78fbb9b21a` | `skills/wechat-article-writer` |
| `md-report-summary` | `subproject/skill/best-skills` | `88a38bb6443ae29d0b2c6849c80b4d78fbb9b21a` | `skills/md-report-summary` |
| `gongwen-skill` | `subproject/skill/gongwen-skill` | `6a41282aa5ae3ed3bbc55ad9adc33bcff80c7353` | Official rules, style references, document models, and Word rendering |
| `ppt-gen` design references | `subproject/skill/open-ppt-skill` | `066cbc33a5b2fd702e3948837e4ad18e66076ec2` | `skills/open-kimi-ppt/reference` |
| `ppt-gen` local conversion helpers | `subproject/skill/best-skills` | `88a38bb6443ae29d0b2c6849c80b4d78fbb9b21a` | `skills/pptgen-drawio` |

Each imported directory contains its repository's original `LICENSE`.
PPT_Gen also retains `LICENSE.best-skills` for the reused conversion helpers.
The presentation workflow is named `PPT_Gen`, displayed as `PPT Generator` in
English and `PPT 生成` in Chinese; its command is `/ppt-gen`.

## Runtime Adaptations

Keep upstream attribution, licenses and synchronization history in maintenance files. Market skill instructions and their model-facing references should contain only guidance relevant to completing the task.

- Personal Investment Assistant (个人投资助手, `/investment-assistant`) combines financial statement analysis, peer comparisons, personal investment guidance and an on-demand watchlist. The current model uses enabled `web_research` for financial fields and `web_search` / `web_fetch` for public disclosures. Full analyses begin with conclusions, trace material changes to company, financing, local policy, industry or accounting causes using both search tools, and end with an overall assessment and signals to watch. The workspace terminal computes ratios, compares evidence and renders each full report as HTML and PDF. For upstream updates, review the pinned evidence rules and financial analysis methods, retain platform retrieval and manual refresh, and record each revised source in the table above. The bundle includes both upstream licenses.

- Image Generation (`image-generation`) is a local, model-invoked Skill; it is not user-invocable. It is listed only while the conversation's image generation tool is enabled, and covers prompt writing, `aspect_ratio` presets, in-image text, edits and the single result check for `generate_image`. The image model and resolution follow the user's settings in 设置 → 模型, and each result reports which were used.

- Professional search (`professional-search`) is available while `web_research` is enabled. Its query guidance follows the configured service's tool description: one retrieval intent, related fields and comparable periods, reuse of evidence, and stopping follow-ups that add no relevant data. It does not enable ordinary web tools or impose a call limit.

- Video Production (视频制作, `/video-production`) reuses Framewright's editable canvas HTML and the existing agent-browser, Chromium, ffmpeg, and ffprobe. Its local entry initializes a new workspace project, previews scenes, checks sampled frame determinism, and renders a verified MP4 with optional existing or synthesized audio. No Puppeteer download or additional service key is required. The copied Awesome catalog is a reference index; external generation services are not installed or configured by it.

- Drama Skills uses one optional market entry and the existing Work draft, editor, preview, and download controls. Version 0.11.2 uses the current five Markdown documents and retires the old authoring templates. The media breakdown tool incorporates the 0.12.1 subtitle sheet, transcript timing and shot detection updates; the planning schema stays on 0.11.2 for existing projects. The twelve stages are under `short-drama/skills`; the entry loads only the stage needed for the request. Script invocations use absolute resource paths and keep output in the current user's workspace. Project status replaces the standalone desktop Dashboard. Python, ffmpeg, ffprobe, and CJK fonts are already installed. External production adapters require the current user's configuration; the optional Remotion renderer is not installed. The bundle does not add a video generation service or enable subagents.

- Draw.io and Excalidraw are optional, user-invoked diagram workflows. Both default to 2D diagrams, retain editable native files, and save SVG previews in the current workspace. If no native exporter is installed, the SVG is explicitly a schematic preview. Neither workflow adds an editor server or installs desktop dependencies.

- Resources resolve under `/opt/wangh/bundled-skills/<name>`. Scripts keep the
  current session workspace as the working directory and write deliverables
  there. They do not write into the shared resource directory.
- The entry points require explicit user invocation and specify replies in
  the user's language. The former local `pdf` and `word` wrapper Skills were
  removed; basic PDF and Word operations use the installed document tools.
- Paper writing reads the references relevant to the current task, preserves
  research evidence, verifies citations, and follows the requested output format.
- Reports reuse the upstream APB, 3P, update, retrospective, and introduction
  templates. External search supplies background, not private accomplishments.
- Data Charts reuses the Smart Charts parser, transformations, renderers, and
  bundled ECharts assets. Excel, CSV, and JSON produce standalone interactive
  HTML in the current workspace. The optional `/smart-charts` command loads the
  workflow; no chart server or external model API is added. HTML previews run
  scripts and exports in an isolated frame without same-origin access.
- Official documents reuse gongwen-skill's type-specific rules and local Word
  formatter. Drafting uses the current model; its standalone plugin settings,
  LLM discovery, updater, and global data cleanup are not included.
- PPT_Gen reuses the upstream composition, typography, theme, and slide-category
  references. Local PPTD and Draw.io conversion produce editable PowerPoint.
  Existing PPTX templates can also be revised directly with `python-pptx`.
- Conversion, CJK wrapping repair, speaker notes, fade transitions, and rendering
  use image-provided dependencies. Tasks do not install packages. Render jobs use
  independent LibreOffice profiles so concurrent jobs do not share a UI process.
- Preview images require a new output directory. Existing projects, PPTX outputs,
  and review evidence are preserved; replacing a generated PPTX requires the
  explicit `--overwrite` option.
- Generated presentations and projects use workspace preview and download links.
  No standalone editor server or presentation-service credentials are required.
- WeChat instructions use absolute script paths and workspace-relative output.
  The Draw.io helper resolves `images/` from that workspace. Its optional
  standalone `drawio` executable is not installed by this image.
- WeChat npm dependencies are resolved by the included lockfile at image build
  time. Draft upload requires an explicit request and the current user's
  credentials. The script uploads a cover and creates a draft; it does not
  automatically replace local article-image links or publish the draft.
- The WeChat placeholder file is named `wechat.env.example` so the build's
  exclusion of real `.env` files does not omit it. Unsupported author and
  automatic-publishing environment examples were removed.

## Image Dependencies

The Executor keeps the OpenTerminal base image's Node 22 runtime. A separate
Node 24 build stage installs `agent-browser@0.33.2`, whose npm package declares
Node 24+, and extracts its native Linux executable for the target architecture.
Only that executable and its licenses are copied into the Executor. The native
binary does not need Node.js or a task-time npm install.

The Executor installs Chromium, LibreOffice Impress, Noto CJK fonts,
`drawio2pptx==0.0.7`, `python-pptx==1.0.2`, `PyYAML==6.0.3`,
`Pillow==11.3.0`, and `python-docx==1.2.0`. Chromium is selected through
`AGENT_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium`. Existing PDF/OCR and
OpenTerminal document utilities remain available.

Data Charts pins `pandas==3.0.1`, `numpy==2.4.3`, `openpyxl==3.1.5`, and
`xlrd==2.0.1` in its requirements file. These dependencies are installed while
building the Executor, including the production runtime overlay.

The WeChat lockfile currently resolves `axios@1.20.0`, `dotenv@16.6.1`,
`form-data@4.0.6`, and `markdown-it@14.3.1`.

## Local Presentation Scope

PPT_Gen delivers an editable PPTD project and a PowerPoint file. Its local
converter supports editable text, shapes, tables, images, gradients, notes,
links, and element entrance animations. A project archive includes referenced
pages and media. The existing Draw.io conversion path remains available.
The actual PPTX is rendered through LibreOffice and Poppler for inspection;
obtaining new media may require network access, but generation does not.

The bundle does not provide lossless PPTD round-tripping or an embedded graphical
editor. Unsupported PPTD features fail explicitly; raster charts remain raster
images. See [the local exporter scope](ppt-gen/reference/local-export.md)
and [the runnable product example](ppt-gen/examples/product-brief/README.md).
The guide requires checking rendered slides and preserving editable sources.

The local functional fixture checks multiple slides, editable bilingual text,
speaker notes, wrapping, transitions, and preservation of existing output.
LibreOffice rendering does not establish identical playback in every version
of PowerPoint, WPS, or Keynote.
