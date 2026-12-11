// @vitest-environment jsdom
/** Retained embedded PTYs reuse the application palette without reconnecting. */
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Context } from '@deepseek-ai/cordis'
import { DockController, DockLayout, getPane } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { ThemeSnapshot } from '@deepseek-ai/dsh-client-ui-theme/client'
import { SidebarRightTabRegistry } from '@deepseek-ai/dsh-client-ui-sidebar-right/src/client/tab-registry.ts'
import { EmbeddedTerminalPanel } from '../src/client/EmbeddedTerminalPanel.tsx'
import { applyEmbeddedTerminal } from '../src/client/embedded.tsx'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { TEST_LABELS } from '../../ui-dockkit/tests/fixtures.client.ts'
import { en } from '../src/client/locales.ts'

const fake = vi.hoisted(() => ({ options: {} as { theme?: { background?: string; foreground?: string; red?: string } },
  osc: new Map<number, (data: string) => boolean>(), disposed: vi.fn(), write: vi.fn(), input: undefined as ((data: string) => void) | undefined }))
vi.mock('@xterm/xterm', () => ({ Terminal: class {
  options = fake.options
  parser = { registerOscHandler: (code: number, handler: (data: string) => boolean) => {
    fake.osc.set(code, handler); return { dispose: vi.fn() }
  } }
  cols = 80; rows = 24
  loadAddon() {} open() {} focus() {} write = fake.write; dispose = fake.disposed
  onData(callback: (data: string) => void) { fake.input = callback; return { dispose: vi.fn() } } onBinary() { return { dispose: vi.fn() } }
} }))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))
vi.mock('@xterm/addon-web-links', () => ({ WebLinksAddon: class {} }))
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); fake.osc.clear(); fake.write.mockReset(); fake.input = undefined; delete fake.options.theme })

it('acknowledges output after xterm consumes it while input stays immediate and resize stays deduplicated', async () => {
  const send = vi.fn()
  const socket = { readyState: WebSocket.OPEN, send, close: vi.fn(), onopen: () => {},
    onmessage: (_event: { data: string | ArrayBuffer }) => {} }
  const props = { id: 'tab', chatId: 'chat', slot: 0 as const, active: true, theme: { revision: 1 } as ThemeSnapshot,
    createTerminal: vi.fn(async () => ({ lease: 'lease', wsPath: '/ws', closePath: '/close' })),
    connectTerminal: vi.fn(() => socket as never), closeTerminal: vi.fn(), t: makeTranslate(en) }
  const view = render(<EmbeddedTerminalPanel {...props} />)
  await waitFor(() => expect(props.connectTerminal).toHaveBeenCalledOnce())
  act(() => socket.onopen())
  expect(send.mock.calls.filter(([value]) => typeof value === 'string' && value.includes('resize'))).toHaveLength(1)
  view.rerender(<EmbeddedTerminalPanel {...props} active={false} />)
  view.rerender(<EmbeddedTerminalPanel {...props} />)
  expect(send.mock.calls.filter(([value]) => typeof value === 'string' && value.includes('resize'))).toHaveLength(1)
  act(() => {
    socket.onmessage({ data: JSON.stringify({ type: 'flow_control' }) })
    socket.onmessage({ data: JSON.stringify({ type: 'output', start: 0, end: 3 }) })
    socket.onmessage({ data: new Uint8Array([97, 98, 99]).buffer })
  })
  expect(fake.write).toHaveBeenCalledOnce()
  expect(send).not.toHaveBeenCalledWith(JSON.stringify({ type: 'ack', cursor: 3 }))
  fake.input?.('ls\r')
  expect(send).toHaveBeenLastCalledWith(new TextEncoder().encode('ls\r'))
  fake.write.mock.calls[0]![1]()
  expect(send).toHaveBeenLastCalledWith(JSON.stringify({ type: 'ack', cursor: 3 }))
})

