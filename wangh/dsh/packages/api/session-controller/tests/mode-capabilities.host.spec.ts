import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { renderPrompt } from '@deepseek-ai/dsh-system-prompt'
import { expect, it, onTestFinished } from 'vitest'
import PlanMode from '../../../plan/plan-mode/src/index.ts'
import { harness, agentOn, declare, plugin } from '../../../preset/agent-preset-registry/tests/harness.ts'
import { SessionCapabilities } from '../src/capabilities.ts'

it('rebinds idle Chat/Work tools without treating injected context as queued user input', async () => {
  const ctx = await harness()
  onTestFinished(() => ctx.fiber.dispose())
  ctx.agentPresets.config.allowIdleSelection = true
  await ctx.plugin(PlanMode, { section: 'Plan before editing files.' })
  const tools = (names: string[]) => names.map(tool => ({ name: plugin('contribute'), config: { tool } }))
  await declare(ctx, { id: 'minimal', plugins: tools(['read', 'web_search']) })
  await declare(ctx, { id: 'standard', plugins: tools(['read', 'web_search', 'todo_write', 'subagent']) })
  const capabilities = new SessionCapabilities(ctx)
  const agent = await agentOn(ctx, 'mode-tools', 'minimal')
  agent.session.append('agent-preset/selected', { agentPreset: 'minimal' })
  const other = await agentOn(ctx, 'other-tools', 'minimal')
  other.session.append('agent-preset/selected', { agentPreset: 'minimal' })

  const context = createUserMessage({ content: [{ type: 'text', text: 'Workspace instructions.' }], source: { kind: 'test' } })
  agent.inject(context)
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['web_search'] })
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['read', 'web_search'])
  expect(ctx.tools.schemas(other).map(tool => tool.name)).toEqual(['read'])

  await ctx.agentPresets.select(agent, 'standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['exit_plan_mode', 'read', 'todo_write', 'web_search'])
  expect(agent.inbox.nextStep).toContainEqual(context)
  await capabilities.selectTools(agent, { sessionId: agent.id, tools: ['subagent'], subagentsEnabled: true })
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('subagent')
  expect(ctx.planMode.set(agent, true)).toBe('committed')
  const planned = await ctx.systemPrompt.assemble({ agent, scope: agent })
  expect(planned.tools.map(tool => tool.name)).toContain('exit_plan_mode')
  expect(renderPrompt(planned)).toContain('Plan before editing files.')
  await ctx.agentPresets.select(agent, 'minimal')
  expect(ctx.tools.schemas(agent).map(tool => tool.name).sort()).toEqual(['read', 'web_search'])
  expect(renderPrompt(await ctx.systemPrompt.assemble({ agent, scope: agent }))).not.toContain('Plan before editing files.')
  await ctx.agentPresets.select(agent, 'standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('subagent')

  const prompt = createUserMessage({ content: [{ type: 'text', text: 'Continue.' }], source: { kind: 'user' } })
  agent.session.append('agent/inbox/spliced', { target: 'next-turn', start: 0, inserted: [prompt] })
  await expect(ctx.agentPresets.select(agent, 'minimal')).rejects.toThrow('Finish queued messages')
  expect(ctx.sessionProjections.stateOf(agent.session, 'agentPreset')).toBe('standard')
  expect(ctx.tools.schemas(agent).map(tool => tool.name)).toContain('subagent')
  expect(() => capabilities.selectTools(agent, { sessionId: agent.id, tools: [] })).toThrow('Finish queued messages')
})
