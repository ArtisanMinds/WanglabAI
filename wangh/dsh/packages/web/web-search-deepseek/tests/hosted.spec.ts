import { afterEach, describe, expect, it, vi } from 'vitest'
import { credentialRef } from '@deepseek-ai/dsh-credentials'
import { KNOWN_SESSION_EVENT_TYPES } from '@deepseek-ai/dsh-session'
import {
  HostedSearchProvider,
  wanglabSearchCredentialRef,
  mapHostedAnthropicResponse,
  mapHostedGeminiResponse,
  mapHostedResponsesResponse,
} from '@deepseek-ai/dsh-web-search-deepseek'
import type {
  HostedSearchProviderOptions,
  HostedSearchRoute,
} from '@deepseek-ai/dsh-web-search-deepseek'

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}

function options(route: HostedSearchRoute): HostedSearchProviderOptions {
  return {
    resolveCredential: () => Promise.resolve('signed-run-token'),
    credentialRef: credentialRef('WANGLAB_SEARCH_TEST'),
    resolveRoute: () => route,
    baseURL: 'https://wangh.test/relay/runs/run-1',
    apiVersion: '2023-06-01',
    maxTokens: 2048,
    maxUses: 4,
  }
}

function provider(route: HostedSearchRoute): HostedSearchProvider {
  return new HostedSearchProvider(() => options(route))
}

afterEach(() => vi.unstubAllGlobals())

describe('hosted protocol response mapping', () => {
  it('maps Anthropic native result blocks and citations', () => {
    expect(mapHostedAnthropicResponse({
      content: [
        {
          type: 'text',
          text: 'Claude answer',
          citations: [{ url: 'https://claude.test/a', cited_text: 'Claude citation' }],
        },
        {
          type: 'web_search_tool_result',
          content: [{ type: 'web_search_result', url: 'https://claude.test/a', title: 'Claude source' }],
        },
      ],
    })).toEqual({
      content: 'Claude answer',
      sources: [{ url: 'https://claude.test/a', title: 'Claude source', snippet: 'Claude citation' }],
      truncated: false,
    })
  })

  it('maps Responses URL annotations without requiring a custom JSON document', () => {
    expect(mapHostedResponsesResponse({
      output: [
        { type: 'web_search_call', status: 'completed' },
        {
          type: 'message',
          content: [{
            type: 'output_text',
            text: 'GPT answer',
            annotations: [{ type: 'url_citation', url: 'https://gpt.test/a', title: 'GPT source' }],
          }],
        },
      ],
    })).toEqual({
      content: 'GPT answer',
      sources: [{ url: 'https://gpt.test/a', title: 'GPT source' }],
      truncated: false,
    })
  })

  it('maps Gemini grounding chunks and support text', () => {
    expect(mapHostedGeminiResponse({
      candidates: [{
        content: { parts: [{ text: 'Gemini answer' }] },
        groundingMetadata: {
          groundingChunks: [{ web: { uri: 'https://gemini.test/a', title: 'Gemini source' } }],
          groundingSupports: [{
            segment: { text: 'Gemini citation' },
            groundingChunkIndices: [0],
          }],
        },
      }],
    })).toEqual({
      content: 'Gemini answer',
      sources: [{ url: 'https://gemini.test/a', title: 'Gemini source', snippet: 'Gemini citation' }],
      truncated: false,
    })
  })

  it.each([
    ['Anthropic Messages', () => mapHostedAnthropicResponse({ content: [{ type: 'text', text: 'No search' }] })],
    ['OpenAI Responses', () => mapHostedResponsesResponse({ output: [{ type: 'message', content: [] }] })],
    ['Gemini', () => mapHostedGeminiResponse({ candidates: [{ content: { parts: [] } }] })],
  ])('declines the %s native route when its response contains no search proof', (_label, map) => {
    expect(map).toThrow(expect.objectContaining({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' }))
  })
})

describe('HostedSearchProvider request routing', () => {
  it('uses the deterministic per-run credential reference shared with WangH', () => {
    // Keep this assertion independent of a hand-copied digest while still
    // proving the public helper emits a valid scoped reference.
    expect(wanglabSearchCredentialRef('run-1')).toMatch(/^WANGLAB_SEARCH_[0-9A-F]{24}$/u)
    expect(wanglabSearchCredentialRef('run-1')).toBe(wanglabSearchCredentialRef('run-1'))
    expect(wanglabSearchCredentialRef('run-1')).not.toBe(wanglabSearchCredentialRef('run-2'))
  })

  it('keeps its diagnostic request event readable after a worker switch', () => {
    expect(KNOWN_SESSION_EVENT_TYPES.has('web/hosted-search-request')).toBe(true)
  })

  it('sends Anthropic Messages native web search for the exact Claude route', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      content: [{ type: 'web_search_tool_result', content: [] }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'anthropic-messages', family: 'anthropic', model: 'claude-4', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'claude-4' },
    })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://wangh.test/relay/runs/run-1/messages')
    expect(JSON.parse(init.body as string)).toMatchObject({
      model: 'claude-4',
      tools: [{ type: 'web_search_20260318', name: 'web_search', max_uses: 4 }],
    })
  })

  it('lets the runtime use its neutral fallback when Messages returns no native search block', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      content: [{ type: 'text', text: 'The relay ignored the native search tool.' }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'anthropic-messages',
      family: 'anthropic',
      model: 'claude-4',
      usesRunModel: true,
    }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'claude-4', protocol: 'anthropic-messages' },
    })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
  })

  it('declines DeepSeek Chat Completions so the neutral provider can search', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'openai-completions',
      family: 'deepseek',
      model: 'deepseek-v4-flash',
      usesRunModel: true,
    }).search({
      query: 'news',
      route: {
        provider: 'wanglab-run-1',
        model: 'deepseek-v4-flash',
        protocol: 'openai-completions',
      },
    })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('sends Responses native web search without forcing reasoning effort or schema output', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      output: [{ type: 'web_search_call', status: 'completed' }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'openai-responses', family: 'openai', model: 'gpt-5', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'gpt-5' },
    })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    const body = JSON.parse(init.body as string) as Record<string, unknown>
    expect(url).toBe('https://wangh.test/relay/runs/run-1/responses')
    expect(body).toMatchObject({ model: 'gpt-5', tools: [{ type: 'web_search' }], store: false })
    expect(body).not.toHaveProperty('reasoning')
    expect(body).not.toHaveProperty('text')
  })

  it('sends Gemini googleSearch through its v1beta native endpoint', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      candidates: [{ groundingMetadata: { groundingChunks: [] } }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'google-generative-ai', family: 'google', model: 'gemini-2.5-pro', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'gemini-2.5-pro' },
    })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://wangh.test/relay/runs/run-1/v1beta/models/gemini-2.5-pro:generateContent')
    expect(JSON.parse(init.body as string)).toMatchObject({
      tools: [{ googleSearch: {} }],
      contents: [{ role: 'user', parts: [{ text: 'Search the web for: news' }] }],
    })
  })

  it('uses a signed administrator search model when the conversation protocol has no hosted search', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      output: [{ type: 'web_search_call', status: 'completed' }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'openai-responses', family: 'openai', model: 'fallback-gpt', usesRunModel: false }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'selected-chat', protocol: 'openai-completions' },
    })
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(JSON.parse(init.body as string)).toMatchObject({
      model: 'fallback-gpt',
      tools: [{ type: 'web_search' }],
    })
  })

  it('declines a non-hosted protocol before dispatch', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({ protocol: 'openai-completions', family: 'custom', model: 'chat', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'chat' },
    })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
