/** Route-bound hosted search for OpenAI Responses, Anthropic Messages, and Gemini. */

import { WebError } from '@deepseek-ai/dsh-web'
import type {
  WebSearchProvider,
  WebSearchRequest,
  WebSearchResult,
  WebSearchRoute,
  WebSearchSource,
} from '@deepseek-ai/dsh-web'
import type { CredentialRef } from '@deepseek-ai/dsh-credentials'
import type {} from '@deepseek-ai/dsh-session'

/** Provider id used by route-aware WangH hosted search. */
export const HOSTED_SEARCH_PROVIDER_ID = 'model-hosted'
/** Native API protocols whose hosted-search documents this provider maps. */
export type HostedSearchProtocol = 'anthropic-messages' | 'openai-responses' | 'google-generative-ai'
/** Model families with a supported native hosted-search tool. */
export type HostedSearchFamily = 'anthropic' | 'deepseek' | 'google' | 'openai' | 'xai'

/** Signed search identity resolved from one WangH run credential. */
export interface HostedSearchRoute {
  readonly protocol: string
  readonly model: string
  readonly family: string
  readonly usesRunModel: boolean
}

/** Secret-free native request appended to the initiating session before dispatch. */
export interface HostedSearchRequestRecord {
  readonly protocol: HostedSearchProtocol
  readonly family: HostedSearchFamily
  readonly model: string
  readonly endpoint: string
  readonly body: object
}

declare module '@deepseek-ai/dsh-session/types' {
  interface SessionEventMap {
    /** Secret-free auxiliary request sent through the exact run model's hosted search. */
    'web/hosted-search-request': HostedSearchRequestRecord
  }
}

/** Operation-scoped credentials, route resolver, endpoint, and request limits. */
export interface HostedSearchProviderOptions {
  readonly resolveCredential: () => Promise<string | undefined>
  readonly credentialRef: CredentialRef
  readonly resolveRoute: (credential: string) => HostedSearchRoute
  readonly baseURL: string
  readonly apiVersion: string
  readonly maxTokens: number
  readonly maxUses: number
  readonly recordRequest?: (request: HostedSearchRequestRecord) => void
}

/** Hosted search provider used only for immutable WangH run routes. */
export class HostedSearchProvider implements WebSearchProvider {
  readonly id = HOSTED_SEARCH_PROVIDER_ID

  constructor(private readonly resolveOptions: () => HostedSearchProviderOptions | undefined) {}

  available(): boolean {
    const options = this.resolveOptions()
    return options !== undefined
      && URL.canParse(options.baseURL)
      && Number.isSafeInteger(options.maxTokens)
      && options.maxTokens > 0
      && Number.isSafeInteger(options.maxUses)
      && options.maxUses > 0
  }

  supportsRoute(route: WebSearchRoute): boolean {
    return route.provider.startsWith('wanglab-run-')
  }

