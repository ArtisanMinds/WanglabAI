// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { requestFullAccessConfirmation } from '../src/client/host-permission-confirmation.ts'

function bridge() {
  const parent = { postMessage: vi.fn() }
  const host = Object.assign(new EventTarget(), {
    parent, location: { origin: 'https://seuai.chat' }, crypto,
  }) as unknown as Window
  const controller = new AbortController()
  const result = requestFullAccessConfirmation(host, 'session-1', controller.signal)
  const request = parent.postMessage.mock.calls[0]![0] as { requestId: string; sessionId: string }
  return { parent, host, controller, result, request }
}

describe('shared host permission confirmation', () => {
  it('accepts only a same-origin response from the parent for this request and session', async () => {
    const { host, parent, request, result } = bridge()
    const resolved = vi.fn()
    void result.then(resolved)
    const response = { ...request, type: 'wangh:dsh:full-access-result', confirmed: true }
    const send = (data: unknown, origin = host.location.origin, source = parent) => {
      host.dispatchEvent(new MessageEvent('message', { data, origin, source: source as unknown as Window }))
    }
    send(response, 'https://example.com')
    send(response, host.location.origin, { postMessage: vi.fn() })
    send({ ...response, sessionId: 'session-2' })
    send({ ...response, requestId: 'another-request' })
    await Promise.resolve()
    expect(resolved).not.toHaveBeenCalled()
    send(response)
    expect(await result).toBe(true)
  })

  it('closes a canceled request and ignores a late confirmation', async () => {
    const { host, parent, controller, request, result } = bridge()
    controller.abort()
    expect(parent.postMessage).toHaveBeenLastCalledWith({
      type: 'wangh:dsh:full-access-cancel', requestId: request.requestId, sessionId: request.sessionId,
    }, host.location.origin)
    host.dispatchEvent(new MessageEvent('message', {
      source: parent as unknown as Window, origin: host.location.origin,
      data: { ...request, type: 'wangh:dsh:full-access-result', confirmed: true },
    }))
    expect(await result).toBe(false)
  })
})
