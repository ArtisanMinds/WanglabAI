// @vitest-environment jsdom
import { Context } from '@deepseek-ai/cordis'
import { createElement, type ComponentType } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyEmbeddedTerminal, type EmbeddedTerminalFace } from '../src/client/embedded.tsx'

afterEach(() => { vi.unstubAllGlobals(); document.querySelector('base')?.remove() })

async function surface() {
  vi.stubGlobal('__DSH_SESSION_ID__', 'session-a')
  vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-a')
  const base = document.createElement('base')
  base.href = 'http://localhost/chats/a/'
  document.head.append(base)
  const ctx = new Context()
  let title: ComponentType<PropsRuntime<'sidebar.right.pane.tab.title'> & PropsLocale<'sidebarTerminal'>> | undefined
  let inject: ((id: SessionId) => EmbeddedTerminalFace) | undefined
  ctx.provide('locale', { bind: () => (key: string) => key, register: () => () => {} } as never)
  ctx.provide('sidebarRightTabs', { register: () => () => {} } as never)
  ctx.provide('sidebarRight', { registerCloseHandler: () => () => {} } as never)
  ctx.provide('shortcuts', { register: () => () => {} } as never)
  ctx.provide('slots', {
    inject: (_name: string, register: () => () => void) => register(),
    register: (entry: { name: string; locale?: string; inject?: typeof inject }, component: typeof title) => {
      if (entry.name === 'sidebar.right.pane.tab.title') { expect(entry.locale).toBe('sidebarTerminal'); title = component }
      if (entry.inject !== undefined) inject = entry.inject
      return () => {}
    },
  } as never)
  const fiber = ctx.plugin({ apply: ctx => applyEmbeddedTerminal(ctx, { getSnapshot: () => ({ revision: 1 }) as never, subscribe: () => () => {} }) })
  await fiber.await()
  if (inject === undefined) throw new Error('Terminal body missing')
  return { inject, title, dispose: () => fiber.dispose() }
}

const lease = (id = 'lease-a') => ({ lease: id,
  wsPath: `_wangh/terminal/ws?slot=0&lease=${id}`,
  closePath: `_wangh/terminal?slot=0&lease=${id}`,
})

describe('embedded terminal ownership', () => {
  it('shows the localized semantic title without a persisted path or id', async () => {
    const h = await surface()
    try {
      if (h.title === undefined) throw new Error('Terminal title missing')
      const html = renderToStaticMarkup(createElement(h.title, { t: () => '终端', useTabInfo: () => ({ tab: { title: '/private/session-id' } }) } as never))
      expect(html).toContain('终端')
      expect(html).not.toContain('/private/session-id')
    } finally { await h.dispose() }
  })
  it('captures its chat route and releases each owned lease once', async () => {
    const h = await surface()
    const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(async () => Response.json(lease()))
    vi.stubGlobal('fetch', fetch)
    try {
      const face = h.inject('session-a' as SessionId)
      const result = await face.createTerminal('session-a', 0)
      expect(String(fetch.mock.calls[0]?.[0])).toBe('http://localhost/chats/a/_wangh/terminal')
      face.closeTerminal(result.closePath)
      face.closeTerminal(result.closePath)
      expect(fetch).toHaveBeenCalledTimes(2)
      expect(fetch.mock.calls[1]?.[1]).toMatchObject({ method: 'DELETE' })
    } finally { await h.dispose() }
  })

  it('releases a valid close lease when the returned socket path is malformed', async () => {
    const h = await surface()
    const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(async () => Response.json({ ...lease(), wsPath: 'http://[' }))
    vi.stubGlobal('fetch', fetch)
    try {
      await expect(h.inject('session-a' as SessionId).createTerminal('session-a', 0)).rejects.toThrow('unavailable')
      expect(fetch).toHaveBeenCalledTimes(2)
      expect(fetch.mock.calls[1]?.[1]).toMatchObject({ method: 'DELETE' })
    } finally { await h.dispose() }
  })

  it('refuses another chat and an account change without creating a terminal', async () => {
    const h = await surface()
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    try {
      await expect(h.inject('session-b' as SessionId).createTerminal('session-b', 0)).rejects.toThrow('unavailable')
      const face = h.inject('session-a' as SessionId)
      vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'account-b')
      await expect(face.createTerminal('session-a', 0)).rejects.toThrow('unavailable')
      expect(fetch).not.toHaveBeenCalled()
    } finally { await h.dispose() }
  })

  it('serializes pending creation for the same slot', async () => {
    const h = await surface()
    let resolveFirst: ((value: Response) => void) | undefined
    const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>()
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockResolvedValue(Response.json(lease('lease-b')))
    vi.stubGlobal('fetch', fetch)
    try {
      const face = h.inject('session-a' as SessionId)
      const first = face.createTerminal('session-a', 0)
      const second = face.createTerminal('session-a', 0)
      expect(fetch).toHaveBeenCalledTimes(1)
      resolveFirst!(Response.json(lease()))
      expect((await first).lease).toBe('lease-a')
      expect((await second).lease).toBe('lease-b')
      expect(fetch).toHaveBeenCalledTimes(2)
    } finally { await h.dispose() }
  })
})
