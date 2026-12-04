import { executeToolFixture } from '@deepseek-ai/dsh-tool-testkit'
import type { Agent } from '@deepseek-ai/dsh-agent'
import type { Context } from '@deepseek-ai/cordis'
import { createUserMessage, ToolCallId } from '@deepseek-ai/dsh-llm'
import { SessionId, SessionLogOffset } from '@deepseek-ai/dsh-session'
import { renderPrompt } from '@deepseek-ai/dsh-system-prompt'
import { expect, it, onTestFinished } from 'vitest'
import PlanMode from '../../../plan/plan-mode/src/index.ts'
import { harness, agentOn, declare, plugin } from '../../../preset/agent-preset-registry/tests/harness.ts'
import { SessionCapabilities } from '../src/capabilities.ts'

/** Exercise the native batch executor with this step's actual admitted tools. */
async function executeFetch(ctx: Context, agent: Agent) {
  const signal = new AbortController().signal
  const toolSet = await ctx.tools.resolve({ agent, modelSelection: agent.model.current()!, signal })
  try {
    return await executeToolFixture(ctx, { agent, signal, toolSet,
      callId: ToolCallId('fetch-call'), name: 'web_fetch', arguments: {} })
  } finally { toolSet.dispose() }
}

async function assemble(ctx: Context, agent: Agent) {
  const toolSet = await ctx.tools.resolve({ agent, modelSelection: { provider: 'test', model: 'test' }, signal: new AbortController().signal })
  try { return await ctx.systemPrompt.assemble({ agent, scope: agent, toolSet }) }
  finally { toolSet.dispose() }
}

it('selects shared tasks with subagents instead of requiring them in Work', async () => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  const team = ['team_task_create', 'team_task_list', 'team_task_get', 'team_task_update']
  await declare(ctx, { id: 'standard', plugins: ['read', 'subagent', ...team]
    .map(tool => ({ name: plugin('contribute'), config: { tool } })) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, 'team-capabilities', 'standard')
  agent.session.append('agent-preset/selected', { agentPreset: 'standard' })
  expect(capabilities.listTools(agent).filter(tool => team.includes(tool.name)))
    .toEqual(team.toSorted().map(name => expect.objectContaining({ name, group: 'subagents', enabled: false, required: false })))
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(['read'])
  const selected = await capabilities.selectTools(agent, {
    sessionId: agent.id, tools: ['subagent', ...team], subagentsEnabled: true,
  })
  expect(selected).toEqual(expect.arrayContaining(team))
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(expect.arrayContaining(team))
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: selected, subagentsEnabled: false })
  capabilities.restore(agent, 'standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(['read'])
})

it('rebinds idle Chat/Work tools without treating injected context as queued user input', async () => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  ctx.agentPresets.config.allowIdleSelection = true
  await ctx.plugin(PlanMode, { section: 'Plan before editing files.' })
  const tools = (names: string[]) => names.map(tool => ({ name: plugin('contribute'), config: { tool } }))
  await declare(ctx, { id: 'minimal', plugins: tools(['read', 'web_search']) })
  await declare(ctx, { id: 'standard', plugins: tools(['read', 'web_search', 'todo_write', 'subagent']) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, 'mode-tools', 'minimal')
  agent.session.append('agent-preset/selected', { agentPreset: 'minimal' })
  const other = await agentOn(ctx, 'other-tools', 'minimal')
  other.session.append('agent-preset/selected', { agentPreset: 'minimal' })

  const context = createUserMessage({ content: [{ type: 'text', text: 'Workspace instructions.' }], source: { kind: 'test' } })
  agent.inject(context)
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_search'] })
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['read', 'web_search'])
  expect(ctx.tools.schemas(other).map(tool => tool.name).sort()).toEqual(['read', 'web_search'])

  await ctx.agentPresets.select(agent, 'standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['exit_plan_mode', 'read', 'todo_write', 'web_search'])
  expect(agent.inbox.nextStep).toContainEqual(context)
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['subagent'], subagentsEnabled: true })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('subagent')
  expect(ctx.planMode.set(agent, true)).toBe('committed')
  const planned = await assemble(ctx, agent)
  expect(planned.tools.map(tool => tool.name)).toContain('exit_plan_mode')
  expect(renderPrompt(planned)).toContain('Plan before editing files.')
  await ctx.agentPresets.select(agent, 'minimal')
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['read', 'web_search'])
  expect(renderPrompt(await assemble(ctx, agent))).not.toContain('Plan before editing files.')
  await ctx.agentPresets.select(agent, 'standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('subagent')

  const prompt = createUserMessage({ content: [{ type: 'text', text: 'Continue.' }], source: { kind: 'user' } })
  agent.session.append('agent/inbox/spliced', { target: 'next-turn', start: 0, inserted: [prompt] })
  await expect(ctx.agentPresets.select(agent, 'minimal')).rejects.toThrow('Finish queued messages')
  expect(ctx.sessionProjections.snapshot(agent.session, ['agentPreset']).values.agentPreset).toBe('standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('subagent')
  expect(() => capabilities.selectTools(agent, { sessionId: agent.id, tools: [] })).toThrow('Finish queued messages')
})

