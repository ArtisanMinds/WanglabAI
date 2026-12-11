/** Historical tool failures remain readable when runtime error classifications change. */
import { describe, expect, it, onTestFinished } from 'vitest'
import { createToolResultMessage, ToolCallId } from '@deepseek-ai/dsh-llm'
import { Context } from '@deepseek-ai/cordis'
import { createUnpublishedSession, MemorySessionDataService } from '@deepseek-ai/dsh-agent-loop-testkit'
import { SessionId } from '@deepseek-ai/dsh-session'

describe('stored tool error compatibility', () => {
  it.each([
    { name: 'SkillError', code: 'SKILL_INVALID_NAME' },
    { name: 'SubagentError', code: 'UNAUTHORIZED' },
    { name: 'SubagentError', code: 'NO_PROVIDER' },
    undefined,
  ])('retains historical error metadata and model-visible text: %j', async error => {
    const ctx = new Context()
    onTestFinished(async () => { await ctx.fiber.dispose() })
    await ctx.plugin(MemorySessionDataService)
    const id = SessionId('historical-tool-error')
    const original = await createUnpublishedSession(ctx, { id })
    const message = createToolResultMessage({
      callId: ToolCallId('historical-call'),
      content: [{ type: 'text', text: 'Error: historical failure' }],
      isError: true,
    })
    original.append('tool/result', { turn: 1, step: 1, message, ...error === undefined ? {} : { error } }, { surfaceOp: 'append' })

    const restored = await createUnpublishedSession(ctx, { id, seed: original.snapshotEvents() })
    expect(restored.deriveMessages()).toEqual([message])
    expect(restored.snapshotEvents().filter(event => event.type === 'tool/result')).toEqual(original.snapshotEvents())
  })
})