it('updates a mounted emulator on theme changes and preserves OSC colors and its lease', async () => {
  let dark = false
  vi.spyOn(window, 'getComputedStyle').mockImplementation(() => ({ getPropertyValue: (key: string) =>
    key === '--dsw-alias-bg-layer-1' ? dark ? '#111111' : '#ffffff' : dark ? '#eeeeee' : '#000000',
  }) as CSSStyleDeclaration)
  const createTerminal = vi.fn(async () => ({ lease: 'lease', wsPath: '/ws', closePath: '/close' }))
  const connectTerminal = vi.fn(() => ({ close: vi.fn() }) as never)
  const closeTerminal = vi.fn()
  const props = { id: 'tab', chatId: 'chat', slot: 0 as const, active: true, createTerminal, connectTerminal, closeTerminal, t: makeTranslate(en) }
  const view = render(<EmbeddedTerminalPanel {...props} theme={{ revision: 1 } as ThemeSnapshot} />)
  await waitFor(() => expect(connectTerminal).toHaveBeenCalledTimes(1))
  expect(fake.options.theme).toMatchObject({ background: '#ffffff', foreground: '#000000' })
  fake.osc.get(4)?.('1;#00ff00')
  dark = true
  view.rerender(<EmbeddedTerminalPanel {...props} theme={{ revision: 2 } as ThemeSnapshot} />)
  expect(fake.options.theme).toMatchObject({ background: '#111111', foreground: '#eeeeee', red: '#00ff00' })
  expect(createTerminal).toHaveBeenCalledTimes(1)
  expect(closeTerminal).not.toHaveBeenCalled()
})

it('keeps the embedded shell attached while visiting files, collapsing and floating, then closes a hidden terminal', async () => {
  const ctx = new Context()
  const tabs = new SidebarRightTabRegistry(ctx)
  ctx.provide('sidebarRightTabs', tabs)
  ctx.provide('locale', { bind: () => makeTranslate(en), register: () => () => {} } as never)
  ctx.provide('sidebarRight', { registerCloseHandler: () => () => {} } as never)
  ctx.provide('shortcuts', { register: () => () => {} } as never)
  ctx.provide('slots', { inject: () => () => {} } as never)
  const theme = { revision: 1 } as ThemeSnapshot
  const fiber = ctx.plugin({ apply: scope => applyEmbeddedTerminal(scope, {
    getSnapshot: () => theme, subscribe: () => () => {},
  }) })
  await fiber.await()
  const controller = new DockController()
  controller.setExpanded(true)
  const terminalTab = controller.openContent({ kind: 'terminal', contentId: 'terminal:one', title: 'Terminal' })
  const createTerminal = vi.fn(async () => ({ lease: 'lease', wsPath: '/ws', closePath: '/close' }))
  const socket = { close: vi.fn() }
  const connectTerminal = vi.fn(() => socket as never)
  const closeTerminal = vi.fn()
  const t = makeTranslate(en)
  const props = { createTerminal, connectTerminal, closeTerminal, theme, t, chatId: 'chat' as SessionId, slot: 0 as const }
  let active = true
  const element = () => {
    const state = controller.getSnapshot().state
    const selected = getPane(state, state.rootId).activeTabId === terminalTab
    return <DockLayout state={state} intents={controller} labels={TEST_LABELS} active={active} canSplit
      keepMounted={tab => tabs.get(tab.kind)?.keepMounted === true}
      renderTab={tab => tab.kind === 'terminal'
        ? <EmbeddedTerminalPanel {...props} id={tab.id} active={active && state.expanded && selected} />
        : <div>Files</div>} />
  }
  const view = render(element())
  const change = (update: () => void) => { act(() => { update(); view.rerender(element()) }) }
  try {
    await waitFor(() => expect(connectTerminal).toHaveBeenCalledTimes(1))
    const host = view.container.querySelector('[data-interactive-terminal]')
    let fileTab = terminalTab
    change(() => { fileTab = controller.openContent({ kind: 'files', contentId: 'files:one', title: 'Files' }) })
    expect(view.container.querySelector('[data-interactive-terminal]')).toBe(host)
    expect(closeTerminal).not.toHaveBeenCalled()
    change(() => { controller.focusTab(terminalTab) })
    change(() => { controller.setExpanded(false) })
    change(() => { active = false })
    change(() => { active = true; controller.setExpanded(true) })
    change(() => { controller.floatTab(terminalTab, { x: 100, y: 80, width: 400, height: 300 }) })
    expect(view.container.querySelector('[data-interactive-terminal]')).toBe(host)
    expect(createTerminal).toHaveBeenCalledTimes(1)
    expect(connectTerminal).toHaveBeenCalledTimes(1)
    expect(socket.close).not.toHaveBeenCalled()
    change(() => { controller.unfloatPane(controller.getSnapshot().state.floats[0]!) })
    change(() => { controller.focusTab(fileTab) })
    change(() => { controller.closeTab(terminalTab) })
    expect(closeTerminal).toHaveBeenCalledExactlyOnceWith('/close')
    expect(socket.close).toHaveBeenCalledExactlyOnceWith(1000, 'Terminal panel closed')
    expect(view.container.querySelector('[data-interactive-terminal]')).toBeNull()
  } finally {
    view.unmount()
    await fiber.dispose()
    await ctx.fiber.dispose()
  }
})
