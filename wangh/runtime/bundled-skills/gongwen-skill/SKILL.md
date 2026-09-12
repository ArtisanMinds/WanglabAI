---
name: gongwen-skill
disable-model-invocation: true
user-invocable: true
description: Draft and revise Chinese official documents, notices, requests, meeting minutes, and speeches from supplied facts. Apply document-specific rules and produce an editable Word document with a reviewable source draft.
---

# Official Documents

Use this workflow when the user invokes `/gongwen-skill`. Reply in the user's language; write the document in the requested language. Resources are read-only under `/opt/wangh/bundled-skills/gongwen-skill`. Keep source drafts, revised copies, and finished documents in the current session workspace.

## Read the Material

Identify the document type, issuing unit, recipients, purpose, and supplied evidence. Read attachments with the installed PDF and Word tools. Ask only for missing facts that block the requested document; leave other unconfirmed names, dates, amounts, or policy references visibly pending. Do not invent official approvals or issue numbers.

Read the matching rules from `rules/official/` and the relevant style from `reference/style-prompts.md`. Read only the resources needed for this task. These are writing and formatting references; all drafting and source verification use the current model and the registered search, fetch, and document tools. No separate LLM configuration, service, package installation, or global user directory is needed.

| Task | Rule file | Main content |
| --- | --- | --- |
| Notice | `notice.yaml` | Purpose, action, time, place, participants, contact |
| Request for approval | `request.yaml` | One requested decision, grounds, evidence, proposed action |
| Report | `report.yaml` | Main outcome, facts, progress, problems, next steps |
| Meeting minutes | `minutes.yaml` | Meeting facts, confirmed decisions, owners, deadlines |
| Official correspondence | `letter.yaml` | Context, request or response, agreed next action |
| Work plan | `work_plan.yaml` | Goal, scope, milestones, responsibilities, resources |
| Speech | `speech.yaml` | Audience, occasion, main argument, concrete commitments |

The directory contains further types when requested, including decisions, regulations, announcements, and technical proposals.

## Draft or Revise

Lead with the concrete purpose and structure the document for its readers. Preserve supplied measurements, names, dates, quotations, and policy references. Distinguish proposals from confirmed decisions. Avoid repetitive slogans and unsupported claims of compliance.

For an existing Word document, inspect its paragraphs, tables, and styles before editing. Retain the source and save a new revision. Preserve the user's house template when provided. Make substantive changes reviewable with Word revisions or a concise before-and-after record. Do not reconstruct a complex supplied template through the Markdown renderer.

For a new document, write a Markdown draft using one `#` document title, numbered section headings, complete paragraphs, and tables where useful. Read the example below for front matter. The local renderer reuses upstream Chinese type, headings, spacing, and table formatting; it does not verify facts or certify a final official issue.

## Generate Word

The Executor already provides Python, `python-docx`, Pydantic, and PyYAML. Run the bundled renderer in the current working directory:

```bash
python3 /opt/wangh/bundled-skills/gongwen-skill/scripts/render_docx.py \
  draft.md --type notice --output notice.docx
```

Front matter accepts `doc_type`, `recipients`, `signer`, `date`, and `author`. Use YAML arrays for multiple recipients. `--type` overrides the document type. The renderer creates a new output file; replacing an existing output requires `--overwrite`.

Use the supplied house template when exact institutional layout is required. The inherited rule set contains institution-specific margins. Font family names are retained in Word; PDF rendering depends on fonts installed in the Executor. Inspect the resulting document with the existing preview tools and report missing required fonts instead of claiming a verified print layout.

## Deliver

Check that the Word file opens, headings and tables are readable, and supplied facts remain intact. Return links to the editable Word file and source draft. For revisions, include the change record. Provide a PDF only when requested, using the existing document conversion tools. Put unresolved facts in the handoff rather than adding them to the formal body as if confirmed.

See `examples/meeting-notice.md` for a runnable input. Copyright and upstream provenance are in `LICENSE` and `README.md`.
