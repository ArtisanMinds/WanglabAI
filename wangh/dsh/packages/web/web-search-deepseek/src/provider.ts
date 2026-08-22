/**
 * DeepSeek search through either Anthropic-compatible Messages native search
 * blocks or an OpenAI Responses search call with schema-validated sources.
 * Each search costs a model turn. The provider accepts results only after the
 * selected protocol proves that web search completed; it never scrapes prose.
 * The wire formats and native `fetch` client remain provider-private.
 * @module @deepseek-ai/dsh-web-search-deepseek/provider
 */

import { WebError } from '@deepseek-ai/dsh-web'
import type {
  WebSearchProvider,
  WebSearchRequest,
  WebSearchResult,
  WebSearchSource,
} from '@deepseek-ai/dsh-web'
import type { CredentialRef } from '@deepseek-ai/dsh-credentials'
import type {} from '@deepseek-ai/dsh-session'
import type {
  AnthropicError,
  AnthropicResponse,
  ContentBlock,
  ResponsesSearchResponse,
  ResponsesOutputAnnotation,
  ResponsesOutputContent,
  ResponsesSearchSource,
  TextBlock,
  WebSearchToolResultBlock,
} from './types.ts'

/** Stable id this provider registers under. */
export const DEEPSEEK_PROVIDER_ID = 'deepseek-official'

/**
 * Default endpoint: DeepSeek's Anthropic-compatible API, `/v1` included
 * (`/messages` is appended). This is NOT the chat-completions base
 * (`https://api.deepseek.com`) `@deepseek-ai/dsh-llm-deepseek` uses, so this
 * provider does NOT reuse `$DEEPSEEK_BASE_URL` — only the API key is shared.
 */
export const DEEPSEEK_DEFAULT_BASE_URL = 'https://api.deepseek.com/anthropic/v1'

/** Default Anthropic-format model name (aligned with the repo's DeepSeek model vocabulary). */
export const DEEPSEEK_DEFAULT_MODEL = 'deepseek-v4-flash'

/** Default `anthropic-version` header value. */
export const DEEPSEEK_DEFAULT_API_VERSION = '2023-06-01'

/** Default upper bound on generated tokens for the Messages request. */
export const DEEPSEEK_DEFAULT_MAX_TOKENS = 4096

/** Default maximum `web_search` server-tool uses per request. */
export const DEEPSEEK_DEFAULT_MAX_USES = 5

/** Search wire protocols implemented by this provider. */
export type DeepSeekSearchProtocol = 'anthropic-messages' | 'openai-responses'

/** Default wire protocol for direct DeepSeek deployments. */
export const DEEPSEEK_DEFAULT_PROTOCOL: DeepSeekSearchProtocol = 'anthropic-messages'

/** Attribution header sent on every request. Bump with the package version. */
const USER_AGENT = 'deepseek-harness/0.0.1'

/**
 * Exact secret-free DeepSeek Messages request recorded immediately before one
 * auxiliary search dispatch.
 */
export interface DeepSeekAnthropicSearchLlmRequest {
  /** Fully resolved Messages endpoint. */
  readonly endpoint: string
  /** `anthropic-version` header value. */
  readonly apiVersion: string
  /** Exact JSON body sent to the provider. */
  readonly body: {
    readonly model: string
    readonly max_tokens: number
    readonly messages: readonly [{
      readonly role: 'user'
      readonly content: readonly [{
        readonly type: 'text'
        readonly text: string
      }]
    }]
    readonly tools: readonly [{
      readonly type: 'web_search_20250305'
      readonly name: 'web_search'
      readonly max_uses: number
    }]
  }
}

