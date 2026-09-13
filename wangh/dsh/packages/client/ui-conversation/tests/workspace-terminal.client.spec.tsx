// @vitest-environment jsdom
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-client-runtime/client'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import type { TerminalDockSlotProps, WorkspaceBindingState } from '../src/client/contract/slots.ts'
import { TerminalDock } from '../src/client/skeleton/TerminalDock.tsx'
import { TerminalPanel } from '../src/client/skeleton/TerminalPanel.tsx'

const xterm = vi.hoisted(() => ({
  opened: vi.fn(), disposed: vi.fn(), focused: vi.fn(), fitted: vi.fn(),
}))

vi.mock('@xterm/xterm', () => ({
  Terminal: class TerminalStub {
    cols = 80
    rows = 24
    loadAddon(): void {}
    open(element: HTMLElement): void { xterm.opened(element) }
    onData(): { dispose: () => void } { return { dispose: () => {} } }
    onBinary(): { dispose: () => void } { return { dispose: () => {} } }
    write(): void {}
    focus(): void { xterm.focused() }
    dispose(): void { xterm.disposed() }
  },
}))
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class FitAddonStub { fit(): void { xterm.fitted() } },
}))
vi.mock('@xterm/addon-web-links', () => ({
  WebLinksAddon: class WebLinksAddonStub { dispose(): void {} },
}))

class ResizeObserverStub {
  observe(): void {}
  disconnect(): void {}
}

const t = makeTranslate(en, commonEn)
const SESSION = 'terminal-session' as SessionId

