/** Real Loader composition records independent parent and default child routes. */
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { afterEach, describe, expect, it } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import Loader, { type ModuleLoaderV2 } from '@deepseek-ai/cordis-plugin-loader'
import Include from '@deepseek-ai/cordis-plugin-include'
import AgentLoop from '@deepseek-ai/dsh-agent-loop'
import { mountAgentLoopTestDependencies } from '@deepseek-ai/dsh-agent-loop-testkit'
import { SessionId } from '@deepseek-ai/dsh-session'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import SubagentRuntime from '@deepseek-ai/dsh-subagent'
import * as JsonlSessionPersistence from '@deepseek-ai/dsh-session-persistence-jsonl'
import * as Spawn from '@deepseek-ai/dsh-subagent-spawn-in-process'
import * as Fork from '@deepseek-ai/dsh-subagent-fork-in-process'
import { MockAdapter, textResponse, toolCallResponse } from '../../../core/agent-loop/tests/mock-adapter.ts'
import * as ToolSubagent from '../src/index.ts'

const disposers: (() => Promise<void>)[] = []
afterEach(async () => {
  for (const dispose of disposers.splice(0).reverse()) await dispose()
})

/** Load the shipped standard tool defaults in an isolated real agent composition. */
async function boot(grantFlash: boolean, toolName = 'subagent') {
  const root = await mkdtemp(join(tmpdir(), 'dsh-child-route-'))
  const standard = await readFile(new URL('../../../bundle/web-app/presets/standard.patch.yml', import.meta.url), 'utf8')
  const start = standard.indexOf(`              - id: tool-${toolName === 'subagent' ? 'subagent' : 'subagent-fork'}\n`)
  expect(start).toBeGreaterThanOrEqual(0)
  // Stop at the next sibling even when the shipped composition changes its order.
  const tail = standard.slice(start).split('\n')
  const nextSibling = tail.findIndex((line, index) => index > 0 && /^ {14}- id: /.test(line))
  const stanza = tail.slice(0, nextSibling < 0 ? undefined : nextSibling)
    .map(line => line.startsWith('              ') ? line.slice(14) : line)
  const toolFilter = stanza.indexOf('    toolFilter:')
  const toolRows = stanza.slice(0, toolFilter < 0 ? undefined : toolFilter).filter(line => !line.includes('modelSelectionSettings:'))
  const configPath = join(root, 'cordis.yml')
  await writeFile(configPath, [
    '- name: test-agent-services',
    '- name: test-agent-loop',
    '  config:',
    '    agents: []',
    '- name: test-subagent-runtime',
    '- name: test-session-persistence',
    '- name: test-spawn',
    '  config:',
    `    providerName: ${toolName === 'subagent' ? 'spawn' : 'fork'}`,
    ...toolRows,
    '',
  ].join('\n'))
  const ctx = new Context()
  disposers.push(async () => { await ctx.fiber.dispose(); await rm(root, { recursive: true, force: true }) })
  ctx.baseUrl = pathToFileURL(root).href + '/'
  await ctx.plugin(Loader)
  ctx.loader.builtins.include = Include
  const modules = new Map<string, unknown>([
    ['test-agent-services', {
      name: 'test-agent-services',
      apply: (ctx: Context) => mountAgentLoopTestDependencies(ctx, { workingDirectory: true }),
    }],
    ['test-agent-loop', AgentLoop],
    ['test-subagent-runtime', SubagentRuntime],
    ['test-session-persistence', {
      name: 'test-session-persistence',
      apply: async (ctx: Context) => { await ctx.plugin(JsonlSessionPersistence, { root: join(root, 'sessions') }) },
    }],
    ['test-spawn', toolName === 'subagent' ? Spawn : Fork],
    ['@deepseek-ai/dsh-tool-subagent', ToolSubagent],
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
  expect(ctx.tools.get(toolName)).toBeDefined()
  const childFinished = Promise.withResolvers<void>()
  ctx.on('subagent/end', () => { childFinished.resolve() })
  const parentAdapter = new MockAdapter([
    ...toolName === 'subagent' ? [] : [textResponse('first turn done')],
    toolCallResponse('delegate', toolName, { description: 'Flash task', prompt: 'Reply child done' }),
    textResponse('parent done'),
    // A settlement arriving after the parent's reply starts another turn.
    textResponse('child result received'),
  ])
  const childAdapter = new MockAdapter([textResponse('child done')])
  ctx.llm.registerAdapter(['wanglab-run-parent'], parentAdapter)
  if (grantFlash) ctx.llm.registerAdapter(['wanglab-run-parent-flash'], childAdapter)
  return { ctx, parentAdapter, childAdapter, childFinished: childFinished.promise }
}

describe('standard default child route through cordis.yml', () => {
  it('routes a completed-context fork to Flash without changing the parent', async () => {
    const { ctx, parentAdapter, childAdapter, childFinished } = await boot(true, 'subagent_fork')
    const handle = await ctx.agents.create({
      sessionId: SessionId('fork-parent'), agentOptions: { provider: 'wanglab-run-parent', model: 'gpt-6-astra' },
    })
    handle.agent.followup(createUserMessage({ content: [{ type: 'text', text: 'first turn' }], source: { kind: 'user' } }))
    await handle.agent.whenIdle()
    handle.agent.followup(createUserMessage({ content: [{ type: 'text', text: 'fork now' }], source: { kind: 'user' } }))
    await childFinished
    await handle.agent.whenIdle()
    expect(parentAdapter.requests.length).toBeGreaterThanOrEqual(3)
    expect(parentAdapter.requests.map(request => [request.provider, request.model]))
      .toEqual(Array(parentAdapter.requests.length).fill(['wanglab-run-parent', 'gpt-6-astra']))
    expect(childAdapter.requests.map(request => [request.provider, request.model]))
      .toEqual([['wanglab-run-parent-flash', 'deepseek-flash']])
    expect(childAdapter.requests[0]?.messages.some(message => message.content.some(block =>
      block.type === 'text' && block.text === 'first turn'))).toBe(true)
  })

  it.each(['claude-opus-5.5', 'deepseek-pro'])('keeps %s on the parent while the child records DeepSeek Flash', async model => {
    const { ctx, parentAdapter, childAdapter, childFinished } = await boot(true)
    const handle = await ctx.agents.create({
      sessionId: SessionId('parent'), agentOptions: { provider: 'wanglab-run-parent', model },
    })
    handle.agent.followup(createUserMessage({ content: [{ type: 'text', text: 'delegate now' }], source: { kind: 'user' } }))
    await childFinished
    await handle.agent.whenIdle()
    expect(parentAdapter.requests.length).toBeGreaterThanOrEqual(2)
    expect(parentAdapter.requests.map(request => [request.provider, request.model]))
      .toEqual(Array(parentAdapter.requests.length).fill(['wanglab-run-parent', model]))
    expect(childAdapter.requests.map(request => [request.provider, request.model]))
      .toEqual([['wanglab-run-parent-flash', 'deepseek-flash']])
    expect(handle.agent.session.snapshotEvents().filter(event => event.type === 'request/header')
      .map(event => event.data.header.config.model)).toEqual([model])
    expect(handle.agent.options).toMatchObject({ provider: 'wanglab-run-parent', model })
  })

  it('records an explicit tool error without a Flash grant or a parent-model child request', async () => {
    const { ctx, parentAdapter, childAdapter } = await boot(false)
    const handle = await ctx.agents.create({
      sessionId: SessionId('parent-denied'), agentOptions: { provider: 'wanglab-run-parent', model: 'claude-opus-5.5' },
    })
    handle.agent.followup(createUserMessage({ content: [{ type: 'text', text: 'delegate now' }], source: { kind: 'user' } }))
    await handle.agent.whenIdle()
    expect(childAdapter.requests).toEqual([])
    expect(parentAdapter.requests).toHaveLength(2)
    const failure = handle.agent.session.snapshotEvents().find(event => event.type === 'tool/result')
    expect(JSON.stringify(failure)).toContain('wanglab-run-parent-flash')
    expect(JSON.stringify(failure)).toContain('error')
  })
})