  async search(request: WebSearchRequest, signal?: AbortSignal): Promise<WebSearchResult> {
    const options = this.resolveOptions()
    if (options === undefined) {
      throw new WebError('Hosted search is unavailable for this conversation route', 'WEB_ROUTED_PROVIDER_UNAVAILABLE')
    }
    const credential = await resolveCredential(options, signal)
    const route = options.resolveRoute(credential)
    const mismatchedRunModel = route.usesRunModel
      && request.route !== undefined
      && route.model !== request.route.model
    const mismatchedRunProtocol = route.usesRunModel
      && request.route?.protocol !== undefined
      && route.protocol !== request.route.protocol
    if (!isHostedRoute(route) || mismatchedRunModel || mismatchedRunProtocol) {
      throw new WebError(
        `Hosted search cannot use ${route.family}/${route.protocol} for the exact ${request.route?.provider ?? 'conversation'}/${request.route?.model ?? route.model} route`,
        'WEB_SEARCH_ROUTE_UNSUPPORTED',
      )
    }
    throwIfAborted(signal)

    const prepared = prepareHostedRequest(route.protocol, route.family, route.model, request, options)
    options.recordRequest?.(prepared)
    let response: Response
    try {
      response = await fetch(prepared.endpoint, {
        method: 'POST',
        redirect: 'error',
        headers: hostedHeaders(credential, route.protocol, options.apiVersion),
        body: JSON.stringify(prepared.body),
        ...signal === undefined ? {} : { signal },
      })
    } catch (error: unknown) {
      if (signal?.aborted === true || isAbortError(error)) throw aborted(signal, error)
      throw new WebError(
        `Hosted search (${route.protocol}, model ${route.model}) request failed: ${String(error)}`,
        'WEB_PROVIDER_ERROR',
        { cause: error },
      )
    }
    if (!response.ok) {
      let message = `Hosted search (${route.protocol}, model ${route.model}) API error (HTTP ${response.status})`
      try {
        const payload = await response.json() as unknown
        const detail = providerError(payload)
        if (detail !== undefined) message = detail
      } catch (error: unknown) {
        if (signal?.aborted === true || isAbortError(error)) throw aborted(signal, error)
      }
      throw new WebError(message, 'WEB_PROVIDER_ERROR')
    }
    try {
      const payload = await response.json() as unknown
      switch (route.protocol) {
        case 'anthropic-messages': return mapHostedAnthropicResponse(payload)
        case 'openai-responses': return mapHostedResponsesResponse(payload)
        case 'google-generative-ai': return mapHostedGeminiResponse(payload)
      }
    } catch (error: unknown) {
      if (signal?.aborted === true || isAbortError(error)) throw aborted(signal, error)
      if (error instanceof WebError) throw error
      throw new WebError(
        `Hosted search (${route.protocol}, model ${route.model}) returned an unprocessable response: ${String(error)}`,
        'WEB_PROVIDER_ERROR',
        { cause: error },
      )
    }
  }
}

function isHostedProtocol(protocol: string): protocol is HostedSearchProtocol {
  return protocol === 'anthropic-messages'
    || protocol === 'openai-responses'
    || protocol === 'google-generative-ai'
}

function isHostedFamily(family: string): family is HostedSearchFamily {
  return family === 'anthropic'
    || family === 'deepseek'
    || family === 'google'
    || family === 'openai'
    || family === 'xai'
}

function isHostedRoute(
  route: HostedSearchRoute,
): route is HostedSearchRoute & { protocol: HostedSearchProtocol; family: HostedSearchFamily } {
  if (!isHostedProtocol(route.protocol) || !isHostedFamily(route.family)) return false
  if (route.protocol === 'anthropic-messages') return route.family === 'anthropic'
  if (route.protocol === 'openai-responses') return route.family === 'openai' || route.family === 'xai'
  return route.family === 'google'
}

function prepareHostedRequest(
  protocol: HostedSearchProtocol,
  family: HostedSearchFamily,
  model: string,
  request: WebSearchRequest,
  options: HostedSearchProviderOptions,
): HostedSearchRequestRecord {
  const baseURL = options.baseURL.replace(/\/$/u, '')
  const limit = request.maxResults ?? options.maxUses
  if (protocol === 'anthropic-messages') {
    return {
      protocol,
      family,
      model,
      endpoint: `${baseURL}/messages`,
      body: {
        model,
        max_tokens: options.maxTokens,
        messages: [{ role: 'user', content: [{ type: 'text', text: `Search the web for: ${request.query}` }] }],
        tools: [{
          type: 'web_search_20260318',
          name: 'web_search',
          max_uses: options.maxUses,
        }],
      },
    }
  }
  if (protocol === 'openai-responses') {
    return {
      protocol,
      family,
      model,
      endpoint: `${baseURL}/responses`,
      body: {
        model,
        instructions: `Use web search and return a concise answer with up to ${limit} citeable sources.`,
        input: request.query,
        tools: [{ type: 'web_search' }],
        max_output_tokens: options.maxTokens,
        store: false,
      },
    }
  }
  return {
    protocol,
    family,
    model,
    endpoint: `${baseURL}/v1beta/models/${encodeURIComponent(model)}:generateContent`,
    body: {
      contents: [{ role: 'user', parts: [{ text: `Search the web for: ${request.query}` }] }],
      tools: [{ googleSearch: {} }],
      generationConfig: { maxOutputTokens: options.maxTokens },
    },
  }
}

function hostedHeaders(credential: string, protocol: HostedSearchProtocol, apiVersion: string): Record<string, string> {
  return {
    'authorization': `Bearer ${credential}`,
    'x-api-key': credential,
    'content-type': 'application/json',
    'accept': 'application/json',
    'user-agent': 'wanglab-harness/0.6.0',
    ...(protocol === 'anthropic-messages' ? { 'anthropic-version': apiVersion } : {}),
  }
}