function dockRuntime(workspace: { root: string; sessionId: SessionId }, open = true) {
  return {
    open,
    sessionId: workspace.sessionId,
    useWorkspaceBinding: <T,>(selector: (state: WorkspaceBindingState | null) => T): T => selector({
      projectId: null,
      root: workspace.root,
      locked: false,
      folders: [],
      sessionId: workspace.sessionId,
    }),
    useSessions: <T,>(selector: (state: { byId: Record<string, { cwd: string }> }) => T): T => selector({
      byId: { [workspace.sessionId]: { cwd: workspace.root } },
    }),
  }
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', ResizeObserverStub)
  xterm.opened.mockClear()
  xterm.disposed.mockClear()
  xterm.focused.mockClear()
  xterm.fitted.mockClear()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('WangH terminal panel', () => {
  it('uses a dedicated bottom-dock close action', () => {
    const closeDock = vi.fn()
    const workspace = { root: '/workspace/project-a', sessionId: SESSION }
    const props = {
      ...dockRuntime(workspace),
      createTerminal: () => new Promise(() => {}),
      connectTerminal: vi.fn(),
      closeTerminal: vi.fn(),
      closeDock,
      t,
    } as unknown as TerminalDockSlotProps
    const view = render(
      <TerminalDock {...props} />,
    )

    expect(view.container.querySelector('[data-terminal-dock]')).not.toBeNull()
    fireEvent.click(view.getByRole('button', { name: 'Close terminal' }))
    expect(closeDock).toHaveBeenCalledOnce()
  })

  it('opens, switches, and closes four bounded PTY tabs', async () => {
    const closeDock = vi.fn()
    const createTerminal = vi.fn(() => new Promise<never>(() => {}))
    const workspace = { root: '/workspace/project-a', sessionId: SESSION }
    const props = {
      ...dockRuntime(workspace),
      createTerminal,
      connectTerminal: vi.fn(),
      closeTerminal: vi.fn(),
      closeDock,
      t,
    } as unknown as TerminalDockSlotProps
    const view = render(<TerminalDock {...props} />)

    await act(async () => { await Promise.resolve() })
    expect(view.getAllByRole('tab')).toHaveLength(1)
    expect(view.getByRole('tab', { name: 'Terminal 1' }).getAttribute('aria-selected')).toBe('true')

    fireEvent.click(view.getByRole('button', { name: 'New terminal' }))
    fireEvent.click(view.getByRole('button', { name: 'New terminal' }))
    fireEvent.click(view.getByRole('button', { name: 'New terminal' }))
    expect(view.getAllByRole('tab')).toHaveLength(4)
    expect(view.getByRole('tab', { name: 'Terminal 4' }).getAttribute('aria-selected')).toBe('true')
    expect((view.getByRole('button', { name: 'Up to 4 terminals' }) as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(view.getByRole('button', { name: 'Close terminal 4' }))
    expect(view.getByRole('tab', { name: 'Terminal 3' }).getAttribute('aria-selected')).toBe('true')
    expect(view.queryByRole('tab', { name: 'Terminal 4' })).toBeNull()
    expect(closeDock).not.toHaveBeenCalled()

    fireEvent.click(view.getByRole('button', { name: 'Close terminal 1' }))
    fireEvent.click(view.getByRole('button', { name: 'Close terminal 2' }))
    fireEvent.click(view.getByRole('button', { name: 'Close terminal 3' }))
    await act(async () => { await Promise.resolve() })
    expect(closeDock).toHaveBeenCalledOnce()
    expect(view.queryByRole('tab')).toBeNull()
  })

  it('keeps independent terminals for conversations sharing a workspace', async () => {
    const socketCloses: ReturnType<typeof vi.fn>[] = []
    const createTerminal = vi.fn((_chatId: string, slot: number) => Promise.resolve({
      lease: `lease-${String(createTerminal.mock.calls.length)}`,
      wsPath: `/terminal/ws?slot=${String(slot)}`,
      closePath: `/terminal?slot=${String(slot)}&generation=${String(createTerminal.mock.calls.length)}`,
    }))
    const connectTerminal = vi.fn(() => {
      const close = vi.fn()
      const socket = {
        readyState: WebSocket.CONNECTING,
        binaryType: 'blob',
        send: vi.fn(),
        close,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
      } as unknown as WebSocket
      socketCloses.push(close)
      return socket
    })
    const closeTerminal = vi.fn()
    const workspace = { root: '/workspace/project-a', sessionId: SESSION }
    const renderDock = (open = true) => (
      <TerminalDock {...{
        ...dockRuntime(workspace, open),
        createTerminal,
        connectTerminal,
        closeTerminal,
        closeDock: vi.fn(),
        t,
      } as unknown as TerminalDockSlotProps} />
    )
    const view = render(renderDock())

    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    fireEvent.click(view.getByRole('button', { name: 'New terminal' }))
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(createTerminal.mock.calls).toEqual([[SESSION, 0], [SESSION, 1]])

    workspace.sessionId = 'next-session-same-workspace' as SessionId
    view.rerender(renderDock())
    await act(async () => { await Promise.resolve(); await Promise.resolve() })

    expect(createTerminal.mock.calls).toEqual([[SESSION, 0], [SESSION, 1], ['next-session-same-workspace', 0]])
    expect(closeTerminal).not.toHaveBeenCalled()
    expect(socketCloses.every(close => close.mock.calls.length === 0)).toBe(true)

    workspace.root = '/workspace/project-b'
    workspace.sessionId = 'project-b-session' as SessionId
    view.rerender(renderDock())
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(createTerminal.mock.calls).toHaveLength(4)
    expect(closeTerminal).not.toHaveBeenCalled()

    workspace.root = '/workspace/project-a'
    workspace.sessionId = SESSION
    view.rerender(renderDock())
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(createTerminal.mock.calls).toHaveLength(4)

    view.rerender(renderDock(false))
    await act(async () => { await Promise.resolve() })
    expect(closeTerminal).not.toHaveBeenCalled()
    expect(socketCloses.every(close => close.mock.calls.length === 0)).toBe(true)
  })

  it('evicts the least recently used conversation when four PTYs are active', async () => {
    const createTerminal = vi.fn(() => {
      const lease = `lease-${String(createTerminal.mock.calls.length)}`
      return Promise.resolve({
        lease,
        wsPath: `/terminal/ws?lease=${lease}`,
        closePath: `/terminal?lease=${lease}`,
      })
    })
    const connectTerminal = vi.fn(() => ({
      readyState: WebSocket.CONNECTING,
      binaryType: 'blob',
      send: vi.fn(),
      close: vi.fn(),
      onopen: null,
      onmessage: null,
      onerror: null,
      onclose: null,
    }) as unknown as WebSocket)
    const closeTerminal = vi.fn()
    const workspace = { root: '/workspace/a', sessionId: SESSION }
    const renderDock = () => (
      <TerminalDock {...{
        ...dockRuntime(workspace),
        createTerminal,
        connectTerminal,
        closeTerminal,
        closeDock: vi.fn(),
        t,
      } as unknown as TerminalDockSlotProps} />
    )
    const view = render(renderDock())
    const selectWorkspace = async (name: string): Promise<void> => {
      workspace.root = `/workspace/${name}`
      workspace.sessionId = name === 'a' ? SESSION : `${name}-session` as SessionId
      view.rerender(renderDock())
      await act(async () => { await Promise.resolve(); await Promise.resolve() })
    }

    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    await selectWorkspace('b')
    await selectWorkspace('c')
    await selectWorkspace('d')
    expect(createTerminal).toHaveBeenCalledTimes(4)

    await selectWorkspace('a')
    expect(createTerminal).toHaveBeenCalledTimes(4)
    await selectWorkspace('e')

    expect(createTerminal).toHaveBeenCalledTimes(5)
    expect(closeTerminal).toHaveBeenCalledWith('/terminal?lease=lease-2')

    await selectWorkspace('a')
    expect(createTerminal).toHaveBeenCalledTimes(5)
  })

  it('connects one lease and releases both socket and PTY when unmounted', async () => {
    const socketClose = vi.fn()
    const socket = {
      readyState: WebSocket.CONNECTING,
      binaryType: 'blob',
      send: vi.fn(),
      close: socketClose,
      onopen: null,
      onmessage: null,
      onerror: null,
      onclose: null,
    } as unknown as WebSocket
    const createTerminal = vi.fn(() => Promise.resolve({
      lease: 'lease-a',
      wsPath: '/terminal/ws?lease=lease-a',
      closePath: '/terminal?lease=lease-a',
    }))
    const connectTerminal = vi.fn(() => socket)
    const closeTerminal = vi.fn()
    const view = render(
      <TerminalPanel
        id="terminal-a"
        chatId="chat-a"
        slot={0}
        active
        createTerminal={createTerminal}
        connectTerminal={connectTerminal}
        closeTerminal={closeTerminal}
        t={t}
      />,
    )

    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(createTerminal).toHaveBeenCalledWith('chat-a', 0)
    expect(connectTerminal).toHaveBeenCalledWith('/terminal/ws?lease=lease-a')
    ;(socket as unknown as { readyState: number }).readyState = WebSocket.OPEN
    act(() => { socket.onopen?.(new Event('open')) })
    expect(view.container.querySelector('[data-phase="ready"]')).not.toBeNull()
    expect(xterm.focused).toHaveBeenCalledOnce()

    view.unmount()
    expect(socketClose).toHaveBeenCalledWith(1000, 'Terminal panel closed')
    expect(closeTerminal).toHaveBeenCalledWith('/terminal?lease=lease-a')
    expect(xterm.disposed).toHaveBeenCalledOnce()
  })

  it('keeps an inactive PTY mounted and refits it when selected', async () => {
    const socket = {
      readyState: WebSocket.CONNECTING,
      binaryType: 'blob',
      send: vi.fn(),
      close: vi.fn(),
      onopen: null,
      onmessage: null,
      onerror: null,
      onclose: null,
    } as unknown as WebSocket
    const createTerminal = vi.fn(() => Promise.resolve({
      lease: 'lease-b',
      wsPath: '/terminal/ws?slot=1&lease=lease-b',
      closePath: '/terminal?slot=1&lease=lease-b',
    }))
    const connectTerminal = vi.fn(() => socket)
    const closeTerminal = vi.fn()
    const view = render(
      <TerminalPanel
        id="terminal-b"
        chatId="chat-b"
        slot={1}
        active={false}
        createTerminal={createTerminal}
        connectTerminal={connectTerminal}
        closeTerminal={closeTerminal}
        t={t}
      />,
    )

    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    ;(socket as unknown as { readyState: number }).readyState = WebSocket.OPEN
    act(() => { socket.onopen?.(new Event('open')) })
    expect(xterm.focused).not.toHaveBeenCalled()

    view.rerender(
      <TerminalPanel
        id="terminal-b"
        chatId="chat-b"
        slot={1}
        active
        createTerminal={createTerminal}
        connectTerminal={connectTerminal}
        closeTerminal={closeTerminal}
        t={t}
      />,
    )
    expect(createTerminal).toHaveBeenCalledOnce()
    expect(xterm.fitted).toHaveBeenCalled()
    expect(xterm.focused).toHaveBeenCalledOnce()
  })

  it('releases a late lease without opening a socket after unmount', async () => {
    let resolveLease: ((lease: {
      lease: string
      wsPath: string
      closePath: string
    }) => void) | undefined
    const createTerminal = vi.fn(() => new Promise<{
      lease: string
      wsPath: string
      closePath: string
    }>((resolve) => { resolveLease = resolve }))
    const connectTerminal = vi.fn()
    const closeTerminal = vi.fn()
    const view = render(
      <TerminalPanel
        id="terminal-late"
        chatId="chat-late"
        slot={2}
        active
        createTerminal={createTerminal}
        connectTerminal={connectTerminal as unknown as () => WebSocket}
        closeTerminal={closeTerminal}
        t={t}
      />,
    )

    view.unmount()
    await act(async () => {
      resolveLease?.({
        lease: 'lease-late',
        wsPath: '/terminal/ws?lease=lease-late',
        closePath: '/terminal?lease=lease-late',
      })
      await Promise.resolve()
    })

    expect(connectTerminal).not.toHaveBeenCalled()
    expect(createTerminal).toHaveBeenCalledWith('chat-late', 2)
    expect(closeTerminal).toHaveBeenCalledWith('/terminal?lease=lease-late')
  })
})