/** Exact secret-free Responses request recorded before one auxiliary search. */
export interface DeepSeekResponsesSearchLlmRequest {
  /** Fully resolved Responses endpoint. */
  readonly endpoint: string
  /** Exact JSON body sent to the provider. */
  readonly body: {
    readonly model: string
    readonly instructions: string
    readonly input: string
    readonly tools: readonly [{ readonly type: 'web_search' }]
    readonly max_tool_calls: number
    readonly max_output_tokens: number
    /** Keep the auxiliary search turn from spending its whole budget on hidden reasoning. */
    readonly reasoning: { readonly effort: 'low' }
    readonly text: {
      readonly format: {
        readonly type: 'json_schema'
        readonly name: 'web_search_results'
        readonly strict: true
        readonly schema: object
      }
    }
    readonly store: false
  }
}

/** Secret-free auxiliary request accepted by either search protocol. */
export type DeepSeekSearchLlmRequest =
  | DeepSeekAnthropicSearchLlmRequest
  | DeepSeekResponsesSearchLlmRequest

declare module '@deepseek-ai/dsh-session/types' {
  interface SessionEventMap {
    /** Secret-free auxiliary DeepSeek search request recorded before dispatch. */
    'web/deepseek-search-llm-request': DeepSeekSearchLlmRequest
  }
}

/** Resolved provider options (the plugin's `apply` supplies credential and constant defaults). */
export interface DeepSeekSearchProviderOptions {
  /** Literal DeepSeek API key; when present it wins over {@link resolveApiKey}. */
  apiKey?: string
  /** Resolve the current DeepSeek API key for one search operation. */
  resolveApiKey?: () => Promise<string | undefined>
  /** Credential reference named by missing-credential diagnostics. */
  apiKeyEnv?: CredentialRef
  /** Provider wire protocol. */
  protocol: DeepSeekSearchProtocol
  /** Endpoint base; the protocol resource is appended. */
  baseURL: string
  /** Provider model name. */
  model: string
  /** `anthropic-version` header value. */
  apiVersion: string
  /** Upper bound on generated tokens for the Messages request. */
  maxTokens: number
  /** Maximum `web_search` server-tool uses per request. */
  maxUses: number
  /**
   * Record the exact secret-free request immediately before dispatch. A throw
   * prevents dispatch so model-visible auxiliary input cannot escape logging.
   */
  recordRequest?: (request: DeepSeekSearchLlmRequest) => void
}

/**
 * Build a `url → cited_text` map from every `text` block's `citations[]`. This
 * is the snippet source: Anthropic `web_search_result` items carry
 * `url`/`title`/`page_age` but typically NO inline snippet — the excerpt lives
 * in a separate `text` block's citation, keyed by `url` (first occurrence wins).
 *
 * @param blocks - the response's content blocks; non-`text` blocks are skipped.
 * @returns the `url → cited_text` map (empty when no citations are present).
 */
export function citationSnippets(blocks: readonly ContentBlock[]): Map<string, string> {
  const map = new Map<string, string>()
  for (const block of blocks) {
    if (block.type !== 'text') continue
    for (const cite of (block as TextBlock).citations ?? []) {
      if (cite.url != null && cite.url.length > 0 && cite.cited_text != null && cite.cited_text.length > 0 && !map.has(cite.url)) {
        map.set(cite.url, cite.cited_text)
      }
    }
  }
  return map
}

/**
 * Map a DeepSeek Anthropic Messages response to a normalized search result. Walks
 * `web_search_tool_result` blocks for citeable `web_search_result` items, joins each to its
 * citation excerpt as `snippet`, and dedupes by `url` (a `max_uses > 1` request can surface
 * the same URL across searches). The web service owns the final `maxResults` truncation, so
 * `truncated` is always `false` here.
 *
 * @param response - the parsed Messages response body.
 * @returns the normalized result with deduped, snippet-joined sources.
 * @throws {@link WebError} when native search produced no result block.
 */
