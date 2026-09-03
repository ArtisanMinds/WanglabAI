import { copyFile, mkdir, mkdtemp, rm, symlink } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'

interface ProviderOptions {
  endpoint: string
  numResults: number
  contextMaxCharacters: number
  maxResponseBytes: number
  timeoutMs: number
}

interface SearchModule {
  Config: new (value: Record<string, unknown>) => { timeoutMs: number }
  WANGLAB_MCP_SEARCH_TIMEOUT_MS: number
  WanglabMcpSearchProvider: new (options: ProviderOptions) => {
    search(request: { query: string }, signal?: AbortSignal): Promise<unknown>
  }
}

const dshRoot = fileURLToPath(new URL('../', import.meta.url))
const runtimeSource = fileURLToPath(new URL('../../runtime/wanglab-search-provider.mjs', import.meta.url))
let fixtureRoot: string
let searchModule: SearchModule

const options = (timeoutMs: number) => ({
  endpoint: 'https://search.test/mcp',
  numResults: 8,
  contextMaxCharacters: 12_000,
  maxResponseBytes: 256 * 1024,
  timeoutMs,
})

function searchResponse(): Response {
  const text = [
    'Title: Example result',
    'URL: https://example.com/news',
    'Published: 2026-08-24',
    'Highlights:',
    'Current reporting.',
  ].join('\n')
  return new Response(`event: message\ndata: ${JSON.stringify({
    result: { content: [{ type: 'text', text }] },
  })}\n\n`, {
    status: 200,
    headers: { 'content-type': 'text/event-stream' },
  })
}

function emptySearchResponse(): Response {
  return new Response(`event: message\ndata: ${JSON.stringify({
    result: { content: [{ type: 'text', text: 'No results found.' }] },
  })}\n\n`, {
    status: 200,
    headers: { 'content-type': 'text/event-stream' },
  })
}

function abortingFetch(): typeof fetch {
  return vi.fn((_url: string | URL | Request, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
    const signal = init?.signal
    if (signal === undefined || signal === null) throw new Error('search request must carry a signal')
    signal.addEventListener('abort', () => {
      reject(signal.reason instanceof Error ? signal.reason : new Error('search aborted'))
    }, { once: true })
  }))
}

beforeAll(async () => {
  fixtureRoot = await mkdtemp(join(tmpdir(), 'wanglab-search-provider-'))
  const scope = join(fixtureRoot, 'node_modules/@deepseek-ai')
  await mkdir(scope, { recursive: true })
  for (const [name, source] of [
    ['schemastery', join(dshRoot, 'vendor/schemastery')],
    ['dsh-web', join(dshRoot, 'packages/web/web')],
    ['dsh-timeout', join(dshRoot, 'packages/util/timeout')],
  ] as const) {
    await symlink(source, join(scope, name), 'dir')
  }
  const fixtureModule = join(fixtureRoot, 'wanglab-search-provider.mjs')
  await copyFile(runtimeSource, fixtureModule)
  searchModule = await import(/* @vite-ignore */ pathToFileURL(fixtureModule).href) as SearchModule
})

afterAll(async () => {
  await rm(fixtureRoot, { recursive: true, force: true })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Wanglab MCP search deadline', () => {
  it('defaults below the outer DSH tool-call budget', () => {
    expect(new searchModule.Config({}).timeoutMs).toBe(searchModule.WANGLAB_MCP_SEARCH_TIMEOUT_MS)
    expect(searchModule.WANGLAB_MCP_SEARCH_TIMEOUT_MS).toBe(25_000)
  })

  it('classifies its own deadline as WEB_SEARCH_TIMEOUT', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', abortingFetch())
    const search = new searchModule.WanglabMcpSearchProvider(options(25)).search({ query: 'news' })
    const rejection = expect(search).rejects.toMatchObject({
      code: 'WEB_SEARCH_TIMEOUT',
      message: 'MCP search timed out after 25ms',
    })

    await vi.advanceTimersByTimeAsync(25)

    await rejection
  })

  it('keeps caller cancellation distinct from its own deadline', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', abortingFetch())
    const controller = new AbortController()
    const search = new searchModule.WanglabMcpSearchProvider(options(25_000)).search(
      { query: 'news' },
      controller.signal,
    )
    const rejection = expect(search).rejects.toMatchObject({ code: 'WEB_ABORTED' })

    controller.abort(new Error('caller stopped'))

    await rejection
  })

  it('returns one successful MCP response without another request', async () => {
    const fetcher = vi.fn().mockResolvedValue(searchResponse())
    vi.stubGlobal('fetch', fetcher)

    await expect(new searchModule.WanglabMcpSearchProvider(options(25_000)).search({ query: 'news' }))
      .resolves.toMatchObject({
        sources: [{ url: 'https://example.com/news', title: 'Example result' }],
      })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('treats a valid empty MCP result as an empty search result', async () => {
    const fetcher = vi.fn().mockResolvedValue(emptySearchResponse())
    vi.stubGlobal('fetch', fetcher)

    await expect(new searchModule.WanglabMcpSearchProvider(options(25_000)).search({ query: 'news' }))
      .resolves.toEqual({ sources: [], truncated: false })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('does not repeat a failed transport request', async () => {
    const fetcher = vi.fn()
      .mockRejectedValue(new TypeError('fetch failed'))
    vi.stubGlobal('fetch', fetcher)

    await expect(new searchModule.WanglabMcpSearchProvider(options(25_000)).search({ query: 'news' }))
      .rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('returns a provider error for rate limiting without a hidden retry', async () => {
    const fetcher = vi.fn()
      .mockResolvedValue(new Response(null, {
        status: 429,
        headers: { 'retry-after': '1' },
      }))
    vi.stubGlobal('fetch', fetcher)

    await expect(new searchModule.WanglabMcpSearchProvider(options(25_000)).search({ query: 'news' }))
      .rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('returns a provider error for a server failure without a hidden retry', async () => {
    const fetcher = vi.fn()
      .mockResolvedValue(new Response(null, { status: 503 }))
    vi.stubGlobal('fetch', fetcher)

    await expect(new searchModule.WanglabMcpSearchProvider(options(25_000)).search({ query: 'news' }))
      .rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })
})
