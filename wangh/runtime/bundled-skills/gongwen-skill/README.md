# Official Documents

`/gongwen-skill` is a Work workflow named **Official documents** in English and **公文写作** in Chinese. Market examples create a Work draft in the current folder; sending the command loads the instructions. Chat does not expose these workflows.

## Source

Reuses [linhut/gongwen-skill](https://github.com/linhut/gongwen-skill), version 2.15.0, commit `6a41282aa5ae3ed3bbc55ad9adc33bcff80c7353`, from `subproject/skill/gongwen-skill`. Copyright (c) 2026 Jose AI, https://www.linhut.cn. The original MIT license is included. [UPSTREAM.json](UPSTREAM.json) records the imported files and preserved local adaptations.

The bundle contains all 25 document-type rule files, the common rule file, writing-style references, document models, Markdown conversion, Chinese font helpers, and Word rendering. The local entry point uses the application's existing model and document tools. Upstream LLM discovery, standalone plugin settings, update commands, global data directories, and automatic temporary-directory cleanup are not installed.

The bundled renderer retains source text containing reference notices and uses the supplied document author instead of attributing the user's output to the library author. It adds no unsolicited footer. Sources retain their upstream attribution. Font names and institution-specific layout values are inherited from the rule set; this is not a certification of official format compliance. No bundled proprietary font is installed.

## Local Use

```bash
python3 scripts/render_docx.py examples/meeting-notice.md --output meeting-notice.docx
```

The renderer uses `python-docx`, Pydantic, and PyYAML already installed in the Executor. It preserves the input and refuses to replace an output unless `--overwrite` is supplied. Existing Word templates and tracked revisions use the shared document tools; this Markdown renderer is for new documents.
