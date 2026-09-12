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
  it('returns a native server-tool error without presenting an empty successful search', () => {
    expect(() => mapHostedAnthropicResponse({ content: [{
      type: 'web_search_tool_result',
      content: { type: 'web_search_tool_result_error', error_code: 'too_many_requests' },
    }] })).toThrow(expect.objectContaining({ code: 'WEB_PROVIDER_ERROR' }))
  })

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
      output_text: 'GPT answer',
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

  it('preserves an upstream Responses failure instead of reporting unsupported search', () => {
    expect(() => mapHostedResponsesResponse({
      status: 'failed', error: { message: 'Native web search is temporarily unavailable' }, output: [],
    })).toThrow(expect.objectContaining({
      code: 'WEB_PROVIDER_ERROR', message: 'Native web search is temporarily unavailable',
    }))
  })

  it('distinguishes an exhausted search budget from an unsupported search protocol', () => {
    expect(() => mapHostedResponsesResponse({
      status: 'incomplete', incomplete_details: { reason: 'max_output_tokens' }, output: [],
    })).toThrow(expect.objectContaining({
      code: 'WEB_PROVIDER_ERROR', message: 'Hosted Responses search did not finish: max_output_tokens',
    }))
    expect(mapHostedResponsesResponse({
      status: 'incomplete', incomplete_details: { reason: 'max_output_tokens' },
      output: [{ type: 'web_search_call', status: 'completed', action: {
        sources: [{ url: 'https://search.test/source', title: 'Source' }],
      } }],
    })).toEqual({ sources: [{ url: 'https://search.test/source', title: 'Source' }], truncated: true })
  })

  it('maps Gemini grounding chunks and support text', () => {
    expect(mapHostedGeminiResponse({
      candidates: [{
        content: { parts: [{ text: 'Internal reasoning', thought: true }, { text: 'Gemini answer' }] },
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
    {},
    { groundingChunks: [] },
    { webSearchQueries: ['', '  ', null] },
    { groundingChunks: [{ retrievedContext: { uri: 'https://private.test/document' } }] },
    { groundingChunks: [{ web: { uri: 'file:///document' } }] },
  ])('declines Gemini grounding metadata without a search query or web source: %j', (groundingMetadata) => {
    expect(() => mapHostedGeminiResponse({
      candidates: [{ content: { parts: [{ text: 'Ungrounded answer' }] }, groundingMetadata }],
    })).toThrow(expect.objectContaining({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' }))
  })

  it('accepts a Gemini search that reports an executed query without finding sources', () => {
    expect(mapHostedGeminiResponse({
      candidates: [{
        content: { parts: [{ text: 'No results found.' }] },
        groundingMetadata: { webSearchQueries: ['rare query'], groundingChunks: [] },
      }],
    })).toEqual({ content: 'No results found.', sources: [], truncated: false })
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
      tools: [{ type: 'web_search_20250305', name: 'web_search', max_uses: 4 }],
    })
  })

  it('resumes paused Messages with complete native content and combines sources across requests', async () => {
    const route: HostedSearchRoute = {
      protocol: 'anthropic-messages', family: 'anthropic', model: 'managed-claude', usesRunModel: true,
    }
    const firstContent = [
      { type: 'thinking', thinking: 'Search reasoning', signature: 'opaque-thinking-signature' },
      { type: 'server_tool_use', id: 'search-1', name: 'web_search', input: { query: 'news' } },
      {
        type: 'web_search_tool_result', tool_use_id: 'search-1',
        content: [{
          type: 'web_search_result', url: 'https://news.test/first', title: 'First', encrypted_content: 'opaque-search-result',
        }],
      },
      { type: 'text', text: 'First result.' },
    ]
    const secondContent = [
      { type: 'server_tool_use', id: 'search-2', name: 'web_search', input: { query: 'related news' } },
    ]
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ model: 'claude-resolved', stop_reason: 'pause_turn', content: firstContent }))
      .mockResolvedValueOnce(jsonResponse({ model: 'claude-resolved', stop_reason: 'pause_turn', content: secondContent }))
      .mockResolvedValueOnce(jsonResponse({ stop_reason: 'end_turn', content: [
        {
          type: 'web_search_tool_result', tool_use_id: 'search-2',
          content: [{ type: 'web_search_result', url: 'https://news.test/second', title: 'Second' }],
        },
        {
          type: 'text', text: 'Final answer.',
          citations: [{ url: 'https://news.test/first', cited_text: 'First citation' }],
        },
      ] }))
    vi.stubGlobal('fetch', fetchMock)
    const recordRequest = vi.fn<NonNullable<HostedSearchProviderOptions['recordRequest']>>()
    const resolveCredential = vi.fn(() => Promise.resolve('signed-run-token'))
    const resolveRoute = vi.fn(() => route)
    const configured = new HostedSearchProvider(() => ({ ...options(route), recordRequest, resolveCredential, resolveRoute }))
    const controller = new AbortController()
    const result = await configured.search({
      query: 'news', route: { provider: 'wanglab-run-1', model: 'managed-claude', protocol: 'anthropic-messages' },
    }, controller.signal)

    expect(result).toEqual({
      content: 'First result.\n\nFinal answer.',
      sources: [
        { url: 'https://news.test/first', title: 'First', snippet: 'First citation' },
        { url: 'https://news.test/second', title: 'Second' },
      ],
      truncated: false,
    })
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(resolveCredential).toHaveBeenCalledTimes(1)
    expect(resolveRoute).toHaveBeenCalledTimes(1)
    const bodies = fetchMock.mock.calls.map(([, init]) => JSON.parse(init?.body as string) as { messages: unknown[] })
    expect(bodies[1]).toEqual({ ...bodies[0], messages: [...bodies[0]!.messages, { role: 'assistant', content: firstContent }] })
    expect(bodies[2]).toEqual({ ...bodies[1], messages: [...bodies[1]!.messages, { role: 'assistant', content: secondContent }] })
    expect(recordRequest.mock.calls.map(([record]) => record.body)).toEqual(bodies)
    for (const [index, [url, init]] of fetchMock.mock.calls.entries()) {
      expect(url).toBe('https://wangh.test/relay/runs/run-1/messages')
      expect(init?.signal).toBe(controller.signal)
      expect(init?.redirect).toBe('error')
      expect(init?.headers).toMatchObject({ authorization: 'Bearer signed-run-token' })
      expect(bodies[index]).toMatchObject({ model: 'managed-claude', max_tokens: 2048 })
      expect(recordRequest.mock.invocationCallOrder[index]).toBeLessThan(fetchMock.mock.invocationCallOrder[index]!)
    }
  })

  it('surfaces a server-tool error in a paused Messages response without continuing', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({
      stop_reason: 'pause_turn',
      content: [{
        type: 'web_search_tool_result',
        content: { type: 'web_search_tool_result_error', error_code: 'too_many_requests' },
      }],
    }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'anthropic-messages', family: 'anthropic', model: 'claude-4', usesRunModel: true,
    }).search({ query: 'news' })).rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR', message: 'Native web search failed: too_many_requests' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it.each([undefined, []])('rejects paused Messages without resumable content: %j', async (content) => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ stop_reason: 'pause_turn', content }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'anthropic-messages', family: 'anthropic', model: 'claude-4', usesRunModel: true,
    }).search({ query: 'news' })).rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('propagates a continuation HTTP failure instead of returning earlier search results', async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({
        stop_reason: 'pause_turn', content: [{ type: 'web_search_tool_result', content: [] }],
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ error: { message: 'Continuation rejected' } }), { status: 429 }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'anthropic-messages', family: 'anthropic', model: 'claude-4', usesRunModel: true,
    }).search({ query: 'news' })).rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR', message: 'Continuation rejected' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('stops before a continuation when the caller aborts after reading paused content', async () => {
    const controller = new AbortController()
    const response = jsonResponse({})
    vi.spyOn(response, 'json').mockImplementation(async () => {
      controller.abort(new Error('Caller cancelled'))
      return { stop_reason: 'pause_turn', content: [{ type: 'server_tool_use', name: 'web_search' }] }
    })
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(response)
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'anthropic-messages', family: 'anthropic', model: 'claude-4', usesRunModel: true,
    }).search({ query: 'news' }, controller.signal)).rejects.toMatchObject({ code: 'WEB_ABORTED' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('keeps the caller deadline signal while waiting for resumed Messages', async () => {
    const controller = new AbortController()
    const reason = new DOMException('Search deadline expired', 'TimeoutError')
    const started = Promise.withResolvers<undefined>()
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({
        stop_reason: 'pause_turn', content: [{ type: 'server_tool_use', name: 'web_search' }],
      }))
      .mockImplementationOnce((_url, init) => {
        expect(init?.signal).toBe(controller.signal)
        started.resolve(undefined)
        return new Promise<Response>((_resolve, reject) => {
          controller.signal.addEventListener('abort', () => { reject(reason) }, { once: true })
        })
      })
    vi.stubGlobal('fetch', fetchMock)
    const failed = expect(provider({
      protocol: 'anthropic-messages', family: 'anthropic', model: 'claude-4', usesRunModel: true,
    }).search({ query: 'news' }, controller.signal)).rejects.toMatchObject({ code: 'WEB_ABORTED', cause: reason })
    await started.promise
    controller.abort(reason)
    await failed
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('reports unsupported native search when Messages returns no search block', async () => {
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

  it('uses DeepSeek Messages search while chatting with the same model over Completions', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      content: [{ type: 'web_search_tool_result', content: [] }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'anthropic-messages', family: 'deepseek', model: 'deepseek-v4-flash', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'deepseek-v4-flash', protocol: 'openai-completions' },
    })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://wangh.test/relay/runs/run-1/messages')
    expect(JSON.parse(init.body as string)).toMatchObject({
      model: 'deepseek-v4-flash', tools: [{ type: 'web_search_20250305', name: 'web_search' }],
    })
  })

  it('rejects using the DeepSeek protocol exception for a different model', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({ protocol: 'anthropic-messages', family: 'deepseek', model: 'another-model', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'deepseek-v4-flash', protocol: 'openai-completions' },
    })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('declines DeepSeek Chat Completions before issuing a provider request', async () => {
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

  it.each(['openai', 'deepseek'])('sends %s Responses native web search without forcing reasoning effort or schema output', async (family) => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      output: [{ type: 'web_search_call', status: 'completed' }],
    })))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'openai-responses', family, model: 'managed-model', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'managed-model', protocol: 'openai-responses' },
    })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    const body = JSON.parse(init.body as string) as Record<string, unknown>
    expect(url).toBe('https://wangh.test/relay/runs/run-1/responses')
    expect(body).toMatchObject({
      model: 'managed-model', tools: [{ type: 'web_search' }], store: false,
      instructions: 'Use web search and return a concise answer with up to 4 citeable sources.', input: 'news',
      tool_choice: 'required', include: ['web_search_call.action.sources'],
    })
    expect(body).not.toHaveProperty('reasoning')
    expect(body).not.toHaveProperty('text')
  })

  it('puts Grok search instructions into system input and preserves Responses storage and sources options', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({
      output: [{ type: 'web_search_call', status: 'completed' }],
    }))
    vi.stubGlobal('fetch', fetchMock)
    await provider({ protocol: 'openai-responses', family: 'xai', model: 'grok-4.6', usesRunModel: true }).search({
      query: 'news', maxResults: 3, route: { provider: 'wanglab-run-1', model: 'grok-4.6' },
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('https://wangh.test/relay/runs/run-1/responses')
    const body: unknown = JSON.parse(init?.body as string)
    expect(body).toMatchObject({
      model: 'grok-4.6',
      input: [
        { role: 'system', content: 'Use web search and return a concise answer with up to 3 citeable sources.' },
        { role: 'user', content: 'news' },
      ],
      tools: [{ type: 'web_search' }], tool_choice: 'required', store: false,
      include: ['web_search_call.action.sources'], max_output_tokens: 2048,
    })
    expect(body).not.toHaveProperty('instructions')
  })

  it('sends Gemini googleSearch through its v1beta native endpoint', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({
      candidates: [{ groundingMetadata: { webSearchQueries: ['news'], groundingChunks: [] } }],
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

  it('rejects a different search model instead of silently changing the conversation route', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({ protocol: 'openai-responses', family: 'openai', model: 'fallback-gpt', usesRunModel: false }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'selected-chat', protocol: 'openai-completions' },
    })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('executes Kimi built-in search by returning arguments and preserving its reasoning message', async () => {
    const assistant = {
      role: 'assistant', content: null, reasoning_content: 'Search before answering.',
      tool_calls: [{ id: 'search-1', type: 'builtin_function', function: {
        name: '$web_search', arguments: '{ "query": "news", "usage": {"total_tokens": 123} }',
      } }],
    }
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ choices: [{ finish_reason: 'tool_calls', message: assistant }] }))
      .mockResolvedValueOnce(jsonResponse({ choices: [{ finish_reason: 'stop', message: {
        role: 'assistant', content: 'Latest news from Kimi.', reasoning_content: 'Private reasoning.',
      } }] }))
    vi.stubGlobal('fetch', fetchMock)
    const response = await provider({
      protocol: 'openai-completions', family: 'moonshotai', model: 'Kimi alias', usesRunModel: true,
    }).search({ query: 'news', route: { provider: 'wanglab-run-1', model: 'Kimi alias', protocol: 'openai-completions' } })
    expect(response).toEqual({ content: 'Latest news from Kimi.', sources: [], truncated: false })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const [url, initial] = fetchMock.mock.calls[0]!
    const [, continuation] = fetchMock.mock.calls[1]!
    const first = JSON.parse(initial!.body as string)
    const next = JSON.parse(continuation!.body as string)
    expect(url).toBe('https://wangh.test/relay/runs/run-1/chat/completions')
    expect(first).toMatchObject({
      model: 'Kimi alias', tools: [{ type: 'builtin_function', function: { name: '$web_search' } }],
    })
    expect(next.tools).toEqual(first.tools)
    expect(next.model).toBe('Kimi alias')
    expect(next.messages.slice(1)).toEqual([assistant, {
      role: 'tool', tool_call_id: 'search-1', name: '$web_search', content: assistant.tool_calls[0]!.function.arguments,
    }])
    expect(first).not.toHaveProperty('reasoning_effort')
  })

  it('stops Kimi native search at its configured call limit', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockImplementation(async () => jsonResponse({ choices: [{
      finish_reason: 'tool_calls', message: { role: 'assistant', tool_calls: [{
        id: 'search-loop', function: { name: '$web_search', arguments: '{}' },
      }] },
    }] }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({
      protocol: 'openai-completions', family: 'moonshotai', model: 'kimi-k3', usesRunModel: true,
    }).search({ query: 'news' })).rejects.toMatchObject({ code: 'WEB_PROVIDER_ERROR' })
    expect(fetchMock).toHaveBeenCalledTimes(5)
  })

  it('sends Zhipu native search options and maps its returned web_search sources', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({
      choices: [{ finish_reason: 'stop', message: { content: 'GLM answer' } }],
      web_search: [{ link: 'https://source.test/one', title: 'Source', content: 'Excerpt', publish_date: '2026-09-10' }],
    }))
    vi.stubGlobal('fetch', fetchMock)
    const response = await provider({
      protocol: 'openai-completions', family: 'zai', model: 'GLM alias', usesRunModel: true,
    }).search({ query: 'news', maxResults: 3 })
    expect(response).toEqual({ content: 'GLM answer', sources: [{
      url: 'https://source.test/one', title: 'Source', snippet: 'Excerpt', publishedAt: '2026-09-10',
    }], truncated: false })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('https://wangh.test/relay/runs/run-1/chat/completions')
    expect(JSON.parse(init!.body as string)).toMatchObject({
      model: 'GLM alias', tools: [{ type: 'web_search', web_search: {
        enable: true, search_engine: 'search_std', search_query: 'news', search_result: true, count: 3,
      } }],
    })
  })

  it.each(['moonshotai', 'zai'])('rejects %s responses that ignored native search', async (family) => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({
      choices: [{ finish_reason: 'stop', message: { content: 'Ungrounded answer' } }],
    })))
    await expect(provider({
      protocol: 'openai-completions', family, model: 'model', usesRunModel: true,
    }).search({ query: 'news' })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
  })

  it.each(['openai', 'custom'])('declines %s ordinary Chat Completions before dispatch', async (family) => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(provider({ protocol: 'openai-completions', family, model: 'chat', usesRunModel: true }).search({
      query: 'news',
      route: { provider: 'wanglab-run-1', model: 'chat' },
    })).rejects.toMatchObject({ code: 'WEB_SEARCH_ROUTE_UNSUPPORTED' })
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