it('controls Search and Fetch together and blocks disabled execution in Chat', async () => {
  const preset = 'minimal'
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  await declare(ctx, { id: preset, plugins: ['read', 'web_search', 'web_fetch'].map(tool => ({ name: plugin('contribute'), config: { tool } })) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, `fetch-${preset}`, preset)
  agent.session.append('agent-preset/selected', { agentPreset: preset })
  expect(capabilities.listTools(agent).find(tool => tool.name === 'web_fetch')).toMatchObject({ enabled: true, required: false })
  const execute = () => executeFetch(ctx, agent)
  expect((await execute()).value).toBe('web_fetch')
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_search'], webToolOverrides: { fetch: false } })
  expect(capabilities.listTools(agent).filter(tool => tool.name.startsWith('web_')).every(tool => !tool.enabled)).toBe(true)
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).not.toContain('web_fetch')
  expect((await execute()).isError).toBe(true)
  capabilities.setWebToolDefaults(agent, { fetch: true })
  capabilities.restore(agent, preset)
  expect(capabilities.listTools(agent).filter(tool => tool.name.startsWith('web_')).every(tool => !tool.enabled)).toBe(true)
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_fetch'], webToolOverrides: { fetch: true } })
  expect((await execute()).value).toBe('web_fetch')
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('web_search')
})

it('requires Fetch in Work without replacing the saved Chat choice across mode changes', async () => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  ctx.agentPresets.config.allowIdleSelection = true
  for (const id of ['minimal', 'standard']) await declare(ctx, { id,
    plugins: ['read', 'web_search', 'web_fetch'].map(tool => ({ name: plugin('contribute'), config: { tool } })) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, 'work-required-fetch', 'minimal')
  agent.session.append('agent-preset/selected', { agentPreset: 'minimal' })
  const execute = () => executeFetch(ctx, agent)
  capabilities.setWebToolDefaults(agent, { fetch: false })
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: [], webToolOverrides: { fetch: false } })
  expect((await execute()).isError).toBe(true)
  await ctx.agentPresets.select(agent, 'standard')
  expect(capabilities.listTools(agent).find(tool => tool.name === 'web_fetch')).toMatchObject({ enabled: true, required: true })
  expect((await ctx.systemPrompt.assemble({ agent, scope: agent })).tools.map(tool => tool.name)).toContain('web_fetch')
  expect((await execute()).value).toBe('web_fetch')
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: [] })
  expect(ctx.sessionProjections.snapshot(agent.session, ['enabledTools']).values.enabledTools?.webToolOverrides).toEqual({ fetch: false })
  capabilities.setWebToolDefaults(agent, { fetch: false })
  expect((await execute()).value).toBe('web_fetch')
  await ctx.agentPresets.select(agent, 'minimal')
  expect(capabilities.listTools(agent).find(tool => tool.name === 'web_fetch')).toMatchObject({ enabled: false, required: false })
  expect((await ctx.systemPrompt.assemble({ agent, scope: agent })).tools.map(tool => tool.name)).not.toContain('web_fetch')
  expect((await execute()).isError).toBe(true)
})

