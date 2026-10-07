import { Context } from '@deepseek-ai/cordis'
import AgentRegistry, { type Agent } from '@deepseek-ai/dsh-agent'
import { agentPresetProjectionDefinition } from '@deepseek-ai/dsh-agent-preset-registry'
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session'
import { bindScopeParent, createScope, type Scope } from '@deepseek-ai/dsh-scope'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import { ToolCallId } from '@deepseek-ai/dsh-llm'
import TypertRegistry from '@deepseek-ai/dsh-typert-registry'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiSessionAgentController } from '../src/agent.ts'
import { installModelSelectionProjection } from '../src/model-selection-projection.ts'
import { installSessionReadTestServices } from './test-remote.ts'

const roots: Context[] = []
afterEach(async () => {
  vi.unstubAllGlobals()
  await Promise.all(roots.splice(0).map(ctx => ctx.fiber.dispose()))
})

async function harness() {
  const ctx = new Context()
  roots.push(ctx)
  await ctx.plugin(TypertRegistry)
  await ctx.plugin(SessionStore)
  await ctx.plugin(AgentRegistry)
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolRuntime)
  installSessionReadTestServices(ctx)
  ctx.sessionProjections.register(agentPresetProjectionDefinition)
  installModelSelectionProjection(ctx)
  ctx.provide('agentDefaultModel', {
    currentSelection: () => ({ provider: 'fixture', model: 'fixture-model' }),
    saveSelection: () => Promise.resolve(),
  } as never)
  ctx.provide('agentPresets', {
    resolve: (id: string) => Promise.resolve({ id }),
    mount: () => Promise.resolve(),
    serviceFor: () => undefined,
  } as never)
  ctx.provide('llm', { resolveCallConfig: (value: object) => Promise.resolve(value) } as never)
  const agents = new ApiSessionAgentController(ctx)
  async function create(id: string, preset = 'minimal', selected = false) {
    const session = ctx.sessions.create(SessionId(id), { meta: {
      createdAt: 1, isSeeded: false, cwd: '/workspace',
    } })
    session.append('agent-preset/selected', { agentPreset: preset })
    if (selected) session.append('tool/selection', { tools: ['generate_image'], source: 'user' })
    const agent = { id: session.id, session, status: 'idle', ctx } as Agent
    Object.assign(agent, {
      inbox: { nextTurn: [], nextStep: [] },
      runMaintenance: async <T>(operation: () => Promise<T>) => operation(),
    })
    let scope!: Scope
    await ctx.plugin(Object.assign((inner: Context) => { scope = createScope(inner, agent) },
      { inject: ['tools', 'systemPrompt'] }))
    Object.assign(agent, { ctx: scope.ctx })
    const composition = await agents.composeAgent(preset)
    await composition.setup(scope.ctx, agent)
    await ctx.agents.register(agent)
    return { agent, scope }
  }
  return { ctx, agents, create }
}
const credential = (runId = 'run-a') => ({ runId, token: `secret-${runId}`, toolId: 'builtin:generate_image', endpoint: 'http://webui:8080/internal/v1/tools/execute' })

it('classifies rejected run model controls without replacing the active binding', async () => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create('binding-model-controls')
  const selection = { provider: 'fixture', model: 'fixture-model' }
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection })
  const rejection = new Error('model does not support reasoning effort "high"')
  vi.spyOn(ctx.llm, 'resolveCallConfig').mockRejectedValueOnce(rejection)
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-b', selection: {
    ...selection, reasoningEffort: 'high',
  } })).rejects.toMatchObject({
    code: 'session/model-unavailable', message: rejection.message, details: selection,
  })
  expect(agents.selectionFor(agent).binding?.owner).toBe('run-a')
})

it('preserves structured model binding failures', async () => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create('binding-structured-error')
  const error = new RemoteError('gateway/internal', 'model service unavailable', {})
  vi.spyOn(ctx.llm, 'resolveCallConfig').mockRejectedValueOnce(error)
  await expect(agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: {
    provider: 'fixture', model: 'fixture-model',
  } })).rejects.toBe(error)
  expect(agents.selectionFor(agent).binding).toBeUndefined()
})

it.each(['minimal', 'standard'])('lists image generation before the first prompt, disabled in %s', async preset => {
  const { ctx, agents, create } = await harness()
  const { agent } = await create(`default-${preset}`, preset)
  expect(agents.capabilities.listTools(agent)).toContainEqual(expect.objectContaining({ name: 'generate_image', enabled: false, required: false }))
  expect(ctx.tools.get('generate_image', agent)).toBeUndefined()
  expect(ctx.tools.schemas()).toEqual([])
})

