---
name: word
description: Read, create, and edit Microsoft Word DOCX documents in the workspace.
whenToUse: Use for DOCX extraction, structured document authoring, or editing an existing Word file.
---

Work only with files inside the current workspace.

- Use `python-docx` for document creation and edits so headings, lists, tables, and links remain structured.
- For read-only inspection, extract paragraphs, tables, headers, and footers instead of treating the DOCX as plain text.
- Preserve existing styles unless the user explicitly asks for a redesign.
- Write outputs to a new file unless the user explicitly asks to replace the source.
- Reopen the generated DOCX and verify its text and section structure before reporting completion.
