// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { DSH_NOTIFICATION_MESSAGE, notificationsApi, publishEmbeddedNotification } from '../src/client/notifier.ts'

describe('embedded notification boundary', () => {
  it('does not request Notification permission from an iframe', () => {
    vi.stubGlobal('Notification', class {})
    const top = window.top
    Object.defineProperty(window, 'top', { configurable: true, value: {} })
    expect(notificationsApi()).toBeUndefined()
    Object.defineProperty(window, 'top', { configurable: true, value: top })
    vi.unstubAllGlobals()
  })

  it('publishes a completion payload through the embedded host bridge', () => {
    const postMessage = vi.fn()
    const host = { postMessage } as unknown as Window
    vi.stubGlobal('__DSH_EMBED_HOST__', host)
    const top = window.top
    Object.defineProperty(window, 'top', { configurable: true, value: host })
    const sent = publishEmbeddedNotification({
      type: DSH_NOTIFICATION_MESSAGE,
      sessionId: 'session-1',
      turn: 3,
      title: 'Completed',
      body: 'Done',
      reason: 'completed',
      tag: 'dsh-notification-session-1-3',
      requireInteraction: false,
    })
    expect(sent).toBe(true)
    expect(postMessage).toHaveBeenCalledWith(expect.objectContaining({ type: DSH_NOTIFICATION_MESSAGE, sessionId: 'session-1', turn: 3 }), expect.any(String))
    Object.defineProperty(window, 'top', { configurable: true, value: top })
    vi.unstubAllGlobals()
  })
})
