/** Historical tool failures remain readable when runtime error classifications change. */
import { describe, expect, it } from 'vitest'
import { createToolResultMessage, ToolCallId } from '@deepseek-ai/dsh-llm'
import { Session, SessionId } from '@deepseek-ai/dsh-session'

describe('stored tool error compatibility', () => {
  it.each([
    { name: 'SkillError', code: 'SKILL_INVALID_NAME' },
    { name: 'SubagentError', code: 'UNAUTHORIZED' },
    { name: 'SubagentError', code: 'NO_PROVIDER' },
    undefined,
  ])('retains historical error metadata and model-visible text: %j', error => {
    const id = SessionId('historical-tool-error')
    const original = Session.create(id)
    const message = createToolResultMessage({
      callId: ToolCallId('historical-call'),
      content: [{ type: 'text', text: 'Error: historical failure' }],
      isError: true,
    })
    original.append('tool/result', { turn: 1, step: 1, message, ...error === undefined ? {} : { error } }, { surfaceOp: 'append' })

    const restored = Session.create(id, original.snapshotEvents())
    expect(restored.deriveMessages()).toEqual([message])
    expect(restored.snapshotEvents().filter(event => event.type === 'tool/result')).toEqual(original.snapshotEvents())
  })
})
