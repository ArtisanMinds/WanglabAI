import { Context } from '@deepseek-ai/cordis'
import { MemorySessionDataService, createUnpublishedSession, replaySessionFixture } from '@deepseek-ai/dsh-agent-loop-testkit'
import { createMessage } from '@deepseek-ai/dsh-llm'
import { SessionId, SessionLogOffset, type Session, type SessionEvent, type SessionHeader } from '@deepseek-ai/dsh-session'
import { sessionFormatCatalog } from '@deepseek-ai/dsh-session-format-catalog'
import type { SessionFormatEvent } from '@deepseek-ai/dsh-session-format'
import { describe, expect, it, onTestFinished } from 'vitest'
import { saveAssistantText } from '../src/assistant-text-edit.ts'

async function fixture() {
  const ctx = new Context()
  onTestFinished(() => ctx.fiber.dispose())
  await ctx.plugin(MemorySessionDataService)
  const session = await createUnpublishedSession(ctx, { id: SessionId('assistant-text-edit') })
  session.append('turn/start', { turn: 1 })
  session.append('step/start', { turn: 1, step: 1 })
  const original = session.append('assistant/message', {
    turn: 1, step: 1, stream: [], usage: { inputTokens: 10, outputTokens: 2 },
    message: createMessage({ role: 'assistant', content: [{ type: 'text', text: 'original' }],
      source: { kind: 'model', provider: 'fixture', model: 'offline' } }),
  }, { surfaceOp: 'append' })
  session.append('step/end', { turn: 1, step: 1 })
  session.append('turn/end', { turn: 1, reason: { kind: 'completed' } })
  const edit = { sessionId: session.id, messageSeq: original.seq, blockIndex: 0,
    beforeText: 'original', text: 'corrected' }
  return { ctx, session, original, edit }
}

function restored(ctx: Context, session: Session) {
  const header = { ...session.header, delegationDepth: 0 }
  const restore = sessionFormatCatalog.createRestore(sessionFormatCatalog.encodeCurrentHeader(header, session.inheritedEventCount),
    { recovery: 'strict', validation: 'current' })
  for (const event of session.snapshotEvents()) {
    restore.decodeRow(JSON.parse(JSON.stringify(sessionFormatCatalog.encodeCurrentEvent(event as unknown as SessionFormatEvent))))
  }
  const artifact = restore.finish()
  return replaySessionFixture(ctx, {
    id: session.id, events: artifact.events as SessionEvent[], header: artifact.header as unknown as SessionHeader,
    inheritedEventCount: SessionLogOffset(artifact.inheritedEventCount), eventState: 'detached',
  })
}

describe('assistant text corrections on the rc1 surface', () => {
  it('replaces only the corrected response, reloads, and makes identical retries idempotent', async () => {
    const { ctx, session, original, edit } = await fixture()
    const saved = saveAssistantText(session, edit)
    const replacement = session.eventAt(session.surface.nodes[0]!)
    expect(replacement).toMatchObject({ type: 'assistant/message',
      surfaceOp: { op: 'replace', startSeq: original.seq, endSeq: original.seq },
      data: { textEditSeq: saved.seq, message: { content: [{ type: 'text', text: 'corrected' }] } } })
    const reloaded = restored(ctx, session)
    expect(replacement?.sourceEventSeqs).toBeUndefined()
    expect(reloaded.deriveMessages()[0]?.content).toEqual([{ type: 'text', text: 'corrected' }])
    expect(reloaded.snapshotEvents().filter(event => event.type === 'assistant/message' && event.data.usage !== undefined)).toHaveLength(1)
    const before = reloaded.seq
    expect(saveAssistantText(reloaded, edit)).toEqual(saved)
    expect(reloaded.seq).toBe(before)
    const next = saveAssistantText(reloaded, { ...edit, beforeText: 'corrected', text: 'next' })
    const latest = reloaded.eventAt(reloaded.surface.nodes[0]!)
    expect(latest).toMatchObject({ surfaceOp: { startSeq: replacement!.seq, endSeq: replacement!.seq },
      data: { textEditSeq: next.seq, message: { content: [{ type: 'text', text: 'next' }] } } })
    expect(restored(ctx, reloaded).surface.nodes).toEqual(reloaded.surface.nodes)
  })

  it('repairs an existing correction after a failed replacement without duplicating it', async () => {
    const { ctx, session, original, edit } = await fixture()
    const correction = session.append('assistant/text-edit', {
      turn: 1, step: 1, messageSeq: original.seq,
      message: { ...original.data.message, content: [{ type: 'text', text: edit.text }] },
    })
    const reloaded = restored(ctx, session)
    expect(saveAssistantText(reloaded, edit)).toEqual({ text: edit.text, seq: correction.seq })
    expect(reloaded.snapshotEvents().filter(event => event.type === 'assistant/text-edit')).toHaveLength(1)
    expect(reloaded.surface.nodes).toHaveLength(1)
    expect(reloaded.eventAt(reloaded.surface.nodes[0]!)).toMatchObject({ surfaceOp: { startSeq: original.seq, endSeq: original.seq },
      data: { textEditSeq: correction.seq, message: { content: [{ type: 'text', text: edit.text }] } } })
    const before = reloaded.seq
    saveAssistantText(reloaded, edit)
    expect(reloaded.seq).toBe(before)
    expect(restored(ctx, reloaded).surface.nodes).toEqual(reloaded.surface.nodes)
  })

  it('rejects a stale edit without changing another response', async () => {
    const { session, edit } = await fixture()
    saveAssistantText(session, edit)
    const before = session.seq
    expect(() => saveAssistantText(session, { ...edit, text: 'stale overwrite' }))
      .toThrow('This text changed elsewhere')
    expect(session.seq).toBe(before)
  })

  it.each(['append', 'step', 'message', 'stream', 'usage'] as const)('rejects a forged correction replacement: %s', async kind => {
    const { ctx, session, edit } = await fixture()
    saveAssistantText(session, edit)
    const events = structuredClone(session.snapshotEvents())
    const replacement = events.at(-1)!
    if (replacement.type !== 'assistant/message') throw new Error('expected replacement')
    if (kind === 'append') replacement.surfaceOp = 'append'
    if (kind === 'step') replacement.data.step = 2
    if (kind === 'message') replacement.data.message = { ...replacement.data.message,
      id: 'other-response' as typeof replacement.data.message.id }
    if (kind === 'stream') replacement.data.stream = [{ type: 'text-chunks', time0: 1, index: 0, dt: [], texts: ['forged'] }]
    if (kind === 'usage') replacement.data.usage = { inputTokens: 1, outputTokens: 1 }
    expect(() => replaySessionFixture(ctx, {
      id: session.id, events, header: session.header, inheritedEventCount: SessionLogOffset(0), eventState: 'detached',
    }))
      .toThrow('assistant text replacement must apply its saved correction')
  })
})
