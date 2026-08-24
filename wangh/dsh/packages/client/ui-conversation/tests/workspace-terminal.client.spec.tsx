// @vitest-environment jsdom
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-client-runtime/client'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import type { TerminalDockSlotProps } from '../src/client/contract/slots.ts'
import { TerminalDock } from '../src/client/skeleton/TerminalDock.tsx'
import { TerminalPanel } from '../src/client/skeleton/TerminalPanel.tsx'
import { WorkspaceBinding } from '../src/client/skeleton/WorkspaceBinding.tsx'

const xterm = vi.hoisted(() => ({ opened: vi.fn(), disposed: vi.fn(), focused: vi.fn() }))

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
  FitAddon: class FitAddonStub { fit(): void {} },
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

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', ResizeObserverStub)
  xterm.opened.mockClear()
  xterm.disposed.mockClear()
  xterm.focused.mockClear()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('WangH workspace binding', () => {
  it('hides the host root and binds an owned project once', async () => {
    const bindWorkspace = vi.fn(() => Promise.resolve({
      projectId: 2,
      root: '/home/user/workspace/.projects/2',
      label: 'Delivery',
      locked: false,
      chatId: 'chat-a',
      sessionId: 'session-a',
      chatPath: '/c/chat-a',
      projects: [
        { id: 1, name: 'Research' },
        { id: 2, name: 'Delivery' },
      ],
    }))
    const view = render(
      <WorkspaceBinding
        workspaceBinding={{
          projectId: null,
          root: '/home/user/workspace/.wangh/chats/opaque',
          locked: false,
          projects: [
            { id: 1, name: 'Research' },
            { id: 2, name: 'Delivery' },
          ],
        }}
        bindWorkspace={bindWorkspace}
        t={t}
      />,
    )

    expect(view.queryByText('/home/user/workspace/.wangh/chats/opaque')).toBeNull()
    fireEvent.change(view.getByRole('combobox'), { target: { value: '2' } })
    await act(async () => { await Promise.resolve() })
    expect(bindWorkspace).toHaveBeenCalledOnce()
    expect(bindWorkspace).toHaveBeenCalledWith(2)
    expect((view.getByRole('combobox') as HTMLSelectElement).value).toBe('')
    expect((view.getByRole('combobox') as HTMLSelectElement).disabled).toBe(false)
  })
})

describe('WangH terminal panel', () => {
  it('uses a dedicated bottom-dock close action', () => {
    const closeDock = vi.fn()
    const props = {
      sessionId: SESSION,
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
        createTerminal={createTerminal}
        connectTerminal={connectTerminal}
        closeTerminal={closeTerminal}
        t={t}
      />,
    )

    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(createTerminal).toHaveBeenCalledOnce()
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
    expect(closeTerminal).toHaveBeenCalledWith('/terminal?lease=lease-late')
  })
})
