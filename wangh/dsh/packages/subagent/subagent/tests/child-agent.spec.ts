import { brandString } from '@deepseek-ai/dsh-brand'
import { Context } from '@deepseek-ai/cordis'
import { mountAgentLoopTestDependencies, mountAgentLoopTestHarness } from '@deepseek-ai/dsh-agent-loop-testkit'
import { afterEach, describe, expect, it } from 'vitest'
import type { Agent } from '@deepseek-ai/dsh-agent'
import { ReasoningEffortId } from '@deepseek-ai/dsh-llm'
import { SessionId } from '@deepseek-ai/dsh-session'
import { resolveChildAgentOptions, resolveChildDepth } from '../src/child-agent.ts'

const contexts: Context[] = []
afterEach(async () => {
  await Promise.all(contexts.splice(0).map(ctx => ctx.fiber.dispose()))
})

async function parentAgent(): Promise<Agent> {
  const ctx = new Context()
  contexts.push(ctx)
  await mountAgentLoopTestDependencies(ctx)
  const driver = await mountAgentLoopTestHarness(ctx)
  const options = { provider: 'parent-provider', model: 'parent-model',
    reasoningEffort: ReasoningEffortId('high'), maxTokens: 512 }
  return driver.create(SessionId('parent'), options)
}

describe('child Agent options', () => {
  it('inherits the parent effort while the exact route is unchanged', async () => {
    expect(resolveChildAgentOptions(await parentAgent(), undefined, 1)).toEqual({
      provider: 'parent-provider',
      model: 'parent-model',
      reasoningEffort: 'high',
      maxTokens: 512,
      subagentDepth: 1,
    })
  })

  it('clears parent effort through an explicit undefined override', async () => {
    const parent = await parentAgent()
    const child = resolveChildAgentOptions(parent, {
      provider: 'parent-provider', model: 'parent-model', reasoningEffort: undefined,
    }, 1)
    expect(child.reasoningEffort).toBeUndefined()
    expect(parent.options.reasoningEffort).toBe('high')
  })

  it('inherits compatible effort when only one route field is overridden', async () => {
    expect(resolveChildAgentOptions(await parentAgent(), { model: 'parent-model' }, 1).reasoningEffort).toBe('high')
  })

  it('clears an inherited effort when the child route changes', async () => {
    expect(resolveChildAgentOptions(await parentAgent(), { model: 'child-model' }, 1)).toEqual({
      provider: 'parent-provider',
      model: 'child-model',
      maxTokens: 512,
      subagentDepth: 1,
    })
  })

  it('uses the model default on the same route when parent effort inheritance is disabled', async () => {
    expect(resolveChildAgentOptions(await parentAgent(), {
      provider: 'parent-provider', model: 'parent-model',
    }, 1, false)).toEqual({
      provider: 'parent-provider', model: 'parent-model', maxTokens: 512, subagentDepth: 1,
    })
  })

  it('keeps an explicit effort when parent effort inheritance is disabled', async () => {
    expect(resolveChildAgentOptions(await parentAgent(), {
      provider: 'parent-provider', model: 'parent-model', reasoningEffort: ReasoningEffortId('low'),
    }, 1, false)).toEqual({
      provider: 'parent-provider', model: 'parent-model', reasoningEffort: 'low', maxTokens: 512, subagentDepth: 1,
    })
  })

  it('keeps an explicit child effort when the child route changes', async () => {
    expect(resolveChildAgentOptions(await parentAgent(), {
      provider: 'child-provider',
      model: 'child-model',
      reasoningEffort: brandString<ReasoningEffortId>('max'),
    }, 1)).toEqual({
      provider: 'child-provider',
      model: 'child-model',
      reasoningEffort: 'max',
      maxTokens: 512,
      subagentDepth: 1,
    })
  })

  it('inherits the latest logged request selection over creation-time values', async () => {
    const parent = await parentAgent()
    parent.session.append('request/header', {
      header: {
        config: {
          provider: 'current-provider',
          model: 'current-model',
          reasoningEffort: brandString<ReasoningEffortId>('low'),
        },
      },
      reason: 'initial',
    })

    expect(resolveChildAgentOptions(parent, undefined, 1)).toEqual({
      provider: 'current-provider',
      model: 'current-model',
      reasoningEffort: 'low',
      maxTokens: 512,
      subagentDepth: 1,
    })
  })

  it('inherits the pending model selection before another request header is logged', async () => {
    const parent = await parentAgent()
    parent.session.append('request/header', {
      header: { config: { provider: 'historical-provider', model: 'historical-model' } }, reason: 'initial',
    })
    parent.model.select({ provider: 'selected-provider', model: 'selected-model', reasoningEffort: ReasoningEffortId('low') })
    expect(resolveChildAgentOptions(parent, undefined, 1)).toEqual({
      provider: 'selected-provider', model: 'selected-model', reasoningEffort: 'low', maxTokens: 512, subagentDepth: 1,
    })
  })
})

describe('delegation depth limits', () => {
  it.each([-1, -0, 0.5, Number.NaN, Number.POSITIVE_INFINITY])('rejects an invalid runtime depth %s', async (depth) => {
    const parent = await parentAgent()
    parent.options.subagentDepth = depth
    expect(() => resolveChildDepth(parent, undefined)).toThrow(expect.objectContaining({
      name: 'SubagentError', code: 'INVALID_DEPTH', message: 'agent subagentDepth must be a non-negative safe integer',
    }))
  })

  it('rejects a child depth beyond the exact integer range', async () => {
    const parent = await parentAgent()
    parent.options.subagentDepth = Number.MAX_SAFE_INTEGER
    expect(() => resolveChildDepth(parent, undefined)).toThrow(expect.objectContaining({
      name: 'SubagentError', code: 'INVALID_DEPTH', message: 'subagent child depth exceeds the safe-integer range',
    }))
  })
})
