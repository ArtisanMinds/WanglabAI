/** Conflict-checked text corrections retain original usage and timed streams. */
import { SessionSeq, type Session } from '@deepseek-ai/dsh-session'
import { RemoteError } from '@deepseek-ai/dsh-typert-protocol'
import type { SessionEditAssistantTextRequest } from './types.ts'

/**
 * Save one text block of an idle response without issuing another model request.
 * @param session - authorized idle Session.
 * @param edit - original response and the editor's captured text baseline.
 * @returns committed text and correction sequence.
 */
export function saveAssistantText(session: Session, edit: SessionEditAssistantTextRequest): { text: string; seq: number } {
  const original = session.eventAt(SessionSeq(edit.messageSeq))
  if (original?.type !== 'assistant/message' || original.surfaceOp !== 'append') {
    throw new RemoteError('session/message-not-found', 'This response is no longer available.', {})
  }
  let message = original.data.message
  let revisionSeq = original.seq
  for (let cursor = session.seq - 1; cursor > original.seq; cursor--) {
    const event = session.eventAt(SessionSeq(cursor))
    if (event?.type === 'assistant/text-edit' && event.data.messageSeq === original.seq) {
      message = event.data.message
      revisionSeq = event.seq
      break
    }
  }
  const block = message.content[edit.blockIndex]
  if (block?.type !== 'text') throw new RemoteError('session/message-not-found', 'This text block is unavailable.', {})
  const alreadySaved = block.text === edit.text
  if (!alreadySaved && block.text !== edit.beforeText) throw new RemoteError('session/message-conflict', 'This text changed elsewhere. Reopen the editor.', {})
  const { replayState: _replayState, ...source } = message.source
  const updated = {
    ...message, source,
    content: message.content.map((part, index) => index === edit.blockIndex ? { ...block, text: edit.text } : part),
  }
  const currentSeq = session.surface.nodes.find(seq => {
    const event = session.eventAt(seq)
    return event?.type === 'assistant/message' && event.data.message.id === original.data.message.id
  })
  const correction = alreadySaved ? { seq: revisionSeq } : session.append('assistant/text-edit', {
    turn: original.data.turn, step: original.data.step, messageSeq: original.seq, message: updated,
  })
  const current = currentSeq === undefined ? undefined : session.eventAt(currentSeq)
  // A retained correction can outlive a failed surface publication. A retry
  // repairs that exact message without appending another correction.
  if (current?.type === 'assistant/message' && current.data.textEditSeq !== correction.seq
    && !(alreadySaved && revisionSeq === original.seq)) {
    session.append('assistant/message', {
      turn: original.data.turn, step: original.data.step, message: updated, textEditSeq: correction.seq, stream: [],
    }, { surfaceOp: { op: 'replace', startSeq: current.seq, endSeq: current.seq } })
  }
  return { text: edit.text, seq: correction.seq }
}
