/** Route-bound search through the real Loader, agent loop, and web tool. */
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import Loader, { type ModuleLoaderV2 } from '@deepseek-ai/cordis-plugin-loader'
import Include from '@deepseek-ai/cordis-plugin-include'
import AgentLoop from '@deepseek-ai/dsh-agent-loop'
import { mountAgentLoopTestDependencies } from '@deepseek-ai/dsh-agent-loop-testkit'
import { createLaunchEnvironmentSnapshot } from '@deepseek-ai/dsh-launch-environment'
import { SessionId } from '@deepseek-ai/dsh-session'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import WebRuntime from '@deepseek-ai/dsh-web'
import * as ToolWeb from '@deepseek-ai/dsh-tool-web'
import * as LlmPiAi from '@deepseek-ai/dsh-llm-pi-ai'
import { MockAdapter, textResponse, toolCallResponse } from '../../../core/agent-loop/tests/mock-adapter.ts'
import { anthropicFrame, anthropicMessageStart, anthropicTextEvents, closeMockServers, mockServer } from '../../../llm/llm-pi-ai/tests/mock-server.ts'
import * as Search from '../src/index.ts'
import DeepSeekAuth from '@deepseek-ai/dsh-deepseek-auth'

const disposers: (() => Promise<void>)[] = []
afterEach(async () => {
  for (const dispose of disposers.splice(0).reverse()) await dispose()
  await closeMockServers()
  vi.unstubAllGlobals()
})

/** Load the same pinned search provider used by WangH, without external calls. */
async function boot(grantCredential: boolean, usesRunModel = true, child: {
  enabled?: boolean; claim?: boolean; tools?: ('search' | 'fetch')[]; fetch?: boolean; apiOnly?: boolean; claudeURL?: string
  claudeModel?: string
} = {}) {
  const root = await mkdtemp(join(tmpdir(), 'dsh-hosted-search-'))
  const configPath = join(root, 'cordis.yml')
  const routeId = `search-run${child.enabled ? '-flash' : ''}`
  const provider = `wanglab-run-${routeId}`
  const model = child.claudeURL === undefined ? 'deepseek-flash' : child.claudeModel ?? 'claude-sonnet-5-5'
  await writeFile(configPath, [
    '- name: test-agent-services',
    '- name: test-agent-loop',
    '  config:',
    '    agents: []',
    "- name: '@deepseek-ai/dsh-web'",
    '  config:',
    '    searchProvider: model-hosted',
    '    fetchProvider: model-hosted',
    '- name: test-http-fetch',
    "- name: '@deepseek-ai/dsh-deepseek-auth'",
    "- name: '@deepseek-ai/dsh-web-search-deepseek'",
    "- name: '@deepseek-ai/dsh-tool-web'",
    '  config:',
    `    fetch: ${child.fetch === true}`,
    ...child.claudeURL === undefined ? [] : [
      "- name: '@deepseek-ai/dsh-llm-pi-ai'",
      '  config:',
      '    providers:',
      `      ${provider}:`,
      '        api: anthropic-messages',
      `        baseURL: ${JSON.stringify(child.claudeURL)}`,
      '        apiKeyEnv: CLAUDE_SEARCH_FIXTURE_KEY',
      `        models: [{ id: ${model} }]`,
    ],
    '',
  ].join('\n'))
  const token = ['fixture', Buffer.from(JSON.stringify({
    ...child.apiOnly ? {} : { search_protocol: 'anthropic-messages', search_model_id: model,
      search_family: child.claudeURL === undefined ? 'deepseek' : 'anthropic', search_uses_run_model: usesRunModel },
    ...child.tools === undefined ? {} : { web_tools: child.tools },
    ...child.enabled && child.claim !== false ? { search_child_model_id: 'Authorized Flash Alias' } : {},
  })).toString('base64url'), 'fixture'].join('.')
  const ctx = new Context()
  disposers.push(async () => { await ctx.fiber.dispose(); await rm(root, { recursive: true, force: true }) })
  ctx.provide('launchEnvironment', createLaunchEnvironmentSnapshot([{ source: 'process', values: {
    AGENT_HARNESS_GATEWAY_URL: 'https://wangh.test', DEEPSEEK_API_KEY: 'official-key-never-used',
    CLAUDE_SEARCH_FIXTURE_KEY: 'fixture-claude-key',
    ...grantCredential ? { [Search.wanglabSearchCredentialRef(routeId)]: token } : {},
    ...child.enabled ? { [Search.wanglabSearchCredentialRef('search-run')]: 'parent-token-must-not-be-reused' } : {},
  } }]))
  ctx.baseUrl = pathToFileURL(root).href + '/'
  await ctx.plugin(Loader)
  ctx.loader.builtins.include = Include
  const httpCalls: string[] = []
  const modules = new Map<string, unknown>([
    ['test-agent-services', { name: 'test-agent-services', apply: mountAgentLoopTestDependencies }],
    ['test-agent-loop', AgentLoop],
    ['@deepseek-ai/dsh-web', WebRuntime],
    ['@deepseek-ai/dsh-web-search-deepseek', Search],
    ['@deepseek-ai/dsh-deepseek-auth', DeepSeekAuth],
    ['@deepseek-ai/dsh-tool-web', ToolWeb],
    ['@deepseek-ai/dsh-llm-pi-ai', LlmPiAi],
    ['test-http-fetch', { name: 'test-http-fetch', inject: ['web'], apply: (c: Context) => {
      c.web.registerFetchProvider({ id: 'http', available: () => true, fetch: async request => {
        httpCalls.push(request.url)
        return { url: request.url, statusCode: 200, body: { kind: 'text', content: 'HTTP page' }, truncated: false }
      } })
    } }],
  ])
  const internal: ModuleLoaderV2 = {
    version: 'v2', loadCache: new Map(),
    import: async specifier => {
      if (!modules.has(specifier)) throw new Error(`unexpected Loader import: ${specifier}`)
      return modules.get(specifier)
    },
    register(): never { throw new Error('unexpected module hook registration') },
    getOrCreateModuleJob(): never { throw new Error('unexpected module job creation') },
    resolveSync(): never { throw new Error('unexpected synchronous resolution') },
    load(): never { throw new Error('unexpected module load') },
  }
  ctx.loader.internal = internal
  await ctx.loader.create({ name: 'cordis:include', config: { path: pathToFileURL(configPath).href } })
  await ctx.loader.await()
  for (const entry of ctx.loader.entries()) await entry.fiber?.await()
  const adapter = new MockAdapter([
    child.fetch ? toolCallResponse('fetch', 'web_fetch', { url: 'https://page.test/' })
      : toolCallResponse('search', 'web_search', { queries: ['WangH search'] }), textResponse('Search finished'),
  ])
  if (child.claudeURL === undefined) ctx.llm.registerAdapter([provider], adapter)
  const handle = await ctx.agents.create({
    sessionId: SessionId('hosted-search'),
    agentOptions: { provider, model },
  })
  return { agent: handle.agent, adapter, token, httpCalls }
}

