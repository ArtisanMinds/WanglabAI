# Agent Note: Provider-Neutral WangH Search

Status: implemented

English | [中文](2026-08-23-provider-neutral-wangh-search.zh.md)

## Problem

WangH runs unrelated users and conversation models on shared hot DSH workers. Issuing a second model request for every `web_search` tied search correctness to the selected model's hosted-tool support, protocol response fields, provider billing, and gateway behavior. A missing hosted result block produced protocol-specific errors even though the conversation adapter and ordinary DSH function-tool call were valid. The auxiliary turn also added model latency and changed cache behavior without contributing to the conversation model's own request prefix.

## Decision

The search-provider decision is superseded by [Run Model Admission and Native Search](2026-09-07-run-model-admission-and-native-search.md). This note retains the rationale for adjacent Anthropic user-role normalization and embedded catalog invalidation.

WangH exposes DSH's ordinary `web_search` function tool to every supported conversation adapter. Each adapter serializes that function schema through its native Chat Completions, Responses, Anthropic Messages, or Gemini request format. Tool execution always selects one explicitly configured provider-neutral MCP retrieval plugin. No conversation protocol starts an auxiliary model turn, and DeepSeek Chat Completions never borrows the Claude Messages parser.

Before Anthropic Messages serialization, the adapter materializes adjacent human-role messages as one protocol turn. DSH keeps the human prompt and request-time runtime context as separate durable messages, but the Messages protocol defines consecutive messages with the same role as one turn. Explicit normalization preserves both inputs on compatible gateways that otherwise retain only the final message; it does not rewrite another protocol's history.

The deployment plugin calls the Exa MCP search operation with one 25-second deadline, bounds the response body, accepts JSON-RPC or SSE envelopes, and maps labelled result records to DSH `WebSearchSource` values. A connection-level `fetch` failure may be retried up to three total attempts with bounded exponential backoff inside that same deadline. HTTP rejection, response parsing failure, and caller cancellation are not retried. DSH's web consumer retains query validation, cancellation, result limits, logging, and model-facing rendering. The neutral endpoint needs no conversation credential, so each run writes only the credential for its selected model route.

DeepSeek conversation routing follows DSH's installed DeepSeek catalog adapter and uses `openai-completions`. A legacy New API connection may expose Chat Completions and Anthropic Messages at one base URL; its connection-level Messages label does not replace the explicit DeepSeek model adapter. The DSH DeepSeek search package remains available for standalone profiles, but WangH disables it and names `wanglab-mcp` as the sole search provider.

## Alternatives considered

**Use each conversation model's hosted search.** Native hosted tools can preserve provider-specific citations, but support and result evidence differ across gateways and models. They also require an auxiliary model turn, change billing and cache behavior, and exceeded the web tool's time budget in the observed gateway. WangH keeps provider protocols at the model adapter and uses neutral retrieval for the tool implementation.

**Use one administrator-selected search model for all conversations.** This centralizes parsing but still pays for and waits on another model turn, makes search availability depend on that model, and sends every query through an unrelated model protocol.

**Use only DeepSeek's official search provider.** The provider is valid for its dedicated DeepSeek endpoint, but applying its Messages parser to GPT, Claude, Gemini, or generic Chat Completions results is incorrect. It remains an opt-in DSH provider rather than WangH's universal executor.

## Consequences

Search errors no longer cross model protocols. Every model receives the same stable tool schema through its native DSH request, while the search operation has one response parser, one timeout policy, and no second model request. This also keeps the conversation request prefix stable for provider caching.

Anthropic-compatible gateways receive the complete human task and runtime context in one user turn. The durable session still retains their separate ownership and provenance, while GPT, DeepSeek, and Gemini request histories remain unchanged.

WangH depends on the configured MCP retrieval service and its labelled result format. Transient request-transport failures receive at most three attempts without extending the 25-second deadline. An exhausted provider failure becomes `WEB_PROVIDER_ERROR`, the deadline becomes `WEB_SEARCH_TIMEOUT`, and caller cancellation remains `WEB_ABORTED`; none retries through an unrelated model.

Shared workers still add and remove run-scoped model routes. WangH's embedded model directory ignores those global settings and adapter broadcasts, because another run's topology cannot alter the current session's host-owned selection. Standalone DSH retains live invalidation, while embedded sessions refresh on reconnect and explicit directory loads. This prevents one user's prompt from putting every connected model selector into a loading state.

## Testing

Backend tests pin DeepSeek's Chat Completions protocol, neutral-only composition, and its authorized shared-gateway route. DSH tests pin native model/tool serialization, Anthropic-only adjacent-user normalization, neutral provider selection, timeout classification, bounded transport retries, and embedded directory invalidation. The deployment parser is checked against JSON-RPC/SSE fixtures and the configured MCP endpoint, and the candidate end-to-end search flow verifies citeable sources through the assembled runtime.