/**
 * Parse Anthropic native search results and citation text without provider-specific assumptions.
 * @param payload - decoded Anthropic Messages response.
 * @returns normalized search content and sources.
 */
export function mapHostedAnthropicResponse(payload: unknown): WebSearchResult {
  const content = isRecord(payload) && Array.isArray(payload.content) ? payload.content : []
  const snippets = new Map<string, string>()
  const answer: string[] = []
  for (const block of content) {
    if (!isRecord(block) || block.type !== 'text') continue
    if (typeof block.text === 'string' && block.text.trim().length > 0) answer.push(block.text)
    if (!Array.isArray(block.citations)) continue
    for (const citation of block.citations) {
      if (!isRecord(citation) || typeof citation.url !== 'string' || typeof citation.cited_text !== 'string') continue
      if (!snippets.has(citation.url)) snippets.set(citation.url, citation.cited_text)
    }
  }
  const sources: WebSearchSource[] = []
  const seen = new Set<string>()
  let resultBlockSeen = false
  for (const block of content) {
    if (!isRecord(block) || block.type !== 'web_search_tool_result') continue
    resultBlockSeen = true
    if (!Array.isArray(block.content)) continue
    for (const item of block.content) {
      if (!isRecord(item) || item.type !== 'web_search_result' || typeof item.url !== 'string') continue
      addSource(sources, seen, {
        url: item.url,
        title: stringValue(item.title),
        snippet: snippets.get(item.url),
        publishedAt: stringValue(item.page_age),
      })
    }
  }
  if (!resultBlockSeen) {
    throw new WebError(
      'Hosted Anthropic Messages route did not execute native web search',
      'WEB_SEARCH_ROUTE_UNSUPPORTED',
    )
  }
  return result(answer, sources)
}

/**
 * Parse Responses native search proof, action sources, and URL annotations.
 * @param payload - decoded OpenAI Responses document.
 * @returns normalized search content and sources.
 */
export function mapHostedResponsesResponse(payload: unknown): WebSearchResult {
  if (!isRecord(payload)) throw new WebError('Hosted Responses search returned no response object', 'WEB_PROVIDER_ERROR')
  const output = Array.isArray(payload.output) ? payload.output : []
  const searched = output.some(item => isRecord(item) && item.type === 'web_search_call' && item.status === 'completed')
  if (!searched) {
    throw new WebError(
      'Hosted Responses route did not execute native web search',
      'WEB_SEARCH_ROUTE_UNSUPPORTED',
    )
  }
  const sources: WebSearchSource[] = []
  const seen = new Set<string>()
  const answer: string[] = typeof payload.output_text === 'string' ? [payload.output_text] : []
  for (const item of output) {
    if (!isRecord(item)) continue
    for (const candidate of [item.sources, isRecord(item.action) ? item.action.sources : undefined]) {
      if (!Array.isArray(candidate)) continue
      for (const source of candidate) addUnknownSource(sources, seen, source)
    }
    if (!Array.isArray(item.content)) continue
    for (const part of item.content) {
      if (!isRecord(part)) continue
      if (typeof part.text === 'string' && part.text.trim().length > 0) answer.push(part.text)
      if (!Array.isArray(part.annotations)) continue
      for (const raw of part.annotations) {
        if (!isRecord(raw)) continue
        const annotation = isRecord(raw.url_citation) ? raw.url_citation : raw
        if (raw.type === undefined || raw.type === 'url_citation') addUnknownSource(sources, seen, annotation)
      }
    }
  }
  return result(answer, sources)
}

/**
 * Parse Gemini grounding chunks and their cited text segments.
 * @param payload - decoded Gemini generateContent response.
 * @returns normalized search content and grounded sources.
 */
