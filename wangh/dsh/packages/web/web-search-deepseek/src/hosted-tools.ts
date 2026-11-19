/** Direct Search/Fetch retrieval through the run-authorized gateway; no model credentials or auxiliary generation. */
import { WebError } from '@deepseek-ai/dsh-web'
import type { WebFetchRequest, WebFetchResult, WebSearchRequest, WebSearchResult } from '@deepseek-ai/dsh-web'
import type { HostedSearchProviderOptions } from './hosted-provider.ts'

/** Independently authorized retrieval operations in the signed run credential. */
export type HostedWebTool = 'search' | 'fetch'

/** Deployment limits and signed capability resolver, captured for one operation. */
export interface HostedWebToolsOptions {
  /** Read the signed capabilities; the gateway independently verifies the credential. */
  readonly capabilities: (credential: string) => readonly HostedWebTool[]
  /** Retained configuration field; hosted Search uses the gateway administrator default. */
  readonly count: number
  /** Maximum JSON response bytes, including wrapper and metadata. */
  readonly maxResponseBytes: number
  /** Maximum returned Fetch body characters. */
  readonly maxBodyChars: number
  /** Original question already recorded in the initiating session, when enabled. */
  readonly originalQuestion?: string | undefined
}

/**
 * Map the direct Search response in service order, retaining optional quality metadata.
 * @param payload - untrusted response JSON.
 * @returns normalized sources without a generated answer or additional reranking.
 */
export function mapDeepSeekToolsSearch(payload: unknown): WebSearchResult {
  if (!isRecord(payload) || !Array.isArray(payload.results)) throw invalidResponse()
  const sources = payload.results.map((item: unknown) => {
    if (!isRecord(item) || typeof item.url !== 'string' || !httpUrl(item.url)
      || typeof item.title !== 'string' || typeof item.snippet !== 'string'
      || (item.summary !== undefined && typeof item.summary !== 'string')
      || (item.date !== undefined && item.date !== null && typeof item.date !== 'string')
      || (item.rerank_score !== undefined && (typeof item.rerank_score !== 'number'
        || !Number.isFinite(item.rerank_score) || item.rerank_score < 0 || item.rerank_score > 3))
      || (item.authority !== undefined && (typeof item.authority !== 'number'
        || !Number.isInteger(item.authority) || item.authority < -1 || item.authority > 4))) throw invalidResponse()
    return {
      url: item.url,
      ...item.title.length > 0 ? { title: item.title } : {},
      ...item.snippet.length > 0 ? { snippet: item.snippet } : {},
      ...typeof item.summary === 'string' && item.summary.length > 0 ? { summary: item.summary } : {},
      ...typeof item.date === 'string' && item.date.length > 0 ? { publishedAt: item.date } : {},
      ...typeof item.rerank_score === 'number' ? { rerankScore: item.rerank_score } : {},
      ...typeof item.authority === 'number' ? { authority: item.authority } : {},
    }
  })
  return { sources, truncated: false }
}

/**
 * Execute one direct Search request. An upstream error never triggers another provider or retry.
 * @param options - immutable run endpoint and limits.
 * @param credential - credential whose search capability was checked before dispatch.
 * @param request - one query and the consumer's source cap.
 * @param signal - complete operation cancellation and deadline.
 * @returns sources in service order.
 */
export async function searchHostedTools(
  options: HostedSearchProviderOptions, credential: string, request: WebSearchRequest, signal?: AbortSignal,
): Promise<WebSearchResult> {
  const tools = toolsOptions(options)
  if (!tools.capabilities(credential).includes('search')) throw unavailable('search')
  if (Array.from(request.query).length > 128 || request.query.trim().length === 0) {
    throw new WebError('Search query must contain 1–128 Unicode characters', 'WEB_INVALID_QUERY')
  }
  const question = tools.originalQuestion?.replace(/\s+/gu, ' ').trim()
  const payload = await dispatch(options.baseURL, 'search', credential, {
    query: request.query,
    ...request.count === undefined ? {} : { count: Math.min(request.count, request.maxResults ?? request.count) },
    need_content: false,
    ...question === undefined || question.length === 0 ? {} : { ori_question: Array.from(question).slice(0, 128).join('') },
  }, tools.maxResponseBytes, signal)
  return mapDeepSeekToolsSearch(payload)
}

/**
 * Fetch public-page Markdown with the signed capability, preserving the requested URL.
 * @param options - immutable run endpoint and limits.
 * @param credential - credential whose fetch capability was checked before dispatch.
 * @param request - concrete public page URL.
 * @param signal - complete operation cancellation and deadline.
 * @returns bounded Markdown; 200 denotes retrieval success, not an observed target status.
 */