it.each([undefined, 'user'] as const)('keeps legacy Fetch enabled for source %s until an explicit switch', async (source) => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  await declare(ctx, { id: 'minimal', plugins: ['read', 'web_search', 'web_fetch'].map(tool => ({ name: plugin('contribute'), config: { tool } })) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, 'fetch-model-defaults', 'minimal')
  agent.session.append('agent-preset/selected', { agentPreset: 'minimal' })
  agent.session.append('tool/selection', { tools: ['read'], ...source === undefined ? {} : { source } })
  capabilities.setWebToolDefaults(agent, undefined)
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('web_fetch')
  capabilities.setWebToolDefaults(agent, { fetch: false })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(['read'])
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_fetch'], webToolOverrides: { fetch: true } })
  capabilities.setWebToolDefaults(agent, { fetch: false, search: true })
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['read', 'web_fetch', 'web_search'])
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: [], webToolOverrides: { fetch: false } })
  capabilities.setWebToolDefaults(agent, { fetch: true })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(['read'])
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_search', 'web_fetch'] })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(['read'])
  const saved = ctx.sessionProjections.snapshot(agent.session, ['enabledTools']).values.enabledTools!
  expect(saved.webToolOverrides).toEqual({ fetch: false })
  const resumed = await agentOn(ctx, `resumed-fetch-${source}`, 'minimal')
  resumed.session.append('agent-preset/selected', { agentPreset: 'minimal' })
  resumed.session.append('tool/selection', saved)
  capabilities.setWebToolDefaults(resumed, undefined)
  expect(ctx.tools.schemas(resumed).map(tool => tool.name)).toEqual(['read'])
})

it.each([true, false])('pins initial Fetch %s once and inherits the saved choice on a fork', async (fetch) => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  await declare(ctx, { id: 'minimal', plugins: ['read', 'web_fetch'].map(tool => ({ name: plugin('contribute'), config: { tool } })) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, `initial-fetch-${fetch}`, 'minimal')
  agent.session.append('agent-preset/selected', { agentPreset: 'minimal' })
  capabilities.pinInitialWebTools(agent, { fetch })
  const count = agent.session.snapshotEvents().filter(event => event.type === 'tool/selection').length
  expect(ctx.tools.schemas(agent).some(tool => tool.name === 'web_fetch')).toBe(fetch)
  capabilities.pinInitialWebTools(agent, { fetch: !fetch })
  capabilities.setWebToolDefaults(agent, { fetch: !fetch })
  capabilities.restore(agent, 'minimal')
  expect(ctx.tools.schemas(agent).some(tool => tool.name === 'web_fetch')).toBe(fetch)
  expect(agent.session.snapshotEvents().filter(event => event.type === 'tool/selection')).toHaveLength(count)

  const seed = agent.session.snapshotEvents()
  const fork = (await ctx.agents.create({ sessionId: SessionId(`${agent.id}-fork`),
    seed, inheritedEventCount: SessionLogOffset(seed.length), meta: { isSeeded: true, parentSession: agent.id },
    setup: async (agentCtx) => { await ctx.agentPresets.mount(agentCtx, 'minimal') },
  })).agent
  capabilities.pinInitialWebTools(fork, { fetch: !fetch })
  capabilities.setWebToolDefaults(fork, { fetch: !fetch })
  capabilities.restore(fork, 'minimal')
  expect(ctx.tools.schemas(fork).some(tool => tool.name === 'web_fetch')).toBe(fetch)
  expect(ctx.sessionProjections.snapshot(fork.session, ['enabledTools']).values.enabledTools?.webToolOverrides).toEqual({ fetch })
})

it.each(['minimal', 'standard'])('professional search is opt-in and independent of required web tools in %s', async preset => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  await declare(ctx, { id: preset, plugins: ['read', 'web_search', 'web_fetch', 'web_research']
    .map(tool => ({ name: plugin('contribute'), config: { tool } })) })
  const capabilities = new SessionCapabilities(ctx)
  await capabilities.initialize()
  const agent = await agentOn(ctx, `research-${preset}`, preset)
  agent.session.append('agent-preset/selected', { agentPreset: preset })
  capabilities.restore(agent, preset)
  expect(capabilities.listTools(agent).find(tool => tool.name === 'web_research')).toMatchObject({ enabled: false, required: false })
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_research'] })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('web_research')
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: [], webToolOverrides: { fetch: false } })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).not.toContain('web_research')
  if (preset === 'standard') expect(ctx.tools.schemas(agent).map(tool => tool.name)).toEqual(expect.arrayContaining(['web_search', 'web_fetch']))
})
