/** Share the embedding host's Full access dialog with its General Settings. */

/**
 * Ask the same-origin host for explicit permission confirmation.
 * @param host - embedded conversation window.
 * @param sessionId - conversation that owns the pending permission change.
 * @param signal - cancels the dialog when the conversation unmounts or becomes busy.
 * @returns whether the user confirmed for this conversation.
 */
export function requestFullAccessConfirmation(host: Window, sessionId: string, signal: AbortSignal): Promise<boolean> {
  if (signal.aborted) return Promise.resolve(false)
  const parent = host.parent
  const origin = host.location.origin
  const requestId = host.crypto.randomUUID()
  return new Promise((resolve) => {
    const finish = (confirmed: boolean): void => {
      host.removeEventListener('message', receive)
      signal.removeEventListener('abort', cancel)
      resolve(confirmed)
    }
    const cancel = (): void => {
      parent.postMessage({ type: 'wangh:dsh:full-access-cancel', requestId, sessionId }, origin)
      finish(false)
    }
    const receive = (event: MessageEvent): void => {
      if (event.source !== parent || event.origin !== origin) return
      const data = event.data as Record<string, unknown> | null
      if (data?.type !== 'wangh:dsh:full-access-result' || data.requestId !== requestId ||
        data.sessionId !== sessionId || typeof data.confirmed !== 'boolean') return
      finish(data.confirmed)
    }
    host.addEventListener('message', receive)
    signal.addEventListener('abort', cancel, { once: true })
    parent.postMessage({ type: 'wangh:dsh:full-access-request', requestId, sessionId }, origin)
  })
}
