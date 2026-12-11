import { describe, expect, it } from 'vitest'
import { createToolResultMessage, createUserMessage, ToolCallId } from '@deepseek-ai/dsh-llm'
import type { MessageSource, NativeContextBlock } from '@deepseek-ai/dsh-llm'
import type { Context } from '@deepseek-ai/cordis'
import { createUnpublishedSession } from '@deepseek-ai/dsh-agent-loop-testkit'
import { SessionId } from '@deepseek-ai/dsh-session'
import type { Session } from '@deepseek-ai/dsh-session-store'
import { memoryContext } from './context.ts'

type CheckpointSource = Extract<MessageSource, { readonly kind: 'compact-checkpoint' }>
const target = { provider: 'current-run', model: 'gpt-6.1-sol', replayIdentity: 'same-connection' }
const compaction = { type: 'compaction', encrypted_content: 'fixture-opaque-context' }

async function history(ctx: Context, output: NativeContextBlock['output']): Promise<Session> {
  const session = await createUnpublishedSession(ctx, { id: SessionId('native-recovery') })
  const first = session.append('user/message', createUserMessage({
    source: { kind: 'user' }, content: [{ type: 'text', text: 'Original recorded task' }],
  }), { surfaceOp: 'append' })
  const second = session.append('user/message', createUserMessage({
    source: { kind: 'user' }, content: [{ type: 'text', text: 'Original recorded follow-up' }],
  }), { surfaceOp: 'append' })
  session.append('user/message', createUserMessage({
    source: { kind: 'compact-checkpoint', compactionId: 'fixture-compact' as CheckpointSource['compactionId'] },
    content: [{ type: 'native-context', protocol: 'openai-responses', provider: 'previous-run', model: target.model,
      replayIdentity: target.replayIdentity, sessionId: session.id, output, tokens: 20 }],
  }), { surfaceOp: { op: 'replace', startSeq: first.seq, endSeq: second.seq }, sourceEventSeqs: [first.seq, second.seq] })
  return session
}

describe('native checkpoint replay', () => {
  it('reconstructs a saved checkpoint with an unanswered function call from its recorded sources', async () => {
    const ctx = await memoryContext()
    const saved = await history(ctx, [compaction, { type: 'function_call', call_id: 'call-native-unanswered', name: 'inspect', arguments: '{}' }])
    const session = await createUnpublishedSession(ctx, { id: saved.id, seed: structuredClone(saved.snapshotEvents()) })
    const before = session.snapshotEvents()
    const messages = session.resolveNativeContext(session.deriveMessages(), target)
    expect(messages.map(message => message.content)).toEqual([
      [{ type: 'text', text: 'Original recorded task' }],
      [{ type: 'text', text: 'Original recorded follow-up' }],
    ])
    expect(session.snapshotEvents()).toEqual(before)
    expect(session.deriveMessages()[0]?.content[0]?.type).toBe('native-context')
  })

  it.each(['function', 'custom_tool'])('keeps a fully paired %s window on the same connection', async (type) => {
    const window = [compaction,
      { type: `${type}_call`, call_id: 'call-complete', name: 'inspect', arguments: '{}' },
      { type: `${type}_call_output`, call_id: 'call-complete', output: 'finished' }]
    const session = await history(await memoryContext(), window)
    const original = session.deriveMessages()
    expect(session.resolveNativeContext(original, target)).toBe(original)
    expect(session.resolveNativeContext(original, { ...target, replayIdentity: 'different-connection' }))
      .toHaveLength(2)
  })

  it('retains a native call answered by an ordinary result after the checkpoint', async () => {
    const session = await history(await memoryContext(), [compaction, { type: 'function_call', call_id: 'call-native-tail', name: 'inspect', arguments: '{}' }])
    const messages = [...session.deriveMessages(), createToolResultMessage({
      callId: ToolCallId('call-native-tail|fc-native-tail'),
      content: [{ type: 'text', text: 'Finished' }], isError: false,
    })]
    expect(session.resolveNativeContext(messages, target)).toBe(messages)
    const switched = session.resolveNativeContext(messages, { ...target, replayIdentity: 'different-connection' })
    expect(switched).toHaveLength(3)
    expect(switched.at(-1)).toBe(messages.at(-1))
  })

  it.each([
    { type: 'function_call_output', call_id: 'other-call', output: 'unrelated' },
    { type: 'custom_tool_call_output', call_id: 'call-native-unanswered', output: 'wrong output type' },
  ])('does not accept an unrelated output as the missing function result', async (result) => {
    const session = await history(await memoryContext(), [compaction, { type: 'function_call', call_id: 'call-native-unanswered' }, result])
    expect(session.resolveNativeContext(session.deriveMessages(), target)).toHaveLength(2)
  })

  it('fails explicitly when a saved invalid checkpoint has no recorded sources', async () => {
    const session = await createUnpublishedSession(await memoryContext(), { id: SessionId('unrecoverable-native') })
    session.append('user/message', createUserMessage({
      source: { kind: 'compact-checkpoint', compactionId: 'fixture-compact' as CheckpointSource['compactionId'] },
      content: [{ type: 'native-context', protocol: 'openai-responses', ...target,
        output: [compaction, { type: 'function_call', call_id: 'call-native-unanswered' }], tokens: 20 }],
    }), { surfaceOp: 'append' })
    expect(() => session.resolveNativeContext(session.deriveMessages(), target))
      .toThrow(expect.objectContaining({ code: 'INVALID_NATIVE_CONTEXT' }))
  })

  it('rejects a saved replacement whose source references omit a shadowed message', async () => {
    const ctx = await memoryContext()
    const saved = await history(ctx, [compaction, { type: 'function_call', call_id: 'call-native-unanswered' }])
    const events = structuredClone(saved.snapshotEvents())
    const checkpoint = events.at(-1)!
    checkpoint.sourceEventSeqs = checkpoint.sourceEventSeqs!.slice(0, 1)
    await expect(createUnpublishedSession(ctx, { id: saved.id, seed: events })).rejects.toThrow(/must include every shadowed surface node/)
  })
})