export function mapHostedGeminiResponse(payload: unknown): WebSearchResult {
  if (!isRecord(payload) || !Array.isArray(payload.candidates)) {
    throw new WebError('Hosted Gemini search returned no candidates', 'WEB_PROVIDER_ERROR')
  }
  const sources: WebSearchSource[] = []
  const seen = new Set<string>()
  const answer: string[] = []
  let groundingSeen = false
  for (const candidate of payload.candidates) {
    if (!isRecord(candidate)) continue
    const content = isRecord(candidate.content) ? candidate.content : undefined
    for (const part of content !== undefined && Array.isArray(content.parts) ? content.parts : []) {
      if (isRecord(part) && typeof part.text === 'string' && part.text.trim().length > 0) answer.push(part.text)
    }
    const grounding = isRecord(candidate.groundingMetadata) ? candidate.groundingMetadata : undefined
    if (grounding === undefined) continue
    groundingSeen = true
    const chunks = Array.isArray(grounding.groundingChunks) ? grounding.groundingChunks : []
    const snippets = geminiSnippets(grounding)
    chunks.forEach((chunk, index) => {
      if (!isRecord(chunk) || !isRecord(chunk.web)) return
      addSource(sources, seen, {
        url: chunk.web.uri,
        title: stringValue(chunk.web.title),
        snippet: snippets.get(index),
      })
    })
  }
  if (!groundingSeen) {
    throw new WebError(
      'Hosted Gemini route did not execute native web search',
      'WEB_SEARCH_ROUTE_UNSUPPORTED',
    )
  }
  return result(answer, sources)
}

function geminiSnippets(grounding: Record<string, unknown>): Map<number, string> {
  const snippets = new Map<number, string>()
  if (!Array.isArray(grounding.groundingSupports)) return snippets
  for (const support of grounding.groundingSupports) {
    if (!isRecord(support) || !isRecord(support.segment) || typeof support.segment.text !== 'string') continue
    if (!Array.isArray(support.groundingChunkIndices)) continue
    for (const index of support.groundingChunkIndices) {
      if (Number.isInteger(index) && !snippets.has(index as number)) snippets.set(index as number, support.segment.text)
    }
  }
  return snippets
}

function addUnknownSource(sources: WebSearchSource[], seen: Set<string>, value: unknown): void {
  if (!isRecord(value)) return
  addSource(sources, seen, {
    url: value.url,
    title: stringValue(value.title),
    snippet: stringValue(value.snippet ?? value.cited_text),
  })
}

function addSource(
  sources: WebSearchSource[],
  seen: Set<string>,
  value: {
    url: unknown
    title?: string | undefined
    snippet?: string | undefined
    publishedAt?: string | undefined
  },
): void {
  if (typeof value.url !== 'string' || !isHttpUrl(value.url) || seen.has(value.url)) return
  seen.add(value.url)
  sources.push({
    url: value.url,
    ...value.title === undefined ? {} : { title: value.title },
    ...value.snippet === undefined ? {} : { snippet: value.snippet },
    ...value.publishedAt === undefined ? {} : { publishedAt: value.publishedAt },
  })
}

function result(answer: string[], sources: WebSearchSource[]): WebSearchResult {
  const content = answer.map(value => value.trim()).filter(Boolean).join('\n\n')
  return { ...content.length === 0 ? {} : { content }, sources, truncated: false }
}

async function resolveCredential(options: HostedSearchProviderOptions, signal?: AbortSignal): Promise<string> {
  throwIfAborted(signal)
  try {
    const value = await options.resolveCredential()
    throwIfAborted(signal)
    if (value !== undefined && value.length > 0) return value
  } catch (error: unknown) {
    if (signal?.aborted === true || isAbortError(error)) throw aborted(signal, error)
    throw new WebError(`Hosted search credential resolution failed: ${String(error)}`, 'WEB_PROVIDER_ERROR', { cause: error })
  }
  throw new WebError(
    `Hosted search has no run credential for "${options.credentialRef}"`,
    'WEB_PROVIDER_CREDENTIAL_MISSING',
  )
}

function providerError(payload: unknown): string | undefined {
  if (!isRecord(payload)) return undefined
  const error = payload.error
  if (typeof error === 'string' && error.length > 0) return error
  if (isRecord(error) && typeof error.message === 'string' && error.message.length > 0) return error.message
  return typeof payload.message === 'string' && payload.message.length > 0 ? payload.message : undefined
}

function stringValue(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim().length > 0 ? value : undefined
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch (_invalidHostedSearchUrl) {
    return false
  }
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted === true) throw aborted(signal)
}

function aborted(signal?: AbortSignal, cause?: unknown): WebError {
  return new WebError('Hosted search aborted', 'WEB_ABORTED', { cause: signal?.reason ?? cause })
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