export function mapAnthropicResponse(response: AnthropicResponse): WebSearchResult {
  const blocks = response.content ?? []
  const resultBlocks = blocks.filter(
    (block): block is WebSearchToolResultBlock => block.type === 'web_search_tool_result',
  )
  if (resultBlocks.length === 0) {
    throw new WebError(
      'DeepSeek returned no web_search_tool_result blocks; the request may not have triggered native web search',
      'WEB_PROVIDER_ERROR',
    )
  }

  const snippets = citationSnippets(blocks)
  const seen = new Set<string>()
  const sources: WebSearchSource[] = []
  for (const block of resultBlocks) {
    for (const item of block.content ?? []) {
      if (item.type !== 'web_search_result' || item.url.length === 0 || seen.has(item.url)) continue
      seen.add(item.url)
      const snippet = snippets.get(item.url)
      sources.push({
        url: item.url,
        ...item.title != null && item.title.length > 0 ? { title: item.title } : {},
        ...snippet != null && snippet.length > 0 ? { snippet } : {},
        ...item.page_age != null && item.page_age.length > 0 ? { publishedAt: item.page_age } : {},
      })
    }
  }
  return { sources, truncated: false }
}

/**
 * Map a Responses payload only when it records a completed native search and
 * its final output is a valid instance of the requested result schema.
 *
 * @param response - parsed OpenAI Responses body.
 * @returns normalized, URL-deduplicated search sources.
 * @throws {@link WebError} when search did not complete or structured sources are absent.
 */
export function mapResponsesResponse(response: ResponsesSearchResponse): WebSearchResult {
  const output = response.output ?? []
  const searched = output.some(
    item => item.type === 'web_search_call' && item.status === 'completed',
  )
  if (!searched) {
    throw new WebError(
      'Responses search provider returned no completed web_search_call',
      'WEB_PROVIDER_ERROR',
    )
  }

  const sourcesByUrl = new Map<string, WebSearchSource>()
  let structuredDocumentSeen = false
  const addSource = (source: ResponsesSearchSource | ResponsesOutputAnnotation): void => {
    if (typeof source.url !== 'string' || !isHttpUrl(source.url)) return
    const current = sourcesByUrl.get(source.url)
    const title = nonEmptyString(source.title)
    const snippet = nonEmptyString(
      source.snippet ?? ('cited_text' in source ? source.cited_text : undefined),
    )
    const publishedAt = nonEmptyString(
      'publishedAt' in source ? source.publishedAt : undefined,
    )
    if (current === undefined) {
      sourcesByUrl.set(source.url, {
        url: source.url,
        ...(title !== undefined ? { title } : {}),
        ...(snippet !== undefined ? { snippet } : {}),
        ...(publishedAt !== undefined ? { publishedAt } : {}),
      })
      return
    }
    // A URL citation often arrives after the structured result and has the
    // useful title/snippet that the schema response omitted. Merge only empty
    // fields so the first provider result remains authoritative.
    sourcesByUrl.set(source.url, {
      ...current,
      ...(current.title === undefined && title !== undefined ? { title } : {}),
      ...(current.snippet === undefined && snippet !== undefined ? { snippet } : {}),
      ...(current.publishedAt === undefined && publishedAt !== undefined ? { publishedAt } : {}),
    })
  }

  const addStructured = (value: unknown): void => {
    const sources = responseSources(value)
    if (sources.length > 0) structuredDocumentSeen = true
    for (const source of sources) addSource(source)
  }

  // DeepSeek's Responses implementation has returned all of these equivalent
  // fields over time: strict JSON in output_text, a message output_text part,
  // and direct `results` under the completed web_search_call action. Parse only
  // those documented structured fields; prose is never scanned for URLs.
  addStructured(response.output_text)
  for (const item of output) {
    addStructured(item.results)
    addStructured(item.output)
    addStructured(item.arguments)
    addStructured(item.action)
    for (const part of item.content ?? []) {
      addStructured(part.output_text)
      addStructured(part.output)
      addStructured(part.arguments)
      addStructured(part.text)
      addResponseAnnotations(part, addSource)
    }
    if (typeof item.text === 'string') addStructured(item.text)
  }

  if (sourcesByUrl.size === 0) {
    throw new WebError(
      structuredDocumentSeen
        ? 'Responses search provider returned no valid HTTP search sources'
        : 'Responses search provider returned no valid web_search_results document',
      'WEB_PROVIDER_ERROR',
    )
  }

  return { sources: [...sourcesByUrl.values()], truncated: false }
}

