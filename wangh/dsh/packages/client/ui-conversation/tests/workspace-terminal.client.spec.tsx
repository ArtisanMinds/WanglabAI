// @vitest-environment jsdom
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import {
  createSnapshotStore, EMPTY_CHAT_SNAPSHOT, EMPTY_CONVERSATION_VIEWS,
} from '@deepseek-ai/dsh-client-runtime/client'
import type {
  ConversationSnapshot, SessionId, SessionListState, WorkspaceListState,
} from '@deepseek-ai/dsh-client-runtime/client'
import type { SessionProviderComponent } from '@deepseek-ai/dsh-client-ui-slots'
import { en as commonEn } from '@deepseek-ai/dsh-client-locale/src/locales/en.ts'
import { en } from '../src/client/locales.ts'
import { createChatStore } from '../src/client/stores.ts'
import { DetailsPanel } from '../src/client/skeleton/DetailsPanel.tsx'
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
  WebLinksAddon: class WebLinksAddonStub {},
}))

class ResizeObserverStub {
  observe(): void {}
  disconnect(): void {}
}

const t = makeTranslate(en, commonEn)
const SESSION = 'terminal-session' as SessionId
const SessionProviderStub: SessionProviderComponent = ({ children }) => children(SESSION)

function conversationSnapshot(): ConversationSnapshot {
  return {
    sessionId: SESSION,
    views: EMPTY_CONVERSATION_VIEWS,
    chat: EMPTY_CHAT_SNAPSHOT,
    nodes: [],
    turnTimings: new Map(),
    turnEnds: new Map(),
    partial: null,
    runningCalls: [],
    pending: [],
    queue: [],
    running: false,
    composerPhase: 'active',
    removed: false,
    openState: 'open',
    openError: null,
    hasMore: false,
    loadingOlder: false,
    promptError: null,
    blank: false,
    subagent: null,
    lastAgentError: null,
  }
}

function sessionList(): SessionListState {
  return {
    ids: [SESSION],
    byId: {
      [SESSION]: {
        id: SESSION, displayTitle: 'Terminal', cwd: '/workspace', running: false, blank: false, updatedAt: 1,
      },
    },
    current: SESSION,
    phase: 'ready',
    subagentsByParent: {},
    jobsBySession: {},
    currentAddress: undefined,
  }
}

function workspaceList(): WorkspaceListState {
  return {
    items: [],
    archivedSessionIds: [],
    state: 'idle',
    phase: 'ready',
    error: null,
    baselinesReady: true,
    recentWorkspaceId: undefined,
  }
}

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

describe('WanglabHarness workspace binding', () => {
  it('shows the current scoped path and binds an owned project once', async () => {
    const bindWorkspace = vi.fn(() => Promise.resolve())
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

    expect(view.getByText('/home/user/workspace/.wangh/chats/opaque')).toBeTruthy()
    fireEvent.change(view.getByRole('combobox'), { target: { value: '2' } })
    await act(async () => { await Promise.resolve() })
    expect(bindWorkspace).toHaveBeenCalledOnce()
    expect(bindWorkspace).toHaveBeenCalledWith(2)
    expect((view.getByRole('combobox') as HTMLSelectElement).disabled).toBe(true)
  })
})

describe('WanglabHarness terminal panel', () => {
  it('releases the active lease before the details drawer closes', async () => {
    const chat = createChatStore().create()
    chat.actions.setDetailsMode('terminal')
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
    const closeDetails = vi.fn()
    const closeActiveTerminals = vi.fn()
    const closeTerminal = vi.fn()
    const snapshot = conversationSnapshot()
    const view = render(
      <DetailsPanel
        SessionProvider={SessionProviderStub}
        renderSlot={() => null}
        sessionId={SESSION}
        useSession={bindSnapshotSelector({ getSnapshot: () => snapshot, subscribe: () => () => {} })}
        useSessions={bindSnapshotSelector(createSnapshotStore(sessionList()))}
        useWorkspaces={bindSnapshotSelector(createSnapshotStore(workspaceList()))}
        useProjection={(() => undefined)}
        useInput={(() => { throw new Error('unused') })}
        inputActions={{
          setDraft: () => {},
          addImages: () => true,
          removeImage: () => {},
          pruneImages: () => {},
          submit: () => {},
        }}
        useStore={bindSnapshotSelector(chat)}
        actions={chat.actions}
        closeDetails={closeDetails}
        workspaces={{
          readFile: async () => ({
            path: '', mediaType: 'text/plain', encoding: 'utf8', content: '', size: 0,
          }),
          listDirectory: async () => ({
            path: '/', home: '/', crumbs: [], entries: [], truncated: false,
          }),
        }}
        createTerminal={async () => ({
          lease: 'lease-panel',
          wsPath: '/terminal/ws?lease=lease-panel',
          closePath: '/terminal?lease=lease-panel',
        })}
        connectTerminal={() => socket}
        closeTerminal={closeTerminal}
        closeActiveTerminals={closeActiveTerminals}
        t={t}
      />,
    )

    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    fireEvent.click(view.getByRole('button', { name: 'Close details' }))

    expect(closeActiveTerminals).toHaveBeenCalledOnce()
    expect(closeActiveTerminals.mock.invocationCallOrder[0]).toBeLessThan(
      closeDetails.mock.invocationCallOrder[0] ?? Number.MAX_SAFE_INTEGER,
    )
    expect(closeTerminal).toHaveBeenCalledWith('/terminal?lease=lease-panel')
    expect(chat.store.getSnapshot().detailsMode).toBe('workspace')
    expect(closeDetails).toHaveBeenCalledOnce()
  })

  it('connects one lease and releases both socket and PTY when unmounted', async () => {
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
    expect(socket.close).toHaveBeenCalledWith(1000, 'Terminal panel closed')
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
