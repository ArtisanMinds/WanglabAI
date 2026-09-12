# Agent Note: Work orchestration and Market drafts

Status: implemented

English | [中文](2026-09-09-work-orchestration-and-market-drafts.zh.md)

## Problem

Manual orchestration switches made Work difficult to distinguish from Chat. Market examples depended on the current conversation mode and could target an existing draft. Commands duplicated actions already owned by the context meter and Extensions.

## Decision

Work exposes Ask Question, subagents, messaging, workflows, and background jobs as required native tools. The model chooses whether they help the task; the persona does not require delegation. Required tools remain available when a saved selection omits them, while optional selections survive resume within the active preset's capabilities. Chat retains ordinary file, Shell, Fetch, and document tools, with manual Search and no specialized Skills. This supersedes mode defaults and built-in tool-selection precedence in the [preset decision](2026-09-08-preset-default-tools.md); its permission and Skill-loading rules remain in force.

A Market entry opens the Skill's purpose, inputs, deliverables, and examples. Clicking an example starts an unsent Work draft in the selected folder and inserts the command and editable text only after the resident conversation reaches that draft. The prior conversation, draft, and attachments remain stored. Navigation and failed preparation cannot insert text into a different session. Skill instructions load only after submission. The preset chip follows the host-confirmed Work selection when no local choice is pending; synchronizing the label sends no second preset mutation.

Extensions lists Goal followed by Market in Work, and a manual Search switch followed by Market in Chat. Chat reads the tool selection only when its menu is opened. Starting an ongoing Goal requires an explicit user request. Market's read-only mode comparison lists basic PDF and Word reading/editing, spreadsheet processing, Workspace files, and Terminal as built in; Fetch precedes Search with distinct icons, and the manual ongoing Goal is last.

The embedding has no Commands launcher or suggestion group. Goal inserts its native command from Extensions. The context meter offers Compact with an explicit confirmation and disables it during generation. Exact typed commands still dispatch through the existing command service, whose directory loads on demand. The composer can expand in place without replacing its draft or attachments. The default 256,000-token window warns at 200,000 and becomes critical at 220,000; smaller windows reduce those display thresholds proportionally. The host owns the actual model-specific compaction threshold.

Composer controls retain WanglabAI 0.5.10's corner icons, expanded newline hint, and 300ms easing. CSS constrains the expanded input to the viewport without recreating the textarea or measuring ordinary keystrokes. The OpenWebUI preference bridge publishes theme, text scale, and Ctrl+Enter together; the conversation plugin projects the send preference through its existing hook binding. Ctrl+Enter as the primary send shortcut uses the normal delivery mode, while Shift+Enter and mobile Enter insert newlines. IME confirmation does not send.

## Alternatives considered

- **Keep orchestration manual:** declined because Work exposes available capabilities for model-directed use; availability does not force execution or bypass permission checks.
- **Insert Market examples into the active chat:** declined because the selected folder and Work mode must define a fresh task, while old text and attachments remain available.
- **Remove command execution:** declined because Goal, Compact, and explicit invocations use the existing logged command lifecycle. Only duplicate discovery UI is removed.

## Consequences

Work exposes more tool schemas than Chat, and the model decides which to call. Execution permissions remain per session, and preparing an example makes no provider request. Focused preset and composer checks cover required-tool restoration, Chat search selection, confirmation, and externally committed mode changes; candidate browser verification covers the host draft handoff and responsive Market display. Upstream search availability remains a provider property.