/** Convert one documented Responses structured field to source records. */
function responseSources(value: unknown): ResponsesSearchSource[] {
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (trimmed.length === 0) return []
    const unfenced = trimmed
      .replace(/^```(?:json)?\s*/iu, '')
      .replace(/\s*```$/u, '')
      .trim()
    try {
      return responseSources(JSON.parse(unfenced) as unknown)
    } catch (_invalidStructuredSearchJson) {
      return []
    }
  }
  if (Array.isArray(value)) {
    return value.flatMap(item => {
      const source = sourceRecord(item)
      return source === undefined ? [] : [source]
    })
  }
  if (!isRecord(value)) return []
  const direct = sourceRecord(value)
  if (direct !== undefined) return [direct]
  for (const key of ['results', 'sources', 'web_search_results', 'output', 'action'] as const) {
    const nested = responseSources(value[key])
    if (nested.length > 0) return nested
  }
  return []
}

/** Validate one provider source while allowing optional metadata fields. */
function sourceRecord(value: unknown): ResponsesSearchSource | undefined {
  if (!isRecord(value) || typeof value.url !== 'string') return undefined
  return {
    url: value.url,
    ...(typeof value.title === 'string' ? { title: value.title } : {}),
    ...(typeof value.snippet === 'string' ? { snippet: value.snippet } : {}),
    ...(typeof value.publishedAt === 'string' ? { publishedAt: value.publishedAt } : {}),
    ...(typeof value.published_at === 'string' && value.publishedAt === undefined
      ? { publishedAt: value.published_at }
      : {}),
  }
}

/** Merge URL-citation annotations emitted on output_text parts. */
function addResponseAnnotations(
  part: ResponsesOutputContent,
  add: (source: ResponsesOutputAnnotation) => void,
): void {
  const text = typeof part.text === 'string' ? part.text : typeof part.output_text === 'string' ? part.output_text : ''
  for (const annotation of part.annotations ?? []) {
    if (annotation.type !== undefined && annotation.type !== 'url_citation') continue
    const indexedSnippet = Number.isInteger(annotation.start_index)
      && Number.isInteger(annotation.end_index)
      && annotation.start_index! >= 0
      && annotation.end_index! > annotation.start_index!
      ? text.slice(annotation.start_index!, annotation.end_index!)
      : undefined
    add({
      ...annotation,
      ...(annotation.snippet === undefined && annotation.cited_text === undefined && indexedSnippet !== undefined
        ? { snippet: indexedSnippet }
        : {}),
    })
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === 'string' && value.length > 0 ? value : undefined
}

/** Accept citeable HTTP(S) URLs only. */
function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch (_invalidSearchSourceUrl) {
    return false
  }
}

/** The DeepSeek-backed search provider; HTTP redirects fail as `WEB_PROVIDER_ERROR`. */
export class DeepSeekSearchProvider implements WebSearchProvider {
  readonly id = DEEPSEEK_PROVIDER_ID

  /**
   * @param resolveOptions - the options for the NEXT operation, snapshotted
   * once at each operation's entry so one search never mixes two sections. A
   * thunk rather than a value because the plugin's settings section can change
   * between searches, and re-registering the provider to carry a new endpoint
   * would make the seam's selection observable to the user as a flicker.
   */
  constructor(private readonly resolveOptions: () => DeepSeekSearchProviderOptions) {}

  available(): boolean {
    const options = this.resolveOptions()
    return ((options.apiKey?.length ?? 0) > 0 || options.resolveApiKey !== undefined)
      && URL.canParse(options.baseURL)
      && isPositiveInteger(options.maxTokens)
      && isPositiveInteger(options.maxUses)
  }