export async function fetchHostedTools(
  options: HostedSearchProviderOptions, credential: string, request: WebFetchRequest, signal?: AbortSignal,
): Promise<WebFetchResult> {
  const tools = toolsOptions(options)
  if (!tools.capabilities(credential).includes('fetch')) throw unavailable('fetch')
  if (request.url.length > 8192 || !httpUrl(request.url)) {
    throw new WebError('Fetch URL must be an HTTP(S) URL without credentials, at most 8192 characters', 'WEB_INVALID_URL')
  }
  const payload = await dispatch(options.baseURL, 'fetch', credential, { url: request.url }, tools.maxResponseBytes, signal)
  if (!isRecord(payload) || typeof payload.content !== 'string') throw invalidResponse()
  const content = boundedText(payload.content, tools.maxBodyChars)
  return {
    url: request.url, statusCode: 200, body: { kind: 'text', content }, truncated: content.length < payload.content.length,
  }
}

/**
 * Resolve a run credential without consulting a chat model key.
 * @param options - the captured credential store resolver.
 * @param signal - caller cancellation.
 * @returns the configured signed credential, or undefined when none is configured.
 */
export async function optionalHostedCredential(
  options: HostedSearchProviderOptions, signal?: AbortSignal,
): Promise<string | undefined> {
  throwIfAborted(signal)
  try {
    const credential = await options.resolveCredential()
    throwIfAborted(signal)
    return credential === undefined || credential.length === 0 ? undefined : credential
  } catch (error) {
    if (signal?.aborted) throw aborted(signal)
    if (error instanceof WebError) throw error
    throw new WebError('The run search credential could not be read', 'WEB_PROVIDER_ERROR', { cause: error })
  }
}

function toolsOptions(options: HostedSearchProviderOptions): HostedWebToolsOptions {
  if (options.webTools === undefined) throw unavailable('retrieval')
  return options.webTools
}

async function dispatch(
  baseURL: string, operation: HostedWebTool, credential: string, body: object, maxBytes: number, signal?: AbortSignal,
): Promise<unknown> {
  throwIfAborted(signal)
  try {
    const response = await fetch(`${baseURL.replace(/\/$/u, '')}/v1/tools/${operation}`, {
      method: 'POST', redirect: 'error',
      headers: { authorization: `Bearer ${credential}`, 'content-type': 'application/json', accept: 'application/json' },
      body: JSON.stringify(body), ...signal === undefined ? {} : { signal },
    })
    const raw = await readBoundedBody(response, maxBytes, signal)
    if (!response.ok) {
      // Error bodies may echo submitted data. Preserve the status without exposing credentials or remote text.
      throw new WebError(`Web ${operation} API failed (HTTP ${response.status})`, 'WEB_PROVIDER_ERROR')
    }
    try { return JSON.parse(raw) as unknown }
    catch (_error) { throw new WebError('Web retrieval returned invalid JSON', 'WEB_PROVIDER_ERROR') }
  } catch (error) {
    if (signal?.aborted || (error instanceof Error && error.name === 'AbortError')) throw aborted(signal)
    if (error instanceof WebError) throw error
    throw new WebError(`Web ${operation} API request failed`, 'WEB_PROVIDER_ERROR', { cause: error })
  }
}

async function readBoundedBody(response: Response, maxBytes: number, signal?: AbortSignal): Promise<string> {
  const length = Number(response.headers.get('content-length'))
  if (Number.isFinite(length) && length > maxBytes) {
    await response.body?.cancel()
    throw new WebError('Web retrieval response exceeds its byte limit', 'WEB_RESPONSE_TOO_LARGE')
  }
  if (response.body === null) return ''
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let bytes = 0
  const chunks: string[] = []
  try {
    for (;;) {
      throwIfAborted(signal)
      const chunk = await reader.read()
      if (chunk.done) break
      bytes += chunk.value.byteLength
      if (bytes > maxBytes) {
        await reader.cancel()
        throw new WebError('Web retrieval response exceeds its byte limit', 'WEB_RESPONSE_TOO_LARGE')
      }
      chunks.push(decoder.decode(chunk.value, { stream: true }))
    }
    chunks.push(decoder.decode())
    throwIfAborted(signal)
    return chunks.join('')
  } finally {
    reader.releaseLock()
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function httpUrl(value: string): boolean {
  try {
    const url = new URL(value)
    return (url.protocol === 'http:' || url.protocol === 'https:') && url.hostname.length > 0
      && url.username.length === 0 && url.password.length === 0
  } catch { return false }
}

function boundedText(value: string, maxChars: number): string {
  const prefix = value.slice(0, maxChars)
  return /[\uD800-\uDBFF]$/u.test(prefix) ? prefix.slice(0, -1) : prefix
}

function invalidResponse(): WebError {
  return new WebError('Web retrieval returned an invalid response body', 'WEB_PROVIDER_ERROR')
}

function unavailable(operation: string): WebError {
  return new WebError(`Direct web ${operation} is not enabled for this run`, 'WEB_PROVIDER_CONFIGURED_UNAVAILABLE')
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw aborted(signal)
}

function aborted(signal?: AbortSignal): WebError {
  return new WebError('Web retrieval aborted', 'WEB_ABORTED', { cause: signal?.reason })
}
