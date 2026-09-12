# @deepseek-ai/dsh-web-search-deepseek

English | [中文](README.zh.md)

Search providers for the harness [web capability seam](../web/README.md) (`ctx.web`). The package provides direct [DeepSeek](https://deepseek.com) search and WangH hosted search for Anthropic/DeepSeek Messages, OpenAI/xAI/DeepSeek Responses, Gemini, and Moonshot/Zhipu Chat Completions. DeepSeek Chat Completions uses the same run model through DeepSeek's native Messages search. Other Chat Completions routes have no common hosted-search operation.

The hosted provider accepts only `wanglab-run-*` routes and validates the signed family, protocol, and model against the immutable tool request before dispatch. WangH selects `model-hosted` explicitly and authorizes the exact administrator-configured run model. An unsupported route returns `WEB_SEARCH_ROUTE_UNSUPPORTED`; provider and format errors never select another model or neutral provider. Search and URL fetch remain separate capabilities.

This implementation package registers search providers into `ctx.web`, resolves credentials for each operation through the optional `ctx.credentials` service, records auxiliary requests in the initiating Agent session, and does not register a model-facing tool. The function plugin injects `web`; protocol serialization belongs to its providers.

## How it differs from a dedicated search endpoint

Hosted search sends an auxiliary model request with the current model's native server tool, so each search incurs model latency and tokens. Messages uses `web_search_20250305`, Responses uses `web_search` with required tool selection and action sources, and Gemini uses `googleSearch`. xAI Responses carries the search instruction in a system message within `input`; OpenAI Responses uses `instructions`. The standalone direct DeepSeek Responses provider additionally requests a strict `web_search_results` JSON document; WangH hosted Responses reads native citations and action sources directly.

Hosted Messages requires a successful `web_search_tool_result`, Responses a completed `web_search_call`, and Gemini a non-empty `webSearchQueries` entry or an HTTP(S) web source in `groundingChunks`. Empty grounding metadata, empty source lists, and non-web retrieval references do not prove that Gemini searched. Missing native evidence returns `WEB_SEARCH_ROUTE_UNSUPPORTED`; native failures remain `WEB_PROVIDER_ERROR`. A Responses token limit before search finishes reports the upstream reason; after a completed search it marks returned results truncated. HTTP, credential, timeout, and malformed-document failures also propagate without changing providers.

Hosted Messages resumes `pause_turn` by appending the complete returned `content` as an assistant message, preserving opaque signatures and native tool results. Every continuation uses the original model, endpoint, credential, request limits, and caller signal; the caller's deadline covers the entire search. Sources and answer text accumulate across responses. A pause without content, a server-tool error, or a failed continuation fails the search instead of returning partial results as success.

Moonshot uses the documented [`builtin_function` `$web_search`](https://platform.kimi.com/docs/guide/use-web-search) loop: assistant messages, including reasoning and tool calls, are retained intact and each tool's arguments are returned verbatim as its result. `maxUses` bounds calls across this loop. Zhipu uses its [Chat Completions `web_search` tool](https://docs.bigmodel.cn/cn/guide/tools/web-search) with the query and returned sources enabled, and maps the response's `web_search` entries. Responses that omit the expected native search evidence fail explicitly. Formula API endpoints are not used.

Standalone direct search uses `DEEPSEEK_API_KEY` and the search-specific base (`https://api.deepseek.com/anthropic/v1`), independently of `$DEEPSEEK_BASE_URL`. A mounted credentials service is authoritative; otherwise the process environment supplies that reference. WangH hosted search resolves the initiating run's credential and signed route through the same service; it does not require a new provider key.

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

The hosted provider parses Messages result blocks and citations, Responses completed search calls plus URL annotations or action sources, Gemini grounding chunks and supports, and Zhipu source entries. Kimi returns its final answer after the built-in search loop; source links appear when supplied as native URL annotations. Answer text excludes reasoning. The provider does not force a reasoning effort. Errors name the actual protocol/model or `Hosted search`.

The standalone direct DeepSeek provider omits generated answer `content`. Its Messages path maps `web_search_result` items and citation excerpts; its Responses path maps the validated source document. All providers validate HTTP(S) source URLs and deduplicate by URL; empty optional strings remain absent.

Results are deduplicated by URL because one request may surface the same page across searches. DeepSeek exposes `maxUses`, not a result-count knob, so the seam enforces `maxResults` by truncating `sources[]` and setting `truncated`.

Provider failures become `WEB_PROVIDER_ERROR`; caller cancellation becomes `WEB_ABORTED`. HTTP redirects are rejected before the `Location` target is contacted and surface as `WEB_PROVIDER_ERROR`.

## Request logging

Immediately before dispatch, direct DeepSeek search appends `web/deepseek-search-llm-request`; route-bound hosted search appends `web/hosted-search-request`, including each Messages or Kimi continuation. Each event contains the exact secret-free endpoint and body, and the hosted event also names the actual protocol and model. Headers and credentials are excluded. Credential failures and cancellations before dispatch create no event, while later HTTP or response failures leave the attempted request durable.

## Model Experience

### Auxiliary search request

#### What the model sees

Hosted requests send the search query and the current protocol's native search tool. Standalone direct DeepSeek sends `Perform a web search for the query: <query>`; its Responses variant adds a strict source schema. Auxiliary request messages remain outside conversation history.

#### Token effect

Separate provider input and output tokens are incurred for each search; `maxTokens` caps generated output and `maxUses` caps native search uses per auxiliary request. Messages continuations incur additional input and output tokens.

#### KV Cache effect

Independent of the conversation request cache. The auxiliary instruction and native tool definition can form a stable prefix, but each changed query or model route prevents reuse from its first difference.

### Conversation tool result, indirectly

#### What the model sees

Through [`dsh-tool-web`](../tool-web/README.md), the conversation model sees deduplicated sources and any hosted answer text. Missing credentials, cancellation, transport failures, absent native-search proof, invalid result JSON, invalid URLs, and HTTP errors remain explicit failures. The consumer owns the error wrapper.

#### Token effect

Zero direct conversation tokens from registration. Result tokens scale with returned sources and snippets, then the seam enforces the requested source bound.

#### KV Cache effect

Append-only; newly visible content follows the reusable request prefix and does not invalidate existing KV-cache entries.

## Known Limitations and Deferred Work

- **Search consumes auxiliary model requests**: `maxUses` caps Messages search calls per request; Responses and Gemini follow their native tool execution. Upstream availability and billing still apply.
- **Ordinary Chat Completions has no common native search tool**: only Moonshot and Zhipu's documented extensions are accepted. OpenAI search-preview models and Moonshot Formula API are not implemented. Gateways must preserve the native extension and returned search evidence; a function called `web_search` alone does not establish server-side search support. URL retrieval uses the independent [HTTP fetch provider](../web-fetch-http/README.md).
- **Responses sources are model-emitted structured data** — the provider requires a completed native search and strict JSON validation, but gateways that omit native result blocks cannot provide the stronger Messages provenance for each individual source.
- **Dynamic credential availability resolves inside the operation** — the synchronous `available()` contract can establish that a resolver exists but cannot query an asynchronous credential store. A selected keyless provider therefore fails the search with `WEB_PROVIDER_CREDENTIAL_MISSING`; the stable `web_search` schema remains registered. Caller cancellation races this preflight locally, but cannot force an arbitrary credential backend itself to stop work.
- **Over-returned sources still cost tokens** — with no result-count knob on the wire, `maxResults` is enforced only post-hoc by seam truncation.
- **Uncited results carry no `snippet`** — a source gains one only when a `text` block citation (`cited_text`) matches its URL.
