---
name: md-report-summary
disable-model-invocation: true
user-invocable: true
description: Create Markdown weekly reports, progress updates, retrospectives, and introductions from notes, drafts, and verified sources. Preserve supplied tables, figures, measurements, and image links while making outcomes and next steps clear.
---

# Reports and Summaries

Use this workflow when the user invokes `/md-report-summary`. Write in the user's language and keep files in the current session workspace. The read-only resource directory is `/opt/wangh/bundled-skills/md-report-summary`; resolve the templates below from that directory.

## Choose the Document

Identify the reporting period, audience, topic, and available material from the request and attachments. Ask only for missing information that prevents useful work. Use the optional question tool when enabled, or a concise normal reply otherwise.

| Task | Structure |
| --- | --- |
| Weekly report | Accomplishments, plans, blockers, organized by project |
| Team progress report | Completed work, work in progress, next steps, issues |
| Work update | Main conclusion, progress against goals, results, coordination needs |
| Retrospective | Goals versus results, evidence, contributing causes, corrective actions |
| Introduction | Purpose, audience, current capabilities, evidence, relevant use cases |

Read the relevant section of [the upstream templates](reference/templates.md). For a weekly report, default to the results-oriented APB structure; use 3P when the user requests a progress-oriented team update. Do not make a separate selection question when the request already supplies enough direction.

## Work from Evidence

- Read supplied drafts and files before writing. Preserve all data, tables, quotations, diagrams, image paths, and links unless the user requests a shorter version. Reorganize prose without silently removing evidence.
- With no draft, assemble the document from supplied notes and records. Search the web for needed external context through the registered `web_search` tool, and read relevant pages through `web_fetch`.
- Public search results can support background or industry developments; they cannot establish the user's private accomplishments, hours, ownership, results, or deadlines. Mark those gaps or request the missing facts.
- Keep search citations and distinguish external context from reported work. If the selected provider cannot search, use supplied material and state the unresolved source gap.

## Write the Report

Lead with the conclusion the reader needs. For each work item, connect the action to its observed outcome or current state. Retain exact measurements and units. Group related work by project; use tables when they make comparison easier.

Describe issues using the observed symptom, evidence for the cause, affected scope, and next action. Do not present an untested cause as established. Plans name a concrete output and supplied owner or date; missing assignments remain unassigned rather than invented.

Use clear headings, short paragraphs, consistent terminology, and restrained emphasis. Avoid decorative status symbols, boilerplate praise, and unsupported numerical improvements. Adapt templates to the actual material instead of filling every placeholder.

## Deliver

Write the complete Markdown document to a new workspace file and return its file link. Include only material open questions after the document. Check that preserved image paths and file references still point to their original resources. Never replace the user's source draft without an explicit request.