it('restores the durable image choice into its own session only', async () => {
  const { ctx, agents, create } = await harness()
  const { agent: enabled } = await create('enabled', 'minimal', true)
  const { agent: disabled } = await create('disabled')
  expect(agents.capabilities.listTools(enabled)).toContainEqual(expect.objectContaining({ name: 'generate_image', enabled: true }))
  expect(ctx.tools.get('generate_image', enabled)).toBeDefined()
  expect(ctx.tools.get('generate_image', disabled)).toBeUndefined()
})

it('rejects foreign run and tool credentials before authorizing execution', async () => {
  const { agents, create } = await harness()
  const { agent } = await create('credential', 'standard', true)
  const request = { sessionId: agent.id, tools: [], imageExecutor: credential() }
  await expect(agents.setTools(request)).rejects.toThrow('does not match the active run')
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await expect(agents.setTools({ ...request, imageExecutor: credential('run-b') })).rejects.toThrow('does not match the active run')
  await expect(agents.setTools({ ...request, imageExecutor: { ...credential(), toolId: 'other' } })).rejects.toThrow('does not match the active run')
  await expect(agents.setTools({ ...request, tools: [{ name: 'generate_image', description: '', parameters: {} }] })).rejects.toThrow('session capability')
  await expect(agents.setTools(request)).resolves.toEqual({ count: 0, builtinTools: ['generate_image'] })
})

it('uses the active credential, preserves returned Markdown, and clears authorization on release', async () => {
  const { ctx, agents, create } = await harness()
  const { agent, scope } = await create('execution', 'standard', true)
  const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify({ ok: true, result: { content: '![Image](/image.png)\n[Download](/image.png)' } })))
  vi.stubGlobal('fetch', fetch)
  const execute = () => ctx.tools.execute({ agent, signal: new AbortController().signal, callId: ToolCallId('image-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  expect((await execute()).isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() })
  expect((await execute()).content).toEqual([{ type: 'text', text: '![Image](/image.png)\n[Download](/image.png)' }])
  expect(fetch.mock.calls[0]?.[1]).toMatchObject({ headers: { authorization: 'Bearer secret-run-a' } })
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'wrong-owner', selection: null })).toBe(false)
  expect(await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: null })).toBe(true)
  expect((await execute()).isError).toBe(true)
  expect(fetch).toHaveBeenCalledTimes(1)
  await scope.dispose()
  expect(ctx.tools.selectableSchemas(agent)).toEqual([])
})

it('refuses disabled capabilities, drops omitted credentials, and clears the binding on disposal', async () => {
  const { ctx, agents, create } = await harness()
  const { agent, scope } = await create('disabled-executor', 'minimal', true)
  const savedTool = ctx.tools.get('generate_image', agent)!
  agent.session.append('tool/selection', { tools: [], source: 'user' })
  agents.capabilities.restore(agent, 'minimal')
  expect(() => savedTool.execute({ prompt: 'Draw a cat' }, {} as never)).toThrow('Enable image generation')
  await agents.bindModel({ sessionId: agent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await expect(agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() }))
    .resolves.toEqual({ count: 0, builtinTools: [] })
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const result = await ctx.tools.execute({ agent, signal: new AbortController().signal, callId: ToolCallId('disabled-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  expect(result.isError).toBe(true)
  expect(fetch).not.toHaveBeenCalled()
  await agents.setTools({ sessionId: agent.id, tools: [] })
  expect(agents.selectionFor(agent).binding?.imageExecutor).toBeUndefined()
  await agents.setTools({ sessionId: agent.id, tools: [], imageExecutor: credential() })
  const selection = agents.selectionFor(agent)
  await scope.dispose()
  expect(selection.binding).toBeUndefined()
})


it('refuses an inherited image tool before a child can use the parent run credential', async () => {
  const { ctx, agents, create } = await harness()
  const { agent: parent } = await create('parent-image', 'standard', true)
  await agents.bindModel({ sessionId: parent.id, owner: 'run-a', selection: { provider: 'fixture', model: 'fixture-model' } })
  await agents.setTools({ sessionId: parent.id, tools: [], imageExecutor: credential() })
  const child = { id: SessionId('child-image') } as Agent
  bindScopeParent(child, parent)
  let scope!: Scope
  await ctx.plugin(Object.assign((inner: Context) => { scope = createScope(inner, child) },
    { inject: ['tools', 'systemPrompt'] }))
  Object.assign(child, { ctx: scope.ctx })
  expect(ctx.tools.get('generate_image', child)).toBe(ctx.tools.get('generate_image', parent))
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const result = await ctx.tools.execute({ agent: child, signal: new AbortController().signal,
    callId: ToolCallId('child-call'), name: 'generate_image', arguments: { prompt: 'Draw a cat' } })
  expect(result.isError).toBe(true)
  expect(result.content).toEqual([{ type: 'text', text: expect.stringContaining('only in its owning conversation') }])
  expect(fetch).not.toHaveBeenCalled()
})
