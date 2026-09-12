# Agent Note: Native media and localized tools

Status: implemented

English | [中文](2026-09-11-native-media-and-localized-tools.zh.md)

## Problem

OpenWebUI stores image replies behind an authenticated relative file URL. A renderer limited to external images hides those replies. Tool titles and result notices also need to follow the active interface language without changing durable tool data.

## Decision

The [Markdown renderer](../../../../packages/client/ui-primitives/README.md) accepts the native file-content route as its sole relative-URL exception. Its owner supplies localized media labels and a preview callback. The embedded conversation asks its same-origin parent to open the existing OpenWebUI image viewer, which owns zoom and download behavior. Image elements keep their identity during language and stream updates.

The [tool presentation package](../../../../packages/client/ui-tool/README.md) translates known tool labels at render time. Input, output, inspection, empty searches, and truncation notices use that same locale. Provider result text, source URLs, tool names, and logged arguments remain unchanged. Compaction uses the shared inward-collapse glyph, including its existing disclosure and confirmation actions.

The model-directory contribution uses the context supplied by its Session binding. It does not resolve that scope again while SessionRuntime is constructing it, preventing recursive binding during cold startup.

The WangH deployment disables the local attachment and spill providers and inserts the WebUI attachment and Executor spill providers. A Cordis patch's `name` constrains the matched entry; it cannot replace the provider. Historical attachment references resolve through the authenticated WebUI file service, and long tool output uses the initiating user's Executor filesystem.

## Alternatives considered

An independent drawing transcript duplicates the composer, history, media, and stop lifecycles. The existing conversation and image viewer own these operations. Translating stored tool results would change replayed evidence, so only presentation labels are localized.

## Verification

Focused Markdown tests cover native authenticated file routes and preview/download callbacks. Tool tests cover language changes with a row already expanded and localized web-result notices. Candidate browser checks cover the parent viewer and desktop/mobile layout.

## Consequences

The shared renderer can display stored OpenWebUI images without permitting arbitrary relative URLs or introducing another media store. Localization changes no provider request, billing receipt, model context, or KV cache.
