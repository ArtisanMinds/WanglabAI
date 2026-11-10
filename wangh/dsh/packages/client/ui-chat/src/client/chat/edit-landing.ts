/** Screen position of an accepted message edit, carried from the replaced Session's view to its replacement. */

/** Where the edited user row sat in the shared scrollport when its replacement was accepted. */
export interface EditLanding {
  /** Row top relative to the scrollport's top edge. */
  readonly offset: number
  /** Turn of the edited row; the replacement prompt opens this Turn or a later one. */
  readonly turn: number
}

// One edit can be in flight per document, so a single slot cannot leak.
let pending: { readonly sessionId: string; readonly landing: EditLanding } | undefined

/**
 * Measure the pending edit bubble before the host retargets to its replacement.
 * @param sessionId - replacement Session whose first view adopts the position.
 */
export function captureEditLanding(sessionId: string): void {
  pending = undefined
  const marker = document.querySelector<HTMLElement>('[data-message-replacing]')
  const row = marker?.closest<HTMLElement>('[data-chat-flow-key]')
  const scroller = row?.closest<HTMLElement>('[data-conversation-scroll]')
  const turn = Number(row?.dataset.chatTurn)
  if (row == null || scroller == null || !Number.isSafeInteger(turn)) return
  const top = row.getBoundingClientRect().top - scroller.getBoundingClientRect().top
  // A partly scrolled-off bubble lands fully visible instead of above the edge.
  const offset = Math.max(0, Math.min(top, scroller.clientHeight - 48))
  pending = { sessionId, landing: { offset, turn } }
}

/**
 * Adopt the captured position once.
 * @param sessionId - Session whose view is opening.
 * @returns the edit landing for this Session, or undefined when none was captured.
 */
export function takeEditLanding(sessionId: string): EditLanding | undefined {
  if (pending === undefined || pending.sessionId !== sessionId) return undefined
  const { landing } = pending
  pending = undefined
  return landing
}
