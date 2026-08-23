# @deepseek-ai/dsh-web-search-deepseek

English | [中文](README.zh.md)

Search providers for the harness [web capability seam](../web/README.md) (`ctx.web`). The package keeps the direct [DeepSeek](https://deepseek.com) provider and registers a route-bound WangH hosted provider for Claude Messages, OpenAI/xAI Responses, and Gemini. DeepSeek conversations keep their official Chat Completions adapter; because that route has no hosted-search document, it declines to the configured provider-neutral fallback instead of borrowing Claude's protocol.

The hosted provider accepts only `wanglab-run-*` routes and validates the signed family, protocol, and model against the immutable tool request before dispatch. A supported conversation model therefore uses its own native hosted-search tool. An unsupported Chat Completions route returns `WEB_SEARCH_ROUTE_UNSUPPORTED` to `ctx.web`, which selects the configured neutral provider. No request crosses from one model protocol into another parser.

This is an **implementation** package: it registers one provider into `ctx.web`, resolves its credential for each search through the optional `ctx.credentials` seam, records the auxiliary request in the initiating Agent session when one exists, and does not register a model-facing tool. Like `@deepseek-ai/dsh-llm-deepseek`, it is a function/namespace plugin (`inject: ['web']`). Both wire formats are provider-private details and do not make this provider depend on `ctx.llm`.

## How it differs from a dedicated search endpoint

Exa and Perplexity expose dedicated search endpoints; DeepSeek does not. This provider issues a full model call carrying the `web_search` server tool, so one search costs a complete model turn in latency and tokens. Anthropic Messages returns `web_search_tool_result` blocks directly. OpenAI Responses must contain a completed `web_search_call`, then return sources through a strict `web_search_results` JSON schema; the provider parses JSON and never scrapes URLs out of prose.

**Proof and fallback**: hosted Messages requires a `web_search_tool_result` block, Responses requires a completed `web_search_call`, and Gemini requires grounding metadata. A valid response without that native-search proof declines the route with `WEB_SEARCH_ROUTE_UNSUPPORTED`, allowing `@deepseek-ai/dsh-web` to use the configured provider-neutral fallback. HTTP, credential, timeout, malformed-document, and other real provider failures remain hard errors.

It reuses the `DEEPSEEK_API_KEY` credential reference (no new secret) but **not** `$DEEPSEEK_BASE_URL`: the search endpoint is the Anthropic-compatible base (`https://api.deepseek.com/anthropic/v1`), distinct from the chat-completions base (`https://api.deepseek.com`) the LLM adapter uses. A mounted credentials service is authoritative; without one, the provider falls back to the launching process environment. The reference is resolved for each search, so a key stored or rotated by the Web Models page reaches the next call without a restart.

## Config

| Key | Default | Meaning |
|---|---|---|
| `apiKey` | omitted | Literal DeepSeek API key. Prefer `apiKeyEnv` so no secret enters configuration; a non-empty literal wins. |
| `apiKeyEnv` | `DEEPSEEK_API_KEY` | Credential reference resolved for each search through `ctx.credentials`, or from the process environment when that seam is absent. A missing value fails the call as `WEB_PROVIDER_CREDENTIAL_MISSING`. |
| `baseURL` | `https://api.deepseek.com/anthropic/v1` | Endpoint base; the selected protocol appends `/messages` or `/responses`. Falls back to `$DEEPSEEK_SEARCH_BASE_URL` from any environment layer. An unparseable value makes the provider unavailable. |
| `protocol` | `anthropic-messages` | Provider wire format: `anthropic-messages` or `openai-responses`. |
| `model` | `deepseek-v4-flash` | Provider model name. |
| `apiVersion` | `2023-06-01` | `anthropic-version` header value. |
| `maxTokens` | `4096` | Positive-integer upper bound on generated tokens for the auxiliary request. |
| `maxUses` | `5` | Positive-integer maximum native search calls per auxiliary request. |

```yaml
- id: web-search-deepseek
  name: '@deepseek-ai/dsh-web-search-deepseek'
  config:
    apiKeyEnv: DEEPSEEK_API_KEY
    baseURL: https://gateway.internal/anthropic/v1
```

The entry above is the base layer of the `web-search-deepseek` Settings section: a user layer over it reaches the NEXT search, because the provider projects the section per call rather than capturing it at registration. The seam's provider selection therefore never flickers when an endpoint or model changes. `apiKey` carries `role('secret')`, so it never rides a `describe()` response in any layer — a configuration surface learns only whether the credentials domain holds a value for the reference `apiKeyEnv` names, never whether a layer carries a literal key.

## Mapping

The route-bound hosted provider parses each protocol's native evidence: Messages result blocks and citations, Responses completed search calls plus URL annotations or action sources, and Gemini grounding chunks and supports. It does not require a custom Responses JSON document and does not force a reasoning effort. User-visible errors identify the actual protocol and model or say `Hosted search`; they never relabel a Claude, GPT, or Gemini failure as DeepSeek.

DeepSeek returns no provider-generated answer content this provider trusts as `content`, so `content` is omitted. Messages maps `web_search_result` items and URL-keyed citation excerpts. Responses maps only the strict JSON document emitted after a completed search call. Both paths validate HTTP(S) URLs and deduplicate by URL; empty optional strings remain absent.

Results are deduplicated by URL because one request may surface the same page across searches. DeepSeek exposes `maxUses`, not a result-count knob, so the seam enforces `maxResults` by truncating `sources[]` and setting `truncated`.

Provider failures become `WEB_PROVIDER_ERROR`; caller cancellation becomes `WEB_ABORTED`. HTTP redirects are rejected before the `Location` target is contacted and surface as `WEB_PROVIDER_ERROR`.

## Request logging

Immediately before dispatch, direct DeepSeek search appends `web/deepseek-search-llm-request`; route-bound hosted search appends `web/hosted-search-request`. Each event contains the exact secret-free endpoint and body, and the hosted event also names the actual protocol and model. Headers and credentials are excluded. Credential failures and cancellations before dispatch create no event, while later HTTP or response failures leave the attempted request durable.

## Model Experience

### Auxiliary DeepSeek search request

#### What the model sees

Messages sends `Perform a web search for the query: <query>` and one native `web_search` definition. Responses sends the query, one native search definition, and a strict source schema. Neither auxiliary request enters the conversation model's context.

#### Token effect

Separate provider input and output tokens are incurred for each search; `maxTokens` caps generated output and `maxUses` caps native search uses.

#### KV Cache effect

Independent of the conversation request cache. The auxiliary instruction and native tool definition can form a stable prefix, but each changed query or model route prevents reuse from its first difference.

### Conversation tool result, indirectly

#### What the model sees

Through [`dsh-tool-web`](../tool-web/README.md), the conversation model sees deduplicated URLs, titles, dates, and snippets from verified structured results; provider prose is not trusted as an answer. Missing credentials, cancellation, transport failures, absent native-search proof, invalid result JSON, invalid URLs, and HTTP errors all remain explicit provider errors. The consumer owns the error wrapper.

#### Token effect

Zero direct conversation tokens from registration. Result tokens scale with returned sources and snippets, then the seam enforces the requested source bound.

#### KV Cache effect

Append-only; newly visible content follows the reusable request prefix and does not invalidate existing KV-cache entries.

## Known Limitations and Deferred Work

- **One search costs a full model turn** — latency plus generated tokens, with up to `maxUses` server-side searches; DeepSeek exposes no dedicated retrieval endpoint.
- **Responses sources are model-emitted structured data** — the provider requires a completed native search and strict JSON validation, but gateways that omit native result blocks cannot provide the stronger Messages provenance for each individual source.
- **Dynamic credential availability resolves inside the operation** — the synchronous `available()` contract can establish that a resolver exists but cannot query an asynchronous credential store. A selected keyless provider therefore fails the search with `WEB_PROVIDER_CREDENTIAL_MISSING`; the stable `web_search` schema remains registered. Caller cancellation races this preflight locally, but cannot force an arbitrary credential backend itself to stop work.
- **Over-returned sources still cost tokens** — with no result-count knob on the wire, `maxResults` is enforced only post-hoc by seam truncation.
- **Uncited results carry no `snippet`** — a source gains one only when a `text` block citation (`cited_text`) matches its URL.
