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
  const bodies = new Map<string, (id: SessionId) => EmbeddedTerminalFace>()
  const tabs = new Map<string, { kind: string; guide?: unknown }>()
  ctx.provide('locale', { bind: () => (key: string) => key, register: () => () => {} } as never)
  ctx.provide('sidebarRightTabs', { register: (tab: { id: string; kind: string; guide?: unknown }) => {
    tabs.set(tab.id, tab)
    return () => { tabs.delete(tab.id) }
  } } as never)
  ctx.provide('sidebarRight', { registerCloseHandler: () => () => {} } as never)
  ctx.provide('shortcuts', { register: () => () => {} } as never)
  ctx.provide('slots', {
    inject: (_name: string, register: () => () => void) => register(),
    register: (entry: { name: string; key: string; locale?: string; inject?: (id: SessionId) => EmbeddedTerminalFace }, component: typeof title) => {
      if (entry.name === 'sidebar.right.pane.tab.title') { expect(entry.locale).toBe('sidebarTerminal'); title = component }
      if (entry.inject !== undefined) bodies.set(entry.key, entry.inject)
      return () => {}
    },
  } as never)
  const fiber = ctx.plugin({ apply: ctx => applyEmbeddedTerminal(ctx, { getSnapshot: () => ({ revision: 1 }) as never, subscribe: () => () => {} }) })
  await fiber.await()
  const inject = bodies.get('@deepseek-ai/dsh-client-ui-sidebar-terminal')
  if (inject === undefined) throw new Error('Terminal body missing')
  return { inject, bodies, tabs, title, dispose: () => fiber.dispose() }
}

const lease = (id = 'lease-a') => ({ lease: id,
  wsPath: `_wangh/terminal/ws?slot=0&lease=${id}`,
  closePath: `_wangh/terminal?slot=0&lease=${id}`,
})

describe('embedded terminal ownership', () => {
  it('lists one terminal entry and restores a persisted GPU tab with a CPU lease', async () => {
    vi.stubGlobal('__WANGLAB_GPU_TERMINAL__', true)
    const h = await surface()
    const fetch = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(async () => Response.json(lease()))
    vi.stubGlobal('fetch', fetch)
    try {
      expect([...h.tabs.values()].filter(tab => tab.guide !== undefined).map(tab => tab.kind)).toEqual(['terminal'])
      const legacy = [...h.tabs].find(([, tab]) => tab.kind === 'gpu-terminal')
      const face = legacy === undefined ? undefined : h.bodies.get(legacy[0])?.('session-a' as SessionId)
      if (face === undefined) throw new Error('Persisted terminal body missing')
      await face.createTerminal('session-a', 0)
      expect(fetch.mock.calls[0]?.[1]?.body).toBe(JSON.stringify({ slot: 0 }))
      expect(() => face.connectTerminal(`${lease().wsPath}&gpu=true`)).toThrow('unavailable')
    } finally { await h.dispose() }
  })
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
