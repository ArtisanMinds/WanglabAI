/** Session-scoped delegation for the recorded explicit-reasoning scenario. */
import type { Context } from '@deepseek-ai/cordis'
import { ReasoningEffortId } from '@deepseek-ai/dsh-llm'
import * as tool from '../../src/index.ts'

export const name = 'snapshot-explicit-subagent-reasoning'
export const inject = ['agents', 'subagents', 'sessionProjections', 'subagentModelSelection']

/**
 * Install the real delegation tool before each scenario Agent is published.
 * @param ctx - Loader-owned scenario context.
 */
export function apply(ctx: Context): void {
  ctx.on('agent/created', async ({ agent }) => {
    const fiber = agent.ctx.inject(tool.inject, runtime => {
      return tool.apply(runtime, {
        provider: 'spawn', modelSelection: true,
        maxDepth: 1,
        agentOptions: {
          provider: 'deepseek-official', model: 'deepseek-v4-flash',
          reasoningEffort: ReasoningEffortId('high'),
        },
      })
    })
    await fiber.await()
  })
}
