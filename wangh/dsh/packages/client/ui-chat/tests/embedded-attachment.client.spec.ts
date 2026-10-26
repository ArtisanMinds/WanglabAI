import { afterEach, describe, expect, it, vi } from 'vitest'
import { AttachmentId } from '@deepseek-ai/dsh-attachment'
import { openEmbeddedAttachment } from '../src/client/embedded-attachment.ts'

const attachment = { attachmentId: AttachmentId(`sha256:${'a'.repeat(64)}`), name: 'paste.txt', bytes: 12 }

function setup() {
  const postMessage = vi.fn()
  const host = { __DSH_BASE_PATH__: '/api/v1/wanglab/dsh/chats/chat-1', __DSH_SESSION_ID__: 'session-1',
    parent: { postMessage }, location: { origin: 'https://example.test' } }
  const fetcher = vi.fn()
  const openFile = vi.fn(async (_path: string) => {})
  vi.stubGlobal('window', host)
  vi.stubGlobal('fetch', fetcher)
  return { host, fetcher, openFile, postMessage }
}

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers() })

describe('embedded upload preview', () => {
  it('opens the tracked renamed file through the workspace navigation', async () => {
    const { fetcher, openFile, postMessage } = setup()
    fetcher.mockResolvedValue(new Response(JSON.stringify({ id: 'original-1', path: '.folder-files/renamed.md' })))
    await openEmbeddedAttachment('session-1', attachment, openFile)
    expect(fetcher).toHaveBeenCalledWith('/api/v1/wanglab/dsh/chats/chat-1/_wangh/attachments/resolve', expect.objectContaining({
      method: 'POST', credentials: 'same-origin', body: JSON.stringify({ ...attachment, sessionId: 'session-1' }),
    }))
    expect(openFile).toHaveBeenCalledWith('.folder-files/renamed.md')
    expect(postMessage).not.toHaveBeenCalled()
  })

  it('opens the retained original when its workspace copy is missing', async () => {
    const { fetcher, openFile, postMessage } = setup()
    fetcher.mockResolvedValue(new Response(JSON.stringify({ id: 'original-1', path: null })))
    await openEmbeddedAttachment('session-1', attachment, openFile)
    expect(openFile).not.toHaveBeenCalled()
    expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:file-preview', src: '/api/v1/files/original-1/content' }, 'https://example.test')
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it.each(['network', 'bad-json', 'unauthorized'])('retains the existing original-preview path on %s failures', async failure => {
    const { fetcher, openFile, postMessage } = setup()
    if (failure === 'network') fetcher.mockRejectedValue(new Error('offline'))
    else fetcher.mockResolvedValue(failure === 'bad-json' ? new Response('invalid') : new Response('', { status: 403 }))
    await openEmbeddedAttachment('session-1', attachment, openFile)
    expect(openFile).not.toHaveBeenCalled()
    expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:file-preview', attachment }, 'https://example.test')
  })

  it.each(['__DSH_SESSION_ID__', '__DSH_BASE_PATH__'] as const)('discards late results after the %s binding changes', async key => {
    const { host, fetcher, openFile, postMessage } = setup()
    let finish!: (value: Response) => void
    fetcher.mockReturnValue(new Promise<Response>(resolve => { finish = resolve }))
    const pending = openEmbeddedAttachment('session-1', attachment, openFile)
    host[key] = 'changed'
    finish(new Response(JSON.stringify({ id: 'original-1', path: 'renamed.md' })))
    await pending
    expect(openFile).not.toHaveBeenCalled()
    expect(postMessage).not.toHaveBeenCalled()
  })

  it('does not act on an already stale session or a server binding conflict', async () => {
    const { fetcher, openFile, postMessage } = setup()
    await openEmbeddedAttachment('old-session', attachment, openFile)
    expect(fetcher).not.toHaveBeenCalled()
    fetcher.mockResolvedValue(new Response('', { status: 409 }))
    await openEmbeddedAttachment('session-1', attachment, openFile)
    expect(openFile).not.toHaveBeenCalled()
    expect(postMessage).not.toHaveBeenCalled()
  })

  it('releases a stalled workspace lookup into original preview', async () => {
    vi.useFakeTimers()
    const { fetcher, openFile, postMessage } = setup()
    fetcher.mockImplementation((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
      init.signal?.addEventListener('abort', () => { reject(new Error('aborted')) }, { once: true })
    }))
    const pending = openEmbeddedAttachment('session-1', attachment, openFile)
    await vi.advanceTimersByTimeAsync(10_000)
    await pending
    expect(openFile).not.toHaveBeenCalled()
    expect(postMessage).toHaveBeenCalledTimes(1)
  })
})
