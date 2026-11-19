import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import { HostedSearchProvider, type HostedSearchProviderOptions } from '../src/hosted-provider.ts'
import { fetchHostedTools, mapDeepSeekToolsSearch, searchHostedTools } from '../src/hosted-tools.ts'

function options(): HostedSearchProviderOptions {
  return {
    resolveCredential: async () => 'run-token', credentialRef: credentialRef('WANGLAB_SEARCH_TEST'),
    resolveRoute: () => { throw new Error('Direct retrieval must not resolve a native model route') },
    baseURL: 'https://gateway.test/api/v1/wanglab/agents/relay/runs/run-1',
    apiVersion: '2023-06-01', maxTokens: 4096, maxUses: 5,
    webTools: { capabilities: () => ['search', 'fetch'], count: 10, maxResponseBytes: 5_000_000, maxBodyChars: 100_000 },
  }
}

function searchResponse() {
  return { results: [
    { url: 'https://a.test', title: 'A', snippet: 'short', summary: 'long summary', date: null, rerank_score: 1, authority: -1 },
    { url: 'https://b.test', title: 'B', snippet: '', summary: '', date: '2026-11-10T00:00:00Z', rerank_score: 3, authority: 4 },
  ] }
}

function json(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' }, ...init })
}

afterEach(() => vi.unstubAllGlobals())

describe('run-authorized direct retrieval', () => {
  it('preserves service order, summaries and quality metadata without sorting', () => {
    expect(mapDeepSeekToolsSearch(searchResponse())).toEqual({ sources: [
      { url: 'https://a.test', title: 'A', snippet: 'short', summary: 'long summary', rerankScore: 1, authority: -1 },
      { url: 'https://b.test', title: 'B', publishedAt: '2026-11-10T00:00:00Z', rerankScore: 3, authority: 4 },
    ], truncated: false })
    expect(mapDeepSeekToolsSearch({ results: [] })).toEqual({ sources: [], truncated: false })
  })

  it.each([
    { results: [{ url: 'javascript:alert(1)', title: '', snippet: '' }] },
    { results: [{ url: 'https://a.test', title: '', snippet: '', rerank_score: 8 }] },
    { results: [{ url: 'https://a.test', title: '', snippet: '', authority: -2 }] },
    { results: [{ url: 'https://a.test', title: '', snippet: '', summary: 1 }] },
  ])('rejects malformed search fields before rendering %j', payload => {
    expect(() => mapDeepSeekToolsSearch(payload)).toThrow(expect.objectContaining({ code: 'WEB_PROVIDER_ERROR' }))
  })

  it('dispatches search before native route validation with the run token and no model field', async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => json(searchResponse()))
    vi.stubGlobal('fetch', fetchMock)
    const config = options()
    if (config.webTools === undefined) throw new Error('missing tools fixture')
    const p = new HostedSearchProvider(() => ({ ...config, webTools: {
      ...config.webTools!, originalQuestion: '😀'.repeat(140),
    } }))
    const result = await p.search({ query: 'question', count: 3, maxResults: 3, route: { provider: 'wanglab-run-any', model: 'any-chat-model' } })
    expect(result.sources[0]?.url).toBe('https://a.test')
    expect(fetchMock).toHaveBeenCalledOnce()
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe(`${config.baseURL}/v1/tools/search`)
    expect(new Headers(init?.headers).get('authorization')).toBe('Bearer run-token')
    expect(init?.redirect).toBe('error')
    expect(JSON.parse(String(init?.body))).toEqual({
      query: 'question', count: 3, need_content: false, ori_question: '😀'.repeat(128),
    })
  })

  it('omits count when the model delegates to the administrator default', async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => json(searchResponse()))
    vi.stubGlobal('fetch', fetchMock)
    await new HostedSearchProvider(options).search({ query: 'question', maxResults: 20 })
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ query: 'question', need_content: false })
  })

  it.each([401, 429, 500, 504])('does not retry or start native search after HTTP %s', async status => {
    const fetchMock = vi.fn<typeof fetch>(async () => json({ error: { message: 'not copied' } }, { status }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(new HostedSearchProvider(options).search({ query: 'q' })).rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  it('rejects oversized streamed JSON before parsing it', async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => new Response(new ReadableStream({
      start(controller) { controller.enqueue(new Uint8Array(101)); controller.close() },
    })))
    vi.stubGlobal('fetch', fetchMock)
    const config = options()
    if (config.webTools === undefined) throw new Error('missing tools fixture')
    await expect(searchHostedTools({ ...config, webTools: { ...config.webTools, maxResponseBytes: 100 } }, 'run-token', { query: 'q' }))
      .rejects.toMatchObject({ code: 'WEB_RESPONSE_TOO_LARGE' })
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  it('bounds fetch Markdown without splitting a surrogate pair', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>(async () => json({ title: 'Page', content: 'a😀bc' })))
    const config = options()
    if (config.webTools === undefined) throw new Error('missing tools fixture')
    const result = await fetchHostedTools({ ...config, webTools: { ...config.webTools, maxBodyChars: 2 } }, 'run-token', { url: 'https://page.test/' })
    expect(result).toEqual({ url: 'https://page.test/', statusCode: 200, body: { kind: 'text', content: 'a' }, truncated: true })
  })

  it('does not contact the API after cancellation', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(searchHostedTools(options(), 'run-token', { query: 'q' }, AbortSignal.abort('stop')))
      .rejects.toMatchObject({ code: 'WEB_ABORTED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('rejects credential-bearing redirects before contacting the target', async () => {
    let targetCalls = 0
    const server = createServer((req, res) => {
      if (req.url === '/target') { targetCalls++; res.end('{}'); return }
      res.writeHead(302, { location: '/target' }); res.end()
    })
    await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
    try {
      const config = { ...options(), baseURL: `http://127.0.0.1:${(server.address() as AddressInfo).port}` }
      await expect(searchHostedTools(config, 'fixture-token', { query: 'q' })).rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
      expect(targetCalls).toBe(0)
    } finally {
      await new Promise<void>(resolve => server.close(() => resolve()))
    }
  })
})