  async search(request: WebSearchRequest, signal?: AbortSignal): Promise<WebSearchResult> {
    // One snapshot for the whole operation: credential resolution awaits, and a
    // settings write landing inside that await must not send the key resolved
    // from the old section to the endpoint named by the new one.
    const options = this.resolveOptions()
    const apiKey = await this.apiKey(options, signal)
    throwIfSearchAborted(signal)
    const baseURL = options.baseURL.replace(/\/$/u, '')
    const resultLimit = request.maxResults ?? options.maxUses
    const responsesProtocol = options.protocol === 'openai-responses'
    const endpoint = `${baseURL}/${responsesProtocol ? 'responses' : 'messages'}`
    let body: DeepSeekAnthropicSearchLlmRequest['body'] | DeepSeekResponsesSearchLlmRequest['body']
    if (responsesProtocol) {
      const responsesBody = {
        model: options.model,
        instructions: 'Call web_search exactly once, then return only compact JSON matching the schema. Do not explain the search or use Markdown fences.',
        input: `Find current web sources for this query: ${request.query}\nReturn up to ${resultLimit} sources.`,
        tools: [{ type: 'web_search' as const }],
        max_tool_calls: options.maxUses,
        max_output_tokens: options.maxTokens,
        // Search is an auxiliary retrieval turn.  A high/default reasoning
        // budget can exhaust Responses before it emits the schema document,
        // leaving only a completed web_search_call and causing a false
        // "no valid web_search_results" failure.
        reasoning: { effort: 'low' as const },
        text: {
          format: {
            type: 'json_schema' as const,
            name: 'web_search_results' as const,
            strict: true as const,
            schema: {
              type: 'object',
              additionalProperties: false,
              properties: {
                results: {
                  type: 'array',
                  items: {
                    type: 'object',
                    additionalProperties: false,
                    properties: {
                      url: { type: 'string' },
                      title: { type: 'string' },
                      snippet: { type: 'string' },
                      publishedAt: { type: 'string' },
                    },
                    required: ['url', 'title', 'snippet', 'publishedAt'],
                  },
                },
              },
              required: ['results'],
            },
          },
        },
        store: false as const,
      } satisfies DeepSeekResponsesSearchLlmRequest['body']
      body = responsesBody
      options.recordRequest?.({ endpoint, body: responsesBody })
    } else {
      const anthropicBody = {
        model: options.model,
        max_tokens: options.maxTokens,
        messages: [{
          role: 'user' as const,
          content: [{ type: 'text' as const, text: `Perform a web search for the query: ${request.query}` }],
        }],
        tools: [{ type: 'web_search_20250305' as const, name: 'web_search' as const, max_uses: options.maxUses }],
      } satisfies DeepSeekAnthropicSearchLlmRequest['body']
      body = anthropicBody
      options.recordRequest?.({ endpoint, apiVersion: options.apiVersion, body: anthropicBody })
    }
    throwIfSearchAborted(signal)
    let response: Response
    try {
      const headers: Record<string, string> = {
        'x-api-key': apiKey,
        'authorization': `Bearer ${apiKey}`,
        'content-type': 'application/json',
        'accept': 'application/json',
        'user-agent': USER_AGENT,
      }
      if (!responsesProtocol) headers['anthropic-version'] = options.apiVersion
      response = await fetch(endpoint, {
        method: 'POST',
        redirect: 'error',
        headers,
        body: JSON.stringify(body),
        ...signal !== undefined ? { signal } : {},
      })
    } catch (error: unknown) {
      if (signal?.aborted === true || isAbortError(error)) throw searchAborted(signal, error)
      throw new WebError(`DeepSeek search request failed: ${String(error)}`, 'WEB_PROVIDER_ERROR', { cause: error })
    }

    if (!response.ok) {
      const status = response.status
      let message = `DeepSeek API error (HTTP ${status})`
      try {
        const parsed = await response.json() as AnthropicError
        const detail = typeof parsed.error === 'string' ? parsed.error : parsed.error?.message ?? parsed.message
        if (detail !== undefined && detail.length > 0) message = detail
      } catch (error: unknown) {
        // An abort fired mid-body must surface as WEB_ABORTED, not be swallowed
        // into a generic HTTP-error message — cancellation is not a provider
        // error (the seam's cancellation contract).
        if (signal?.aborted === true || isAbortError(error)) throw searchAborted(signal, error)
        // Otherwise: the HTTP status is already captured in `message` above; a
        // malformed/non-JSON error body (normal for gateway 5xx/429s) can only
        // cost a richer provider message, never the real error.
      }
      throw new WebError(message, 'WEB_PROVIDER_ERROR')
    }

    try {
      const payload = await response.json() as unknown
      return responsesProtocol
        ? mapResponsesResponse(payload as ResponsesSearchResponse)
        : mapAnthropicResponse(payload as AnthropicResponse)
    } catch (error: unknown) {
      if (signal?.aborted === true || isAbortError(error)) throw searchAborted(signal, error)
      if (error instanceof WebError) throw error
      throw new WebError(`DeepSeek returned an unprocessable response body: ${String(error)}`, 'WEB_PROVIDER_ERROR', { cause: error })
    }
  }

