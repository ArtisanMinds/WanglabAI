/** Executor lease adapter; the embedded product never opens Host-local shells. */
import { lazy, Suspense } from 'react'
import type { Context } from '@deepseek-ai/cordis'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { HostObservable, InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import type { ShortcutCommandId } from '@deepseek-ai/dsh-client-shortcuts/client'
import { IconTerminalOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { ThemeSnapshot } from '@deepseek-ai/dsh-client-ui-theme/client'
import { TerminalIcon } from './TerminalIcon.tsx'
import { en, zh } from './locales.ts'
import type {} from '@deepseek-ai/dsh-client-ui-sidebar-right/client'

export type TerminalSlot = 0 | 1 | 2 | 3
interface TerminalLease { lease: string; wsPath: string; closePath: string }
export interface EmbeddedTerminalFace {
  createTerminal: (chatId: string, slot: TerminalSlot) => Promise<TerminalLease>
  connectTerminal: (path: string) => WebSocket
  closeTerminal: (path: string) => void
}
const Panel = lazy(async () => ({ default: (await import('./terminal-renderers.ts')).EmbeddedTerminalPanel }))
interface Injected extends EmbeddedTerminalFace { slotFor: (tabId: TabId) => TerminalSlot | undefined; hooks: { theme: HostObservable<ThemeSnapshot> } }
function Body({ useTabInfo, sessionId, slotFor, useTheme, t, ...face }: PropsRuntime<'sidebar.right.pane.tab'> & PropsLocale<'sidebarTerminal'> & InjectFace<Injected>) {
  const { tab } = useTabInfo()
  const theme = useTheme(value => value)
  const slot = slotFor(tab.id)
  if (slot === undefined) return <div role="alert">{t('terminalLimit')}</div>
  return <Suspense fallback={null}><Panel {...face} id={tab.id} chatId={sessionId}
    slot={slot} active={tab.visible} theme={theme} t={t} /></Suspense>
}
function Title({ t }: PropsRuntime<'sidebar.right.pane.tab.title'> & PropsLocale<'sidebarTerminal'>) {
  return <><TerminalIcon />{t('title')}</>
}

/**
 * Bind account/chat-scoped HTTP leases and WebSockets to sidebar slots.
 * @param ctx - owning client services.
 * @param theme - the same application observable used by native terminal tabs.
 */
export function applyEmbeddedTerminal(ctx: Context, theme: HostObservable<ThemeSnapshot>): void {
  const namespace = 'sidebarTerminal'
  const id = '@deepseek-ai/dsh-client-ui-sidebar-terminal'
  const legacyGpuTab = { id: `${id}/gpu`, kind: 'gpu-terminal' }
  const t = ctx.locale.bind(namespace)
  const routes = new Map<SessionId, Injected>()
  const slots = new Map<SessionId, Map<TabId, TerminalSlot>>()
  const leases = new Set<string>()
  const closeTerminal = (path: string): void => {
    if (leases.delete(path)) void fetch(path, { method: 'DELETE', credentials: 'same-origin', keepalive: true })
      .catch((error: unknown) => { console.warn('Terminal lease cleanup failed', error) })
  }
  ctx.effect(() => () => { for (const path of leases) closeTerminal(path); routes.clear(); slots.clear() }, 'embedded terminal: cleanup')
  ctx.effect(() => ctx.locale.register(namespace, { zh, en }), 'embedded terminal: dictionaries')
  ctx.effect(() => ctx.sidebarRightTabs.register({ id, kind: 'terminal', multiple: true, keepMounted: true, priority: 'builtin', title: () => t('title'),
    guide: [{ id: 'new', order: 20, title: () => t('new'), description: () => t('description'), icon: IconTerminalOutlineRegular }],
  }), 'embedded terminal: type')
  // Restore persisted layouts using the standard terminal face and CPU slots.
  ctx.effect(() => ctx.sidebarRightTabs.register({ ...legacyGpuTab, multiple: true, keepMounted: true,
    priority: 'builtin', title: () => t('title'),
  }), 'embedded terminal: persisted terminal type')
  ctx.effect(() => ctx.shortcuts.register({
    id: 'terminal.new' as ShortcutCommandId, label: () => t('new'), aliases: ['new terminal', 'shell'],
    defaults: {
      'desktop:macos': { code: 'Backquote', modifiers: ['control'] },
      'desktop:windows': { code: 'Backquote', modifiers: ['control'] },
      'desktop:linux': { code: 'Backquote', modifiers: ['control'] },
      'web:macos': { code: 'Backquote', modifiers: ['control'] },
      'web:windows': { code: 'Backquote', modifiers: ['control'] },
    }, regions: ['page', 'editable', 'terminal'], modals: [],
    resolve: ({ target: element }) => {
      const target = ctx.sidebarRight.commandTarget(element)
      if (target === undefined) return { status: 'blocked', reason: t('shortcut.noSession') }
      return { status: 'handled', run: () => { ctx.sidebarRight.openTabFromTarget('terminal', target) } }
    },
  }), 'embedded terminal: shortcut')
  const inject = (sessionId: SessionId): Injected => {
    const existing = routes.get(sessionId)
    if (existing !== undefined) return existing
    const globals = globalThis as { __DSH_SESSION_ID__?: string; __DSH_STORAGE_NAMESPACE__?: string }
    if (globals.__DSH_SESSION_ID__ !== sessionId) return {
      hooks: { theme },
      slotFor: () => undefined,
      createTerminal: async () => { throw new Error(t('unavailable')) },
      connectTerminal: () => { throw new Error(t('unavailable')) },
      closeTerminal,
    }
    const base = new URL(document.baseURI)
    const account = globals.__DSH_STORAGE_NAMESPACE__
    const pending = new Map<TerminalSlot, Promise<TerminalLease>>()
    const leaseURL = (path: string, kind: 'ws' | 'close', slot?: TerminalSlot, lease?: string): URL | undefined => {
      let url: URL
      try { url = new URL(path, base) } catch (invalidLeasePath) {
        // A malformed wire path cannot identify a terminal lease.
        return undefined
      }
      const expected = new URL(`_wangh/terminal${kind === 'ws' ? '/ws' : ''}`, base)
      return ['http:', 'https:'].includes(url.protocol) && url.origin === base.origin
        && url.pathname === expected.pathname && url.username === '' && url.password === '' && url.hash === ''
        && (slot === undefined || url.searchParams.get('slot') === String(slot))
        && !url.searchParams.has('gpu')
        && (lease === undefined || url.searchParams.get('lease') === lease) ? url : undefined
    }
    const rowSlots = new Map<TabId, TerminalSlot>()
    slots.set(sessionId, rowSlots)
    const face: Injected = {
      hooks: { theme },
      slotFor(tabId) {
        const existing = rowSlots.get(tabId)
        if (existing !== undefined) return existing
        const next = ([0, 1, 2, 3] as const).find(slot => ![...rowSlots.values()].includes(slot))
        if (next === undefined) return undefined
        rowSlots.set(tabId, next)
        return next
      },
      createTerminal(_chatId, slot) {
        const previous = pending.get(slot)
        const create = async (): Promise<TerminalLease> => {
          if (globals.__DSH_STORAGE_NAMESPACE__ !== account) throw new Error(t('unavailable'))
          const response = await fetch(new URL('_wangh/terminal', base), { method: 'POST', credentials: 'same-origin',
            headers: { Accept: 'application/json', 'Content-Type': 'application/json' }, body: JSON.stringify({ slot }) })
          if (!response.ok) throw new Error(t('unavailable'))
          const value = await response.json() as Partial<TerminalLease>
          if (typeof value.lease !== 'string' || !value.lease || typeof value.closePath !== 'string') throw new Error(t('unavailable'))
          const close = leaseURL(value.closePath, 'close', slot, value.lease)
          if (close === undefined) throw new Error(t('unavailable'))
          leases.add(close.href)
          if (typeof value.wsPath !== 'string' || leaseURL(value.wsPath, 'ws', slot, value.lease) === undefined
            || globals.__DSH_STORAGE_NAMESPACE__ !== account) {
            closeTerminal(close.href)
            throw new Error(t('unavailable'))
          }
          return { lease: value.lease, wsPath: value.wsPath, closePath: close.href }
        }
        const task = previous === undefined ? create() : previous.then(create, create)
        pending.set(slot, task)
        void task.then(() => { if (pending.get(slot) === task) pending.delete(slot) },
          () => { if (pending.get(slot) === task) pending.delete(slot) })
        return task
      },
      connectTerminal(path) {
        const url = leaseURL(path, 'ws')
        if (url === undefined || globals.__DSH_STORAGE_NAMESPACE__ !== account) throw new Error(t('unavailable'))
        url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
        url.searchParams.set('flow_control', 'true')
        return new WebSocket(url.href)
      },
      closeTerminal,
    }
    routes.set(sessionId, face)
    const scope = ctx.get('sessions')?.scope(sessionId)
    scope?.effect(() => () => { routes.delete(sessionId); slots.delete(sessionId) }, 'embedded terminal: session route')
    return face
  }
  for (const { id: key, kind } of [{ id, kind: 'terminal' }, legacyGpuTab]) {
    ctx.effect(() => ctx.sidebarRight.registerCloseHandler(kind, (sessionId, tab) => {
      slots.get(sessionId)?.delete(tab.id)
    }), 'embedded terminal: slot retirement')
    ctx.effect(() => ctx.slots.inject('sidebar.right.pane.tab', () => ctx.slots.register({
      name: 'sidebar.right.pane.tab', key, locale: namespace, inject,
    }, Body)), 'embedded terminal: body')
    ctx.effect(() => ctx.slots.inject('sidebar.right.pane.tab.title', () => ctx.slots.register({
      name: 'sidebar.right.pane.tab.title', key, locale: namespace,
    }, Title)), 'embedded terminal: title')
  }
}