async function run(agent: Awaited<ReturnType<typeof boot>>['agent']) {
  agent.followup(createUserMessage({ content: [{ type: 'text', text: 'Search now' }], source: { kind: 'user' } }))
  await agent.whenIdle()
  return agent.session.snapshotEvents()
}

describe('WangH hosted search registration in cordis.yml', () => {
  it.each([
    { model: 'claude-opus-5-5', relay: true, strict: true },
    { model: 'claude-sonnet-5-5', relay: true, strict: true },
    { model: 'claude-sonnet-4-6', relay: true, strict: true },
    { model: 'claude-fable-5-2', relay: true, strict: true },
    { model: 'claude-sonnet-5-5', relay: false, strict: false },
  ])('sends $model search over Messages (relay $relay, strict $strict)', async ({ model, relay, strict }) => {
    const query = 'Claude release notes'
    const emptyCallId = 'toolu_empty_search'
    const callId = 'toolu_claude_search'
    const searchCall = (id: string, partialJson: string[]) => ({ events: [
      anthropicMessageStart,
      anthropicFrame({ type: 'content_block_start', index: 0,
        content_block: { type: 'tool_use', id, name: 'web_search', input: {} } }),
      ...partialJson.map(partial_json => anthropicFrame({
        type: 'content_block_delta', index: 0, delta: { type: 'input_json_delta', partial_json },
      })),
      anthropicFrame({ type: 'content_block_stop', index: 0 }),
      anthropicFrame({ type: 'message_delta', delta: { stop_reason: 'tool_use' }, usage: { output_tokens: 1 } }),
      anthropicFrame({ type: 'message_stop' }),
    ] })
    const upstream = await mockServer([
      ...strict ? [] : [searchCall(emptyCallId, ['{}'])],
      searchCall(callId, [JSON.stringify(strict ? { queries: [query], count: null } : { queries: [query] })]),
      { events: anthropicTextEvents },
    ])
    const realFetch = globalThis.fetch
    const search = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({
      results: [{ url: 'https://release.test/notes', title: 'Release notes', snippet: 'Source excerpt' }],
    })))
    vi.stubGlobal('fetch', (...args: Parameters<typeof fetch>) => String(args[0]).startsWith(upstream.url)
      ? realFetch(...args) : search(...args))

    const basePath = relay ? '/api/v1/wanglab/agents/relay' : ''
    const { agent } = await boot(true, true, {
      claudeURL: upstream.url + basePath, claudeModel: model, tools: ['search', 'fetch'], fetch: true,
    })
    const events = await run(agent)

    expect(upstream.paths).toEqual(Array(strict ? 2 : 3).fill(`${basePath}/v1/messages?beta=true`))
    expect(upstream.requests[0]).toMatchObject({ model, tools: expect.arrayContaining([
      expect.objectContaining({ name: 'web_search', input_schema: expect.objectContaining({
        type: 'object', required: strict ? ['queries', 'count'] : [], properties: expect.objectContaining({
          count: expect.objectContaining({ [strict ? 'anyOf' : 'oneOf']: expect.arrayContaining([
            expect.objectContaining({ type: 'integer' }), { type: 'null' },
          ]) }),
          queries: expect.objectContaining({
            type: 'array', items: { type: 'string' },
            description: expect.stringContaining('{"queries":["your search terms"]}'),
          }),
        }),
      }) }),
    ]) })
    const firstRequest = upstream.requests[0] as { tools: { name: string; strict?: boolean; input_schema: unknown }[] }
    const searchTool = firstRequest.tools.find(tool => tool.name === 'web_search')
    const fetchTool = firstRequest.tools.find(tool => tool.name === 'web_fetch')
    expect(fetchTool).toBeDefined()
    expect(fetchTool).not.toHaveProperty('strict')
    if (strict) {
      expect(searchTool).toMatchObject({ strict: true, input_schema: {
        additionalProperties: false, required: ['queries', 'count'], properties: {
          queries: { minItems: 1 },
          count: { anyOf: [expect.objectContaining({ type: 'integer' }), { type: 'null' }] },
        },
      } })
    } else {
      expect(searchTool).not.toHaveProperty('strict')
      expect(searchTool).not.toHaveProperty('input_schema.properties.queries.minItems')
    }
    expect(upstream.requests[0]).not.toHaveProperty('tool_choice')
    if (!strict) {
      expect(upstream.requests[1]).toMatchObject({ messages: expect.arrayContaining([expect.objectContaining({
        role: 'user', content: expect.arrayContaining([expect.objectContaining({
          type: 'tool_result', tool_use_id: emptyCallId,
          content: expect.stringContaining('https://release.test/notes'),
        })]),
      })]) })
    }
    expect(search).toHaveBeenCalledTimes(strict ? 1 : 2)
    expect(search.mock.calls.map(([url]) => url)).toEqual(
      Array(strict ? 1 : 2).fill('https://wangh.test/api/v1/wanglab/agents/relay/runs/search-run/v1/tools/search'),
    )
    expect(search.mock.calls.map(([, request]) => JSON.parse(String(request?.body)).query))
      .toEqual(strict ? [query] : ['Search now', query])
    const lastRequest = upstream.requests.at(-1)
    expect(lastRequest).toMatchObject({ messages: expect.arrayContaining([expect.objectContaining({
      role: 'user', content: expect.arrayContaining([expect.objectContaining({ type: 'tool_result', tool_use_id: callId })]),
    })]) })
    expect(JSON.stringify(lastRequest)).toContain('https://release.test/notes')
    expect(events.some(event => event.type === 'web/hosted-search-request')).toBe(false)
  })

  it.each([false, true])('uses direct Search with no native-model identity and logs bounded summaries (child: %s)', async enabled => {
    const fetchMock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ results: [{
      url: 'https://result.test', title: 'Result', snippet: 'short', summary: 'long '.repeat(400),
      date: null, rerank_score: 2.5, authority: 3,
    }] })))
    vi.stubGlobal('fetch', fetchMock)
    const { agent, token } = await boot(true, false, { enabled, tools: ['search'], apiOnly: true })
    const events = await run(agent)
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls[0]?.[0]).toBe('https://wangh.test/api/v1/wanglab/agents/relay/runs/search-run/v1/tools/search')
    const result = events.find(event => event.type === 'tool/result')
    expect(JSON.stringify(result)).toContain('rerankScore')
    expect(JSON.stringify(result)).toContain('long ')
    expect(JSON.stringify(result)).not.toContain('long '.repeat(161))
    expect(events.some(event => event.type === 'web/hosted-search-request')).toBe(false)
    expect(JSON.stringify(events)).not.toContain(token)
  })

  it.each([undefined, ['search']] as const)('uses one HTTP fetch when Fetch has no capability (%j)', async tools => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { agent, httpCalls } = await boot(true, true, { fetch: true, ...tools === undefined ? {} : { tools: [...tools] } })
    const events = await run(agent)
    expect(httpCalls).toEqual(['https://page.test/'])
    expect(fetchMock).not.toHaveBeenCalled()
    expect(JSON.stringify(events.find(event => event.type === 'tool/result'))).toContain('HTTP page')
  })

  it.each([200, 500])('uses one authorized Fetch request and never HTTP after dispatch (HTTP %s)', async status => {
    const fetchMock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ title: 'Page', content: '# API page' }), { status }))
    vi.stubGlobal('fetch', fetchMock)
    const { agent, token, httpCalls } = await boot(true, false, { fetch: true, tools: ['fetch'], apiOnly: true })
    const events = await run(agent)
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls[0]?.[0]).toBe('https://wangh.test/api/v1/wanglab/agents/relay/runs/search-run/v1/tools/fetch')
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('authorization')).toBe(`Bearer ${token}`)
    expect(httpCalls).toEqual([])
    expect(JSON.stringify(events.find(event => event.type === 'tool/result'))).toContain(status === 200 ? '# API page' : 'HTTP 500')
  })

  it.each([false, true])('searches with the exact model through the relay and records the request (Flash child: %s)', async flashChild => {
    const fetchMock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ content: [{
      type: 'web_search_tool_result', content: [{
        type: 'web_search_result', url: 'https://result.test', title: 'Routed result',
      }],
    }] }), { status: 200, headers: { 'content-type': 'application/json' } }))
    vi.stubGlobal('fetch', fetchMock)
    const { agent, adapter, token } = await boot(true, true, { enabled: flashChild })
    const events = await run(agent)
    expect(fetchMock).toHaveBeenCalledOnce()
    const call = fetchMock.mock.calls[0]
    if (call === undefined || call[1] === undefined) throw new Error('Hosted search did not dispatch a request')
    const [endpoint, init] = call
    expect(endpoint).toBe('https://wangh.test/api/v1/wanglab/agents/relay/runs/search-run/messages')
    expect(new Headers(init?.headers).get('authorization')).toBe(`Bearer ${token}`)
    expect(JSON.parse(String(init?.body))).toMatchObject({ model: 'deepseek-flash' })
    expect(events.find(event => event.type === 'web/hosted-search-request')?.data).toMatchObject({
      protocol: 'anthropic-messages', family: 'deepseek', model: 'deepseek-flash', endpoint,
    })
    const result = events.find(event => event.type === 'tool/result')
    expect(JSON.stringify(result)).toContain('https://result.test')
    expect(JSON.stringify(result)).not.toContain('WEB_PROVIDER_UNAVAILABLE')
    expect(JSON.stringify(events)).not.toContain(token)
    expect(adapter.requests).toHaveLength(2)
    expect(agent.status).toBe('idle')
  })

  it.each([
    [false, true, 'WEB_PROVIDER_CREDENTIAL_MISSING'],
    [true, false, 'does not match the initiating parent or Flash child route'],
  ])('refuses child search without its own credential and signed child claim', async (grant, claim, message) => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { agent } = await boot(grant, true, { enabled: true, claim })
    const events = await run(agent)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(JSON.stringify(events.find(event => event.type === 'tool/result'))).toContain(message)
    expect(agent.status).toBe('idle')
  })

  it.each([
    [false, true, 'WEB_PROVIDER_CREDENTIAL_MISSING'],
    [true, false, 'WEB_SEARCH_ROUTE_UNSUPPORTED'],
  ])('does not fall back to the official search key when the signed route is unusable', async (grant, usesRunModel, code) => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { agent } = await boot(grant, usesRunModel)
    const events = await run(agent)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(JSON.stringify(events.find(event => event.type === 'tool/result'))).toContain(code)
    expect(agent.status).toBe('idle')
  })
})
