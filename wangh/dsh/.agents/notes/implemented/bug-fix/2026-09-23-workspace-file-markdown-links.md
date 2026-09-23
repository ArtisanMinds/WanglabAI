# Agent Note: Workspace file links across conversation turns

Status: implemented

English | [中文](2026-09-23-workspace-file-markdown-links.zh.md)

## Problem

A reply can link to a file created in an earlier turn or by a shell command without file-mutation metadata. The current-turn produced-file resolver cannot recognize those destinations, and the network URL allowlist unwraps them into plain text.

## Decision

Settled direct and reference Markdown links use the view's existing scoped file opener. The [path parser](../../../../packages/client/ui-primitives/src/markdown/file-link.ts) is reused from the local upstream DeepSeek Harness checkout; the adapter accepts an absolute `sandbox:/` prefix by stripping only that prefix. It never guesses or rewrites a workspace root. Authenticated attachment links keep their preview and download routes. File links retain the existing file glyph and button styling.

Explicit links do not require mutation metadata. Inline-code file mentions retain their existing known-file resolver. Streaming destinations remain inert until settlement, and replaced view callbacks replace their handlers. Rendering performs no file reads, directory enumeration, or conversation-history scans.

## Alternatives considered

Scanning earlier turns for every link would add work to history rendering and still miss shell-created files. Allowing raw local URLs to navigate the browser would bypass the application's preview surface. Changing the model's recorded text would change durable conversation content for a presentation defect.

## Consequences

File existence and access remain the scoped workspace service's responsibility; a deleted or fabricated path can still fail when opened. Encoded names, reference links, unsupported schemes, streaming settlement, and callback replacement have component coverage. A real browser loads an existing file from a later turn with no mutation event, while HTTP links keep their original behavior.