  /**
   * Resolve one operation's credential without retaining it on the provider.
   * @param options - the caller's snapshot, so the key and the endpoint it is sent to come from one section.
   * @param signal - abort signal for the surrounding search.
   * @returns the resolved key.
   */
  private async apiKey(options: DeepSeekSearchProviderOptions, signal?: AbortSignal): Promise<string> {
    throwIfSearchAborted(signal)
    if (options.apiKey !== undefined && options.apiKey.length > 0) return options.apiKey
    let resolved: string | undefined
    try {
      resolved = await abortable(options.resolveApiKey?.() ?? Promise.resolve(undefined), signal)
    } catch (error: unknown) {
      if (signal?.aborted === true || isAbortError(error)) throw searchAborted(signal, error)
      throw new WebError(
        `DeepSeek search credential resolution failed: ${String(error)}`,
        'WEB_PROVIDER_ERROR',
        { cause: error },
      )
    }
    if (resolved !== undefined && resolved.length > 0) return resolved
    const ref = options.apiKeyEnv ?? 'DEEPSEEK_API_KEY'
    throw new WebError(
      `DeepSeek search has no API key for "${ref}"; store it through the credentials service`
      + ' (the web Models page writes it), export it in the launching environment, or set a literal'
      + ' "apiKey" in the web-search-deepseek config',
      'WEB_PROVIDER_CREDENTIAL_MISSING',
    )
  }
}

/**
 * Race a same-process asynchronous preflight against caller cancellation. The
 * attached settlement handlers keep observing an uncooperative operation after
 * abort so a later rejection cannot become unhandled.
 */
function abortable<T>(operation: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (signal === undefined) return operation
  if (signal.aborted) return Promise.reject(searchAborted(signal))
  return new Promise<T>((resolve, reject) => {
    const onAbort = (): void => { reject(searchAborted(signal)) }
    signal.addEventListener('abort', onAbort, { once: true })
    void operation.then(
      (value) => {
        signal.removeEventListener('abort', onAbort)
        resolve(value)
      },
      (error: unknown) => {
        signal.removeEventListener('abort', onAbort)
        reject(new Error(String(error).replace(/^Error: /u, ''), { cause: error }))
      },
    )
  })
}

/** Throw the provider's stable cancellation error when the caller already aborted. */
function throwIfSearchAborted(signal?: AbortSignal): void {
  if (signal?.aborted === true) throw searchAborted(signal)
}

/** Build the provider's stable cancellation error while retaining the caller's reason. */
function searchAborted(signal?: AbortSignal, fallback?: unknown): WebError {
  return new WebError('DeepSeek search aborted', 'WEB_ABORTED', {
    cause: signal?.aborted === true ? signal.reason : fallback,
  })
}

/** True for a fetch/`AbortSignal` abort, surfaced as `WEB_ABORTED`. */
function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

/** True for DeepSeek request limits that can be sent to the Messages API. */
function isPositiveInteger(value: number): boolean {
  return Number.isInteger(value) && value > 0
}
