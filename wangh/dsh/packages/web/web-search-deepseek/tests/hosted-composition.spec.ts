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
import { MockAdapter, textResponse, toolCallResponse } from '../../../core/agent-loop/tests/mock-adapter.ts'
import * as Search from '../src/index.ts'

const disposers: (() => Promise<void>)[] = []
afterEach(async () => {
  for (const dispose of disposers.splice(0).reverse()) await dispose()
  vi.unstubAllGlobals()
})

/** Load the same pinned search provider used by WangH, without external calls. */
async function boot(grantCredential: boolean, usesRunModel = true, child: {
  enabled?: boolean; claim?: boolean; tools?: ('search' | 'fetch')[]; fetch?: boolean; apiOnly?: boolean
} = {}) {
  const root = await mkdtemp(join(tmpdir(), 'dsh-hosted-search-'))
  const configPath = join(root, 'cordis.yml')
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
    "- name: '@deepseek-ai/dsh-web-search-deepseek'",
    "- name: '@deepseek-ai/dsh-tool-web'",
    '  config:',
    `    fetch: ${child.fetch === true}`,
    '',
  ].join('\n'))
  const token = ['fixture', Buffer.from(JSON.stringify({
    ...child.apiOnly ? {} : { search_protocol: 'anthropic-messages', search_model_id: 'deepseek-flash',
      search_family: 'deepseek', search_uses_run_model: usesRunModel },
    ...child.tools === undefined ? {} : { web_tools: child.tools },
    ...child.enabled && child.claim !== false ? { search_child_model_id: 'Authorized Flash Alias' } : {},
  })).toString('base64url'), 'fixture'].join('.')
  const routeId = `search-run${child.enabled ? '-flash' : ''}`
  const provider = `wanglab-run-${routeId}`
  const ctx = new Context()
  disposers.push(async () => { await ctx.fiber.dispose(); await rm(root, { recursive: true, force: true }) })
  ctx.provide('launchEnvironment', createLaunchEnvironmentSnapshot([{ source: 'process', values: {
    AGENT_HARNESS_GATEWAY_URL: 'https://wangh.test', DEEPSEEK_API_KEY: 'official-key-never-used',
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
    ['@deepseek-ai/dsh-tool-web', ToolWeb],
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
  ctx.llm.registerAdapter([provider], adapter)
  const handle = await ctx.agents.create({
    sessionId: SessionId('hosted-search'),
    agentOptions: { provider, model: 'deepseek-flash' },
  })
  return { agent: handle.agent, adapter, token, httpCalls }
}

async function run(agent: Awaited<ReturnType<typeof boot>>['agent']) {
  agent.followup(createUserMessage({ content: [{ type: 'text', text: 'Search now' }], source: { kind: 'user' } }))
  await agent.whenIdle()
  return agent.session.snapshotEvents()
}

describe('WangH hosted search registration in cordis.yml', () => {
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
