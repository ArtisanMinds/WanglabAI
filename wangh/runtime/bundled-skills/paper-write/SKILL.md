---
name: paper-write
disable-model-invocation: true
user-invocable: true
description: Review thesis outlines, develop methods and literature chapters, revise academic prose, verify references, translate, and extract presentation material. Adapt to the discipline and preserve the user's evidence, argument, terminology, and data.
---

# Academic Writing

Use this workflow when the user invokes `/paper-write`. Reply in the user's language. Read-only references live at `/opt/wangh/bundled-skills/paper-write`; generated drafts and reference records belong in the current session workspace.

## Establish the Task

Read the supplied paper, outline, draft, and data relevant to the request. Identify the research question, discipline, target section, audience, and required citation style. Infer routine choices from the material. Ask only for information necessary to proceed; a missing full thesis is not a reason to block a focused paragraph revision.

Read only the reference for the current task. Its formatting examples guide the work; the user's requested format and actual evidence take precedence.

| Task | Reference |
| --- | --- |
| Science outline review | [outline-review-science.md](reference/outline-review-science.md) |
| Humanities outline review | [outline-review-liberal.md](reference/outline-review-liberal.md) |
| General chapter organization | [structure-imitate-general.md](reference/structure-imitate-general.md) |
| Science introduction, abstract, experiments | [introduction](reference/structure-imitate-science-introduction.md), [abstract](reference/structure-imitate-science-abstract.md), [experiments](reference/structure-imitate-science-experiment.md) |
| Humanities introduction and abstract | [introduction](reference/structure-imitate-liberal-introduction.md), [abstract](reference/structure-imitate-liberal-abstract.md) |
| Literature review and theory | [structure-imitate-liberal-literature-review.md](reference/structure-imitate-liberal-literature-review.md) |
| Cases, fieldwork, and recommendations | [cases](reference/structure-imitate-liberal-case-analysis.md), [recommendations](reference/structure-imitate-liberal-policy.md) |
| Academic revision | [general](reference/polish.md), [experiments](reference/polish-science-experiment.md), [humanities](reference/polish-liberal.md) |
| References and synthesis | [references](reference/references.md), [merge](reference/merge.md) |
| Shortening and expansion | [abbreviate](reference/abbreviate.md), [expand](reference/expand.md) |
| Translation | [Chinese to English](reference/zh-to-en.md), [English to Chinese](reference/en-to-zh.md) |
| Faithful PDF translation and bilingual reading | [PDF reading translation](reference/pdf-reading-translation.md) |
| Structure and format checks | [check-issues-and-format.md](reference/check-issues-and-format.md) |
| Presentation material | [extract-structured.md](reference/extract-structured.md) |

## Develop the Argument

For an outline, check how the research question connects to methods, evidence, and conclusions. Identify missing dependencies, repeated chapters, and scope mismatches. Return specific observations and a revised outline.

For a chapter, borrow a reference's organization and rhetorical purpose while writing from the user's research and sources. Keep the user's method, dataset, parameters, results, quotations, and contributions identifiable. Do not transfer a reference paper's claims or results into the user's study.

For a literature review, compare viewpoints, methods, evidence, and limitations. Synthesize related work around the research question instead of producing an author-by-author list.

For revision, improve precision, sentence flow, paragraph transitions, and consistency. Remove repetitive filler and unsupported claims. Preserve substantive content and quantitative detail; flag contradictions for review. A natural academic voice is an editorial goal, not a promise about AI detector scores.

## Verify Sources and Claims

Use supplied references first. When research is needed, use the selected model's registered search and fetch tools. Verify titles, authors, dates, identifiers, and accessible source links before adding references. Honor the requested citation style, including BibTeX or GB/T 7714. Mark unresolved fields instead of inventing them.

Separate reported results, cited evidence, interpretation, and proposed future work. Missing data is a gap to label, not a number to fill. Retain uncertainty and study limitations. Numerical changes, omitted material, and altered claims must be explicit.

## Deliver

Return the requested text first, followed by concise substantive revision notes when useful. Use Markdown, plain text, LaTeX, or Word according to the user's request; do not impose a blanket ban on Markdown. A requested Word document is an actual DOCX created with the installed document tools.

For file-based tasks, save a new draft in the current workspace and link it. Preserve the original. Check citations, heading levels, figure and equation references, terminology, and quantitative statements in the revised material.

For presentation extraction, provide structured content with page or figure references. Do not start another Skill or create slides unless the user also requested them.
