/** Host context insertion is separate from submit and preserves the user's draft. */
export interface HostDraftInsertion {
  readonly type: 'wangh:dsh:insert-draft'
  readonly sessionId: string
  readonly requestId: string
  readonly text: string
}

/** @param value - cross-frame message. @returns a bounded insertion request, if addressed to this bridge. */
export function hostDraftInsertion(value: unknown): HostDraftInsertion | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const data = value as Record<string, unknown>
  if (data.type !== 'wangh:dsh:insert-draft' || typeof data.sessionId !== 'string'
    || typeof data.requestId !== 'string' || data.requestId.length > 128
    || typeof data.text !== 'string' || data.text.trim() === '' || data.text.length > 32_000) return undefined
  return { type: data.type, sessionId: data.sessionId, requestId: data.requestId, text: data.text }
}

/** @param draft - current user draft. @param text - context to append. @returns insertion text keeping existing content intact. */
export function appendedDraftContext(draft: string, text: string): string {
  return `${draft.trim() ? '\n\n' : ''}${text}\n\n`
}
