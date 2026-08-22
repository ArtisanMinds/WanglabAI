# Agent Note: Route-Bound Native Web Search

Status: implemented

English | [中文](2026-08-22-route-bound-native-web-search.zh.md)

## Problem

`ctx.web` previously selected one process-global search provider. WangH's hot shared DSH workers can execute unrelated users and models concurrently, so changing a shared search settings section per run could send one conversation's query through another conversation's protocol/model. The shipped provider also treated Responses, Messages, and errors as DeepSeek-specific. A GPT or Claude response could therefore reach a DeepSeek parser and fail with a misleading `no valid web_search_results document` message. Gemini had no native search relay.

## Decision

`dsh-tool-web` captures the latest immutable `request/header` provider/model route once at tool execution entry and attaches the same frozen route to every query in the call. `ctx.web` first resolves providers whose `supportsRoute()` claims that exact route. The configured `searchProvider` is a neutral fallback only when no route-aware provider claims it or the claimant returns `WEB_SEARCH_ROUTE_UNSUPPORTED`.

The WangH hosted provider claims only `wanglab-run-*` routes. It resolves the operation-scoped signed credential and validates the family/protocol/model claims against the authorized model. When `search_uses_run_model` is true, the claims must also equal the captured conversation route; otherwise they identify the administrator-selected search model for a route without native hosted search. It then emits exactly one protocol-native request:

- DeepSeek Messages: `web_search_20260209` and `web_search_tool_result`/citations.
- Claude Messages: `web_search_20260318` and `web_search_tool_result`/citations.
- OpenAI/xAI Responses: `web_search`, completed call proof, and URL annotations/action sources; no custom JSON document and no forced reasoning effort.
- Gemini: `googleSearch`, `generateContent`, and grounding chunks/supports.

Chat Completions and unknown protocols retain their exact route. When WangH configures an administrator search model, its separate family/protocol/model identity is signed into the same operation credential and used only for the search call. Without that route, the hosted provider declines before network dispatch and the base bundle can use Exa as its explicit neutral fallback. Missing fallback credentials produce a structured availability error; they never cause a silent DeepSeek request. The direct DeepSeek provider claims only `deepseek` and `deepseek-official` routes.

WangH relays Gemini hosted search at `/relay/runs/{runId}/v1beta/models/{model}:generateContent`. All three native routes share the existing signed-run authorization, managed-model access, nonnegative-credit admission, provider connection resolution, and usage billing boundary. Search routing is token data and never mutates a shared DSH settings namespace.

## Alternatives considered

**Rewrite every provider into one OpenAI-compatible search payload.** This discards provider-native tool semantics, citations, grounding, and cache behavior, and recreates adapters DSH/pi-ai already own.

**Keep one administrator-selected DeepSeek search model for every conversation.** This avoids protocol work but violates exact-model behavior, creates misleading errors, and sends non-DeepSeek traffic through DeepSeek-specific parsing.

**Read the current model selection separately for each query.** A multi-query call could split across models during a selector change. One captured route makes the whole tool call one operation.

## Consequences

Concurrent users and model switches cannot bleed search routes. Hosted errors name the actual protocol/model rather than DeepSeek. Responses no longer fail merely because a gateway omitted a custom schema document, and Gemini uses its own grounding response. Chat-only routes require a configured neutral provider if they need search.

The hosted provider currently lives in the DeepSeek search package because that shipped plugin already owns the run-scoped credential integration; its public provider id and diagnostics are vendor-neutral. A later package move is mechanical and does not change the service contract.

## Testing

Contract tests pin route capture, frozen multi-query identity, route-aware selection, concurrent Responses/Messages/Gemini isolation, neutral fallback, and DeepSeek exclusion. Provider tests pin all three native request shapes, protocol-specific source parsing, exact model validation, no hardcoded Responses reasoning effort, and pre-dispatch decline. Backend tests pin signed Gemini route selection and byte-preserving `googleSearch` relay.
