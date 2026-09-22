/** Durable, conflict-checked corrections to an existing assistant response. */
import type { Session, SessionEvent } from '@deepseek-ai/dsh-session'
import type { RequestPayload } from './api/rpc-map.ts'

function editableResponse(events: readonly SessionEvent[], messageSeq: number) {
  const original = events[messageSeq]
  if (original?.type !== 'assistant/message' || original.surfaceOp !== 'append') return
  for (let index = events.length - 1; index > original.seq; index--) {
    const event = events[index]
    if (event?.type === 'assistant/text-edit' && event.data.messageSeq === original.seq) {
      return { original, message: event.data.message, revisionSeq: event.seq }
    }
  }
  return { original, message: original.data.message, revisionSeq: original.seq }
}

/**
 * Save one text block, retaining the original message, tool calls, usage, and timestamps.
 * @param session - idle session authorized by the API owner.
 * @param edit - original message sequence and the editor's captured text baseline.
 * @returns saved text and the durable correction sequence, or a user-actionable rejection.
 */
export function saveAssistantText(session: Session, edit: RequestPayload<'session.editAssistantText'>):
  | { ok: true; text: string; seq: number }
  | { ok: false; code: 'message-not-found' | 'message-conflict' } {
  const events = session.events
  const response = editableResponse(events, edit.messageSeq)
  if (response === undefined) return { ok: false, code: 'message-not-found' }
  const { original, message, revisionSeq } = response
  const block = message.content[edit.blockIndex]
  if (block?.type !== 'text') return { ok: false, code: 'message-not-found' }
  if (block.text === edit.text) return { ok: true, text: edit.text, seq: revisionSeq }
  if (block.text !== edit.beforeText) return { ok: false, code: 'message-conflict' }
  // Provider signatures and response cursors attest to the unedited output.
  const { replayState: _replayState, ...source } = message.source
  const updated = {
    ...message,
    source,
    content: message.content.map((part, index) => index === edit.blockIndex ? { ...block, text: edit.text } : part),
  }
  const currentSeq = session.surface.nodes.find(seq => {
    const event = events[seq]
    return event?.type === 'assistant/message' && event.data.message.id === original.data.message.id
  })
  const correction = session.append('assistant/text-edit', {
    turn: original.data.turn, step: original.data.step, messageSeq: original.seq, message: updated,
  })
  // An already compacted reply remains editable in the transcript without restoring discarded context.
  if (currentSeq !== undefined) {
    session.append('assistant/message', {
      turn: original.data.turn, step: original.data.step, message: updated, textEditSeq: correction.seq,
    }, { surfaceOp: { op: 'replace', start: currentSeq, end: currentSeq }, sourceEventSeqs: [currentSeq] })
  }
  return { ok: true, text: edit.text, seq: correction.seq }
}

/**
 * Carry the visible corrections into a new branch without rewriting its inherited event prefix.
 * @param session - idle child whose seed is the selected source prefix.
 * @param sourceEvents - stable source log captured for the fork.
 * @param seedLength - exclusive source boundary inherited by the child.
 */
export function inheritAssistantTextEdits(session: Session, sourceEvents: readonly SessionEvent[], seedLength: number): void {
  const revisions = new Map<number, SessionEvent<'assistant/text-edit'>>()
  for (let index = seedLength; index < sourceEvents.length; index++) {
    const event = sourceEvents[index]
    if (event?.type === 'assistant/text-edit' && event.data.messageSeq < seedLength) {
      revisions.set(event.data.messageSeq, event)
    }
  }
  for (const { data } of revisions.values()) {
    const response = editableResponse(session.events, data.messageSeq)
    if (response === undefined) throw new Error('Fork correction has no inherited assistant response')
    for (const [blockIndex, part] of data.message.content.entries()) {
      const before = response.message.content[blockIndex]
      if (part.type !== 'text' || before?.type !== 'text' || part.text === before.text) continue
      const saved = saveAssistantText(session, {
        sessionId: session.id, messageSeq: data.messageSeq, blockIndex, beforeText: before.text, text: part.text,
      })
      if (!saved.ok) throw new Error(`Could not inherit assistant correction: ${saved.code}`)
    }
  }
}
