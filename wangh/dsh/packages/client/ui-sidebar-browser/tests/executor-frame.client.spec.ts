// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ExecutorPresentation } from '../src/client/executor/ExecutorPresentation.ts'
import { createExecutorPage } from '../src/client/executor/pages.ts'

const presentations: ExecutorPresentation[] = []
const root = '/api/v1/wanglab/dsh/chats/first/_wangh/browser'
const events = () => ({ loaded: vi.fn(), failed: vi.fn(), remounted: vi.fn() })
const navigation = (revision: number) => ({
  revision, sandboxed: true,
  target: { kind: 'https' as const, url: `https://example.test/${revision}`, title: 'example.test' },
})
const response = (revision: number) => new Response(JSON.stringify({ id: 'session', viewPath: `/view/${revision}` }))

afterEach(() => {
  for (const presentation of presentations.splice(0)) presentation.dispose()
  document.body.replaceChildren()
  vi.unstubAllGlobals()
})

describe('Executor Browser presentation', () => {
  it('keeps a cached page alive and closes the session once when leaving the document', async () => {
    vi.stubGlobal('__DSH_BASE_PATH__', root.replace('/_wangh/browser', ''))
    const fetch = vi.fn().mockResolvedValueOnce(response(1)).mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetch)
    const presentation = new ExecutorPresentation(events())
    presentations.push(presentation)
    presentation.show(navigation(1))
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
    window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }))
    expect(fetch).toHaveBeenCalledTimes(1)
    window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: false }))
    presentation.dispose()
    expect(fetch.mock.calls.map(([, options]) => options.method)).toEqual(['POST', 'DELETE'])
  })

  it('reuses a pending session for the newest navigation and keeps the frame isolated', async () => {
    vi.stubGlobal('__DSH_BASE_PATH__', root.replace('/_wangh/browser', ''))
    let finish!: (value: Response) => void
    const pending = new Promise<Response>(resolve => { finish = resolve })
    const fetch = vi.fn().mockImplementationOnce(() => pending)
      .mockResolvedValueOnce(response(3)).mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetch)
    const presentation = new ExecutorPresentation(events())
    presentations.push(presentation)
    const host = document.createElement('div')
    host.id = 'browser-viewport'
    document.body.append(host)
    presentation.mount(host.id)
    presentation.show(navigation(1))
    await vi.waitFor(() => { expect(fetch).toHaveBeenCalledTimes(1) })
    presentation.show(navigation(2))
    presentation.show(navigation(3))
    finish(response(1))
    await vi.waitFor(() => { expect(host.querySelector('iframe')?.getAttribute('src')).toBe('/view/3') })
    expect(fetch.mock.calls.map(([url, options]) => [url, options.method])).toEqual([
      [`${root}/sessions`, 'POST'], [`${root}/sessions/session`, 'PATCH'],
    ])
    expect(JSON.parse(fetch.mock.calls[1]![1].body)).toEqual({ url: 'https://example.test/3' })
    expect(host.querySelector('iframe')?.getAttribute('sandbox')).not.toContain('allow-same-origin')
    expect(host.querySelector('iframe')?.getAttribute('sandbox')).toContain('allow-scripts')
  })

  it.each([
    [404, 'Browser session expired', true],
    [404, 'Browser session not found', true],
    [404, 'Chat not found', false],
    [403, 'Browser session not found', false],
  ] as const)('renews only a stale session (%s %s)', async (status, detail, renew) => {
    vi.stubGlobal('__DSH_BASE_PATH__', root.replace('/_wangh/browser', ''))
    const fetch = vi.fn().mockResolvedValueOnce(response(1))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail }), { status }))
      .mockResolvedValueOnce(response(2)).mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetch)
    const callbacks = events()
    const presentation = new ExecutorPresentation(callbacks)
    presentations.push(presentation)
    presentation.show(navigation(1))
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
    presentation.show(navigation(2))
    if (renew) {
      await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(3))
      expect(fetch.mock.calls[2]).toEqual([`${root}/sessions`, expect.objectContaining({ method: 'POST' })])
      expect(callbacks.failed).not.toHaveBeenCalled()
    } else {
      await vi.waitFor(() => expect(callbacks.failed).toHaveBeenCalledWith(2))
      expect(fetch).toHaveBeenCalledTimes(2)
    }
  })

  it('closes a late created session through its original chat after disposal', async () => {
    vi.stubGlobal('__DSH_BASE_PATH__', root.replace('/_wangh/browser', ''))
    let finish!: (value: Response) => void
    const fetch = vi.fn().mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve }))
      .mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetch)
    const callbacks = events()
    const presentation = new ExecutorPresentation(callbacks)
    presentations.push(presentation)
    presentation.show(navigation(1))
    await vi.waitFor(() => { expect(fetch).toHaveBeenCalledTimes(1) })
    presentation.show(navigation(2))
    vi.stubGlobal('__DSH_BASE_PATH__', '/api/v1/wanglab/dsh/chats/second')
    presentation.dispose()
    finish(response(1))
    await vi.waitFor(() => { expect(fetch).toHaveBeenCalledTimes(2) })
    expect(fetch.mock.calls[1]).toEqual([`${root}/sessions/session`, expect.objectContaining({ method: 'DELETE' })])
    expect(callbacks.failed).not.toHaveBeenCalled()
    expect(callbacks.loaded).not.toHaveBeenCalled()
  })

  it('uses the native frame with a fixed sandbox and releases its session', async () => {
    vi.stubGlobal('__DSH_BASE_PATH__', root.replace('/_wangh/browser', ''))
    const fetch = vi.fn().mockResolvedValueOnce(response(1)).mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetch)
    const page = createExecutorPage({ initial: undefined, persist: vi.fn(), openRequested: vi.fn() })
    expect(page.frame.sandbox).toBeUndefined()
    page.frame.loadUrl(navigation(1).target)
    await vi.waitFor(() => { expect(fetch).toHaveBeenCalledTimes(1) })
    await vi.waitFor(() => { expect(page.frame.getSnapshot().sandboxEnabled).toBeUndefined() })
    // Let the session response complete before closing the native frame.
    await Promise.resolve()
    await page.frame.dispose()
    await vi.waitFor(() => { expect(fetch.mock.calls.at(-1)?.[1]).toMatchObject({ method: 'DELETE' }) })
  })

  it.each([true, false])('shows the managed stream and observes model navigation (direct Chrome session %s)', async direct => {
    vi.stubGlobal('__DSH_BASE_PATH__', root.replace('/_wangh/browser', ''))
    const sessions = [
      ...direct ? [] : [{ id: 'session', mode: 'proxy', chrome_available: true, viewPath: '/view/proxy' }],
      { id: 'session', mode: 'chrome', viewPath: '/view/chrome/stream' },
      { id: 'session', mode: 'proxy', viewPath: '/view/returned' },
    ]
    const fetch = vi.fn(async () => new Response(JSON.stringify(sessions.shift() ?? {})))
    vi.stubGlobal('fetch', fetch)
    const connected: Socket[] = []
    class Socket {
      static readonly OPEN = 1
      readonly readyState = 1
      readonly send = vi.fn()
      readonly close = vi.fn()
      onopen?: () => void
      onmessage?: (event: { data: string }) => void
      constructor(readonly url: URL) { connected.push(this) }
    }
    vi.stubGlobal('WebSocket', Socket)
    vi.stubGlobal('ResizeObserver', class {
      observe(): void {}
      disconnect(): void {}
    })
    const page = createExecutorPage({ initial: undefined, persist: vi.fn(), openRequested: vi.fn() })
    const host = document.createElement('div')
    host.id = 'browser-viewport'
    document.body.append(host)
    const unmount = page.presentation.mount(host.id)
    page.presentation.setVisible?.(true)
    page.frame.loadUrl(navigation(1).target)
    if (!direct) {
      await vi.waitFor(() => { expect(host.querySelector('iframe')?.getAttribute('src')).toBe('/view/proxy') })
      expect(connected).toHaveLength(0)
      page.frame.setMode?.('chrome')
    }
    await vi.waitFor(() => { expect(connected).toHaveLength(1) })
    expect(host.querySelector('iframe')).toBeNull()
    expect(connected[0]?.url.pathname).toBe('/view/chrome/stream')
    connected[0]?.onopen?.()
    expect(connected[0]?.send).toHaveBeenCalledWith(JSON.stringify({ type: 'visibility', visible: true }))
    connected[0]?.onmessage?.({ data: JSON.stringify({ type: 'state', url: 'https://example.test/model', title: 'Model navigation', canGoBack: true, canGoForward: false }) })
    expect(page.frame.getSnapshot()).toMatchObject({ mode: 'chrome', address: 'observed', canGoBack: true,
      target: { url: 'https://example.test/model', title: 'Model navigation' } })
    page.presentation.setVisible?.(false)
    expect(connected[0]?.close).toHaveBeenCalledOnce()
    page.frame.setMode?.('proxy')
    await vi.waitFor(() => { expect(host.querySelector('iframe')?.getAttribute('src')).toBe('/view/returned') })
    expect(page.frame.getSnapshot()).toMatchObject({ mode: 'proxy', target: { url: 'https://example.test/model' } })
    unmount()
    await page.frame.dispose()
  })
})
