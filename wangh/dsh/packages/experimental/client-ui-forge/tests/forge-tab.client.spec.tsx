// @vitest-environment jsdom
/**
 * Forge entries in the Session panel: connection states, checkout and local changes,
 * sign-in, change requests, and the panel visibility that owns their lifecycle.
 */
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RemoteHostFacts } from '@deepseek-ai/dsh-api-remotes/client'
import type { SidebarRightTabActions } from '@deepseek-ai/dsh-client-ui-sidebar-right/client'
import type { ContextMenuButtonProps, ContextMenuTarget } from '@deepseek-ai/dsh-client-ui-context-menu/client'
import type { PanelFoldProps } from '@deepseek-ai/dsh-client-ui-session-panel/client'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { bindSnapshotSelector, contextMenuHook, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { IconBranchOutlineRegular, IconWarningTriangleOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import { SessionId } from '@deepseek-ai/dsh-session/types'
import { changesAddress } from '../src/client/changes-address.ts'
import { ChangeRequestsActions, ChangeRequestsSection, type ChangeRequestsActionsProps, type ChangeRequestsSectionProps } from '../src/client/ChangeRequestsSection.tsx'
import { CheckoutRow, ConnectionRow, LocalChangesRow, type CheckoutRowProps, type ConnectionRowProps, type LocalChangesRowProps } from '../src/client/EnvironmentRows.tsx'
import { createChangeRequestsSectionStore } from '../src/client/change-requests-store.ts'
import { en } from '../src/client/locales.ts'
import type { PanelSnapshot } from '../src/client/source.ts'
import type { ForgePanelState } from '../src/types.ts'
import { created, entry, ready, removed, snapshot, worktree } from './client-fixtures.client.ts'

afterEach(cleanup)

const t = makeTranslate(en)
const SESSION = SessionId('s1')

/** Compose the existing Session panel entries, following panel-entries.client.spec.tsx. */
function tab(state: ForgePanelState | null, options: { disconnected?: boolean; visible?: boolean; home?: string } = {}) {
  const panel = createSnapshotStore<PanelSnapshot>({ state, disconnected: options.disconnected ?? false })
  const host = createSnapshotStore<RemoteHostFacts>({ home: options.home, isLoopback: true })
  const visibility = createSnapshotStore<boolean>(options.visible ?? true)
  const useVisibility = bindSnapshotSelector(visibility)
  const usePanel = bindSnapshotSelector(panel)
  const store = createChangeRequestsSectionStore().create()
  const reconnect = vi.fn<() => void>()
  const refreshIfStale = vi.fn<() => void>()
  const refresh = vi.fn<ChangeRequestsSectionProps['refresh']>(async () => {})
  const remove = vi.fn<ChangeRequestsSectionProps['remove']>()
  const markReady = vi.fn<ChangeRequestsSectionProps['markReady']>(async () => {})
  const merge = vi.fn<ChangeRequestsSectionProps['merge']>(async () => {})
  const readChecks = vi.fn<ChangeRequestsSectionProps['readChecks']>(async () => snapshot(1))
  const restore = vi.fn<() => void>()
  const openLink = vi.fn<(url: string) => void>()
  const copyText = vi.fn<(text: string) => void>()
  const createChangeRequest = vi.fn<() => void>()
  const openResource = vi.fn<SidebarRightTabActions['openResource']>()
  const dismissOverlay = vi.fn<() => void>()
  const opened: ContextMenuTarget[] = []
  const renderFactorySlot = vi.fn((name: string, input: object) => {
    if (name === 'contextMenu.button') {
      const button = input as ContextMenuButtonProps
      return <button type="button" onClick={() => { opened.push(button.target) }}>{button.label}</button>
    }
    if (name !== 'conversation.session.panel.fold') return <span data-panel-details="" />
    const fold = input as PanelFoldProps
    return <button type="button" aria-expanded={fold.expanded} aria-label={fold.name} onClick={fold.onToggle}>{fold.label}</button>
  })
  const sectionProps = {
    sessionId: SESSION, presentation: 'docked', usePanel,
    useLocale: bindSnapshotSelector(createSnapshotStore<string>('en')),
    useStore: bindSnapshotSelector(store), actions: store.actions,
    dismissOverlay, refresh, remove, markReady, merge, readChecks, openLink, copyText,
    viewChanges: (entry) => { openResource(changesAddress({ sessionId: SESSION, source: { kind: 'change', url: entry.url } }), undefined) },
    renderSlot: () => null, renderFactorySlot, t,
  } satisfies Pick<ChangeRequestsSectionProps,
    'sessionId' | 'presentation' | 'usePanel' | 'useLocale' | 'useStore' | 'actions' | 'dismissOverlay' | 'refresh'
    | 'remove' | 'markReady' | 'merge' | 'readChecks' | 'openLink' | 'copyText' | 'viewChanges' | 'renderSlot' | 'renderFactorySlot' | 't'>
  const checkoutProps = {
    sessionId: SESSION, usePanel, useHost: bindSnapshotSelector(host), refreshIfStale, restore, renderFactorySlot,
    useContextMenu: contextMenuHook((target: ContextMenuTarget) => { opened.push(target) }), t,
  } satisfies Pick<CheckoutRowProps, 'sessionId' | 'usePanel' | 'useHost' | 'refreshIfStale' | 'restore' | 'renderFactorySlot' | 'useContextMenu' | 't'>
  const localProps = {
    sessionId: SESSION, usePanel, dismissOverlay, createChangeRequest,
    viewLocalChanges: () => { openResource(changesAddress({ sessionId: SESSION, source: { kind: 'local' } }), undefined) }, t,
  } satisfies Pick<LocalChangesRowProps, 'sessionId' | 'usePanel' | 'dismissOverlay' | 'createChangeRequest' | 'viewLocalChanges' | 't'>
  const connectionProps = { sessionId: SESSION, usePanel, reconnect, t } satisfies
    Pick<ConnectionRowProps, 'sessionId' | 'usePanel' | 'reconnect' | 't'>
  const actionsProps = { sessionId: SESSION, usePanel } satisfies Pick<ChangeRequestsActionsProps, 'sessionId' | 'usePanel'>
  function Panel() {
    if (!useVisibility(current => current)) return null
    return <>
      <CheckoutRow {...checkoutProps as CheckoutRowProps} />
      <LocalChangesRow {...localProps as LocalChangesRowProps} />
      <ConnectionRow {...connectionProps as ConnectionRowProps} />
      <ChangeRequestsSection {...sectionProps as ChangeRequestsSectionProps} />
      <ChangeRequestsActions {...actionsProps as ChangeRequestsActionsProps} />
    </>
  }
  const view = render(<Panel />)
  return {
    view, panel, visibility, reconnect, refreshIfStale, refresh, remove, markReady, merge, readChecks, restore, openLink, copyText,
    createChangeRequest, openResource, opened, renderFactorySlot, dismissOverlay,
  }
}

/** The checkout row, or null when the panel shows none. */
function checkoutRow(view: ReturnType<typeof render>): HTMLElement | null {
  return view.container.querySelector<HTMLElement>('[data-forge-checkout]')
}

/** Choose a card action through the shared menu, as in panel-entries.client.spec.tsx. */
function chooseAction(card: HTMLElement, name: string, item: string): void {
  fireEvent.click(within(card).getByRole('button', { name: `Actions for ${name}` }))
  fireEvent.click(screen.getByRole('menuitem', { name: item }))
}

/** The expansion state of each rendered card, in list order. */
function expansion(view: ReturnType<typeof render>): boolean[] {
  return [...view.container.querySelectorAll('[data-forge-change]')].map(card => card.hasAttribute('data-expanded'))
}

describe('Session panel forge connection', () => {
  it('leaves the entries empty until the first state arrives', () => {
    const b = tab(null)
    expect(b.view.container.innerHTML).toBe('')
    expect(checkoutRow(b.view)).toBeNull()
    expect(b.view.queryByRole('status')).toBeNull()

    act(() => { b.panel.set({ state: ready(), disconnected: false }) })
    expect(checkoutRow(b.view)).not.toBeNull()
  })

  it('shows a reconnect notice before any state while disconnected', () => {
    const b = tab(null, { disconnected: true })
    expect(b.view.container.querySelector('[data-state="ongoing"]')).toBeNull()
    const status = b.view.getByRole('status')
    expect(within(status).getByText(en['connection.title'])).toBeTruthy()
    expect(within(status).getByText(en['connection.detail'])).toBeTruthy()
    fireEvent.click(within(status).getByRole('button', { name: en.retry }))
    expect(b.reconnect).toHaveBeenCalledOnce()
  })

  it('keeps the last panel state and adds the reconnect notice while disconnected', () => {
    const b = tab(ready({ changeRequests: [entry(1, snapshot(1))] }), { disconnected: true })
    const root = b.view.container.querySelector('[data-forge-panel]')
    if (!(root instanceof HTMLElement)) throw new Error('no panel')
    expect(root.previousElementSibling?.getAttribute('role')).toBe('status')
    expect(expansion(b.view)).toEqual([true])
    fireEvent.click(b.view.getByRole('button', { name: en.retry }))
    expect(b.reconnect).toHaveBeenCalledOnce()

    act(() => { b.panel.set({ state: ready(), disconnected: false }) })
    expect(b.view.queryByRole('status')).toBeNull()
  })
})

describe('Session panel forge checkout', () => {
  it('shows no checkout row while the first inspection runs', () => {
    const b = tab(ready({ checkout: { state: 'pending' } }))
    expect(checkoutRow(b.view)).toBeNull()
    expect(b.view.container.querySelector('[data-forge-panel]')).toBeNull()
  })

  it('omits a directory outside a Git checkout', () => {
    const b = tab(ready({ checkout: { state: 'none' } }))
    expect(checkoutRow(b.view)).toBeNull()
  })

  it('shows a failed inspection and its message from the info button', () => {
    const b = tab(ready({ checkout: { state: 'failed', message: 'git status failed (128): fatal' } }))
    const row = checkoutRow(b.view)
    if (row === null) throw new Error('no checkout row')
    expect(row.textContent).toBe(en['checkout.failed'])
    fireEvent.click(within(row).getByRole('button', { name: en['reason.show'] }))
    expect(b.view.getByRole('tooltip').textContent).toBe('git status failed (128): fatal')
  })

  it('names the branch and kind of the project directory and shows its path on hover', () => {
    const b = tab(ready(), { home: '/work' })
    const row = checkoutRow(b.view)
    if (row === null) throw new Error('no checkout row')
    expect(row.textContent).toBe(`main${en['checkout.project']}${en['checkout.projectActions']}`)
    vi.useFakeTimers()
    fireEvent.pointerEnter(within(row).getByText('main'))
    act(() => { vi.advanceTimersByTime(500) })
    vi.useRealTimers()
    expect(b.view.getByRole('tooltip').textContent).toBe('Project directory: ~/repo')
    // The shared directory menu receives the full path the tooltip abbreviates.
    fireEvent.click(within(row).getByRole('button', { name: en['checkout.projectActions'] }))
    expect(b.opened).toEqual([{ kind: 'directory', value: { sessionId: SESSION, path: '/work/repo' } }])
  })

  it('names a detached HEAD with its commit', () => {
    const b = tab(ready({}, { branch: null }))
    expect(checkoutRow(b.view)?.textContent).toBe(`${en['checkout.detached']} · 0a1b2c3${en['checkout.project']}${en['checkout.projectActions']}`)
  })

  it('calls a linked worktree another tool created a worktree', () => {
    const b = tab(ready({}, { linked: true }))
    const row = checkoutRow(b.view)
    if (row === null) throw new Error('no checkout row')
    expect(row.textContent).toBe(`main${en['checkout.worktree']}${en['checkout.worktreeActions']}`)
    fireEvent.contextMenu(row)
    expect(b.opened).toEqual([{ kind: 'directory', value: { sessionId: SESSION, path: '/work/repo' } }])
  })

  it.each([
    ['its base branch', created({ path: '/work/repo-dsh' }), 'Worktree · from main'],
    ['the commit it started from', created({ path: '/work/repo-dsh', from: null, baseCommit: '0123456789abcdef' }), 'Worktree · from 0123456'],
  ])('names the worktree this Session created with %s', (_label, made, kind) => {
    const b = tab(ready({ directory: '/work/repo-dsh', worktree: worktree({ created: made }) }, { root: '/work/repo-dsh', branch: 'other', linked: true }))
    const row = checkoutRow(b.view)
    if (row === null) throw new Error('no checkout row')
    expect(row.textContent).toBe(`other${kind}${en['checkout.worktreeActions']}`)
    fireEvent.contextMenu(row)
    expect(b.opened).toEqual([{ kind: 'directory', value: { sessionId: SESSION, path: '/work/repo-dsh' } }])
  })

  it('shows detached HEAD in the worktree the Session created', () => {
    const b = tab(ready({ directory: '/work/repo-dsh', worktree: worktree({ created: created({ path: '/work/repo-dsh' }) }) },
      { root: '/work/repo-dsh', branch: null, commit: 'abc1234', linked: true }))
    expect(checkoutRow(b.view)?.textContent).toBe(`${en['checkout.detached']} · abc1234Worktree · from main${en['checkout.worktreeActions']}`)
  })

  it('names a removed worktree and restores it on request', () => {
    const b = tab(removed())
    const row = checkoutRow(b.view)
    if (row === null) throw new Error('no checkout row')
    expect(row.hasAttribute('data-missing')).toBe(true)
    expect(within(row).getByText('dsh/0a1b2c3d')).toBeTruthy()
    expect(within(row).getByText(en['missing.title'])).toBeTruthy()
    fireEvent.click(within(row).getByRole('button', { name: en['checkout.restore'] }))
    expect(b.restore).toHaveBeenCalledOnce()
    // The More button stays hidden, while the shared directory target keeps its full path.
    expect(row.querySelector('[data-row-part="menu"]')).toBeNull()
    fireEvent.contextMenu(row)
    expect(b.opened).toEqual([{ kind: 'directory', value: { sessionId: SESSION, path: '/work/repo-dsh' } }])
  })

  it('turns the restore button into a disabled spinner while a restoration runs', () => {
    const b = tab(removed(true, false, { restoration: { phase: 'prepare' } }))
    const row = checkoutRow(b.view)
    if (row === null) throw new Error('no checkout row')
    const restore = within(row).getByRole('button', { name: en['checkout.restore'] })
    expect(restore instanceof HTMLButtonElement && restore.disabled).toBe(true)
    expect(restore.querySelector('svg[data-state="ongoing"]')).not.toBeNull()
  })

  it.each([
    ['a branch for the project directory', () => ready(), IconBranchOutlineRegular],
    ['a branch for a linked worktree', () => ready({}, { linked: true }), IconBranchOutlineRegular],
    ['a branch for the worktree this Session created',
      () => ready({ directory: '/work/repo-dsh', worktree: worktree({ created: created({ path: '/work/repo-dsh' }) }) }, { root: '/work/repo-dsh', branch: 'other', linked: true }),
      IconBranchOutlineRegular],
    ['a warning for a removed worktree', () => removed(), IconWarningTriangleOutlineRegular],
  ])('marks the checkout with %s', (_label, state, Icon) => {
    const b = tab(state())
    const glyph = checkoutRow(b.view)?.querySelector('[data-row-part="icon"] svg')
    const expected = render(<Icon size={16} />).container.innerHTML
    expect(glyph?.outerHTML).toBe(expected)
  })
})

describe('Session panel forge local changes', () => {
  const local = { base: 'origin/main', files: [{ path: 'src/a.ts', additions: 3, deletions: 1, binary: false }] }
  const LOCAL_ADDRESS = changesAddress({ sessionId: SESSION, source: { kind: 'local' } })

  it('shows the changes of the checkout, opens them, and asks for a change request', () => {
    const b = tab(ready({ local }))
    const card = b.view.container.querySelector('[data-forge-local]')
    if (!(card instanceof HTMLElement)) throw new Error('no local changes card')
    expect(within(card).getByText('Local changes · 1 files')).toBeTruthy()
    expect(within(card).getByText('+3')).toBeTruthy()
    expect(within(card).getByText('−1')).toBeTruthy()
    fireEvent.click(within(card).getByRole('button', { name: 'Local changes · 1 files, 3 lines added, 1 lines deleted' }))
    expect(b.openResource).toHaveBeenLastCalledWith(LOCAL_ADDRESS, undefined)
    fireEvent.click(within(card).getByRole('button', { name: en['changes.local.actions'] }))
    fireEvent.click(screen.getByRole('menuitem', { name: en['change.viewChanges'] }))
    expect(b.openResource).toHaveBeenCalledTimes(2)
    expect(b.openResource).toHaveBeenLastCalledWith(LOCAL_ADDRESS, undefined)
    expect(b.dismissOverlay).toHaveBeenCalledTimes(2)
    fireEvent.click(within(card).getByRole('button', { name: en['changes.local.actions'] }))
    fireEvent.click(screen.getByRole('menuitem', { name: en['changes.local.create'] }))
    expect(b.createChangeRequest).toHaveBeenCalledOnce()
  })

  it('offers no change request for a checkout without a code host repository', () => {
    const b = tab(ready({ local, repository: null }))
    expect(b.view.container.querySelector('[data-forge-local]')).not.toBeNull()
    fireEvent.click(b.view.getByRole('button', { name: en['changes.local.actions'] }))
    expect(screen.queryByRole('menuitem', { name: en['changes.local.create'] })).toBeNull()
    expect(screen.getByRole('menuitem', { name: en['change.viewChanges'] })).toBeTruthy()
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
  })

  it.each([
    { label: 'a project with an open PR', linked: false, draft: false },
    { label: 'a project with a draft PR', linked: false, draft: true },
    { label: 'a linked worktree with an open PR', linked: true, draft: false },
    { label: 'a linked worktree with a draft PR', linked: true, draft: true },
  ])('keeps local and PR changes independent in $label', ({ linked, draft }) => {
    const request = entry(7, snapshot(7, { headBranch: 'main', draft }))
    const b = tab(ready({ local, changeRequests: [request] }, { linked }))
    expect(b.view.container.querySelector('[data-forge-local]')).not.toBeNull()
    expect(b.view.container.querySelector('[data-forge-change]')).not.toBeNull()
    fireEvent.click(b.view.getByRole('button', { name: en['changes.local.actions'] }))
    expect(screen.queryByRole('menuitem', { name: en['changes.local.create'] })).toBeNull()
    expect(screen.getByRole('menuitem', { name: en['change.viewChanges'] })).toBeTruthy()
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })

    fireEvent.click(b.view.getByRole('button', { name: 'Local changes · 1 files, 3 lines added, 1 lines deleted' }))
    expect(b.openResource).toHaveBeenLastCalledWith(LOCAL_ADDRESS, undefined)
    const requestCard = b.view.container.querySelector<HTMLElement>('[data-forge-change]')
    if (requestCard === null) throw new Error('no change request card')
    chooseAction(requestCard, '#7', en['change.viewChanges'])
    expect(b.openResource).toHaveBeenLastCalledWith(changesAddress({ sessionId: SESSION, source: { kind: 'change', url: request.url } }), undefined)
  })

  it.each([
    ['before the branch scope is read', ready()],
    ['while the branch scope changes nothing', ready({ local: { base: 'origin/main', files: [] } })],
  ])('hides the card %s', (_label, state) => {
    const b = tab(state)
    expect(b.view.container.querySelector('[data-forge-local]')).toBeNull()
  })

  it('keeps the card while the change request of the branch is closed or the HEAD is detached', () => {
    const closed = tab(ready({ local, changeRequests: [entry(7, snapshot(7, { headBranch: 'main', state: 'closed' }))] }))
    expect(closed.view.container.querySelector('[data-forge-local]')).not.toBeNull()
    cleanup()
    const detached = tab(ready({ local, changeRequests: [entry(7, snapshot(7, { headBranch: 'main' }))] }, { branch: null }))
    expect(detached.view.container.querySelector('[data-forge-local]')).not.toBeNull()
  })
})

describe('Session panel forge sign-in banner', () => {
  it('offers the GitHub CLI sign-in command for an unauthenticated GitHub host', () => {
    const b = tab(ready({ readiness: { state: 'unauthenticated', message: 'not logged in', signIn: { command: 'gh auth login --hostname github.com' } } }))
    const banner = b.view.getByRole('status')
    expect(within(banner).getByText('Sign in to github.com')).toBeTruthy()
    expect(banner.querySelector('[data-row-part="detail"]')?.textContent).toBe('gh auth login --hostname github.com')
    expect(within(banner).queryByText('not logged in')).toBeNull()
    fireEvent.click(within(banner).getByRole('button', { name: en['signin.copy'] }))
    expect(b.copyText).toHaveBeenCalledWith('gh auth login --hostname github.com')
  })

  it.each([
    ['with its message', 'token expired'],
    ['without a message', null],
  ])('asks to sign in to another code host %s', (_label, message) => {
    const b = tab(ready({
      repository: { forge: 'gitlab', host: 'gitlab.example.test', owner: 'octo', name: 'demo' },
      readiness: { state: 'unauthenticated', message, signIn: null },
    }))
    const banner = b.view.getByRole('status')
    expect(banner.textContent).toBe('Sign in to gitlab.example.test')
    expect(within(banner).queryByRole('button', { name: en['signin.copy'] })).toBeNull()
    if (message === null) expect(within(banner).queryByRole('button')).toBeNull()
    else {
      fireEvent.click(within(banner).getByRole('button', { name: en['reason.show'] }))
      expect(screen.getByRole('tooltip').textContent).toBe(message)
    }
  })

  it.each([
    ['with its message', 'spawn gh ENOENT'],
    ['without a message', null],
  ])('explains an unreachable host %s', (_label, message) => {
    const b = tab(ready({ readiness: { state: 'unavailable', message, signIn: null } }))
    const banner = b.view.getByRole('status')
    expect(banner.textContent).toBe("Can't read change requests on github.com")
    if (message === null) expect(within(banner).queryByRole('button')).toBeNull()
    else {
      fireEvent.click(within(banner).getByRole('button', { name: en['reason.show'] }))
      expect(screen.getByRole('tooltip').textContent).toBe(message)
    }
  })

  it.each([
    ['sign-in is unknown', ready({ readiness: null })],
    ['the host is signed in', ready()],
    ['no provider serves the repository', ready({ repository: null, readiness: { state: 'unauthenticated', message: 'not logged in', signIn: null } })],
  ])('shows no banner while %s', (_label, state) => {
    const b = tab(state)
    expect(b.view.queryByRole('status')).toBeNull()
  })
})

describe('Session panel forge change requests', () => {
  it('hides the empty section and refreshes the checkout automatically', () => {
    const b = tab(ready())
    expect(b.view.container.querySelector('[data-forge-panel]')).toBeNull()
    expect(b.view.queryByRole('list')).toBeNull()
    expect(b.refreshIfStale).toHaveBeenCalledOnce()
    fireEvent.focus(window)
    expect(b.refreshIfStale).toHaveBeenCalledTimes(2)
    expect(b.refresh).not.toHaveBeenCalled()
  })

  it('retries a failed change request until its refreshed snapshot arrives', async () => {
    const pending = Promise.withResolvers<undefined>()
    const failed = entry(1, { code: 'unavailable', message: 'offline' })
    const b = tab(ready({ changeRequests: [failed] }))
    b.refresh.mockReturnValueOnce(pending.promise)
    fireEvent.click(b.view.getByRole('button', { name: en.retry }))
    expect(b.refresh).toHaveBeenCalledOnce()
    expect(b.view.getByText(en['change.failure.unavailable'])).toBeTruthy()
    expect(expansion(b.view)).toEqual([true])
    await act(async () => { pending.resolve(undefined) })
    act(() => { b.panel.set({ state: ready({ changeRequests: [entry(1, snapshot(1))] }), disconnected: false }) })
    expect(b.view.queryByText(en['change.failure.unavailable'])).toBeNull()
    expect(b.view.queryByRole('button', { name: en.retry })).toBeNull()
    expect(expansion(b.view)).toEqual([true])
  })

  it.each([
    ['open', snapshot(1)],
    ['draft', snapshot(1, { draft: true })],
  ])('expands the only %s change request by default', (_label, only) => {
    const b = tab(ready({ changeRequests: [entry(1, only)] }))
    expect(b.view.getByText('1')).toBeTruthy()
    expect(expansion(b.view)).toEqual([true])
    cleanup()
    const several = tab(ready({ changeRequests: [entry(1, only), entry(2, snapshot(2, { state: 'merged' })), entry(3, null)] }))
    expect(several.view.getByText('3')).toBeTruthy()
    expect(expansion(several.view)).toEqual([false, false, false])
  })

  it('collapses every card while several change requests are open', () => {
    const b = tab(ready({ changeRequests: [entry(1, snapshot(1)), entry(2, snapshot(2))] }))
    expect(expansion(b.view)).toEqual([false, false])
  })

  it('keeps the cards the user expanded and collapsed across later updates', () => {
    const b = tab(ready({ changeRequests: [entry(1, snapshot(1)), entry(2, snapshot(2, { state: 'closed' }))] }))
    expect(expansion(b.view)).toEqual([false, false])
    fireEvent.click(b.view.getByRole('button', { name: 'Expand #1' }))
    expect(expansion(b.view)).toEqual([true, false])
    fireEvent.click(b.view.getByRole('button', { name: 'Collapse #1' }))
    fireEvent.click(b.view.getByRole('button', { name: 'Expand #2' }))
    expect(expansion(b.view)).toEqual([false, true])

    act(() => { b.panel.set({ state: ready({ changeRequests: [entry(1, snapshot(1, { title: 'Renamed' })), entry(2, snapshot(2, { state: 'closed' }))] }), disconnected: false }) })
    expect(expansion(b.view)).toEqual([false, true])
  })

  it('wires the card menu to the panel actions', async () => {
    const value = entry(7, snapshot(7))
    const b = tab(ready({ changeRequests: [value, entry(8, { code: 'unavailable', message: 'down' })] }))
    const card = b.view.container.querySelector('[data-forge-change="https://github.com/octo/demo/pull/7"]')
    if (!(card instanceof HTMLElement)) throw new Error('no card')
    chooseAction(card, '#7', en['change.view'])
    chooseAction(card, '#7', en['change.copy'])
    chooseAction(card, '#7', en['change.remove'])
    chooseAction(card, '#7', en['change.viewChanges'])
    fireEvent.click(b.view.getByRole('button', { name: en.retry }))
    expect(b.openResource).toHaveBeenCalledWith(
      changesAddress({ sessionId: SESSION, source: { kind: 'change', url: 'https://github.com/octo/demo/pull/7' } }), undefined,
    )
    expect(b.openLink).toHaveBeenCalledWith('https://github.com/octo/demo/pull/7')
    expect(b.copyText).toHaveBeenCalledWith('https://github.com/octo/demo/pull/7')
    expect(b.remove).toHaveBeenCalledWith(value)
    expect(b.refresh).toHaveBeenCalledOnce()
    await act(async () => {})
  })

  it('wires ready for review and merge to the panel actions', async () => {
    const draft = entry(7, snapshot(7, { draft: true }))
    const mergeable = entry(8, snapshot(8, { mergeReady: true, headSha: 'b'.repeat(40) }))
    const b = tab(ready({ changeRequests: [draft, mergeable] }))
    // Two open change requests both start collapsed.
    fireEvent.click(b.view.getByRole('button', { name: 'Expand #7' }))
    fireEvent.click(b.view.getByRole('button', { name: 'Expand #8' }))

    const draftCard = b.view.container.querySelector<HTMLElement>('[data-forge-change="https://github.com/octo/demo/pull/7"]')
    if (draftCard === null) throw new Error('no draft card')
    fireEvent.click(within(draftCard).getByRole('button', { name: 'Actions for #7' }))
    await act(async () => { fireEvent.click(screen.getByRole('menuitem', { name: en['change.markReady'] })) })
    fireEvent.click(b.view.getByRole('button', { name: en['change.merge'] }))
    await act(async () => {
      fireEvent.click(screen.getByRole('menuitem', { name: en['change.mergeConfirm'] }))
    })
    expect(b.markReady).toHaveBeenCalledWith(draft)
    expect(b.merge).toHaveBeenCalledWith(mergeable, { method: 'squash', headSha: 'b'.repeat(40) })
  })

  it('dates a finished change request from the current time', () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-10-09T12:00:00Z') })
    try {
      const b = tab(ready({ changeRequests: [entry(1, snapshot(1, { state: 'merged', closedAt: '2026-10-09T11:00:00Z' }))] }))
      expect(b.view.getByText('Merged into main · 1 h ago')).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('Session panel forge visibility', () => {
  it('refreshes on each panel opening and stops listening while hidden or unmounted', () => {
    const b = tab(ready({ changeRequests: [entry(1, snapshot(1))] }))
    expect(b.refreshIfStale).toHaveBeenCalledOnce()
    expect(checkoutRow(b.view)).not.toBeNull()
    expect(expansion(b.view)).toEqual([true])

    act(() => { b.visibility.set(false) })
    expect(b.view.container.innerHTML).toBe('')
    fireEvent.focus(window)
    expect(b.refreshIfStale).toHaveBeenCalledOnce()
    act(() => { b.visibility.set(true) })
    expect(b.refreshIfStale).toHaveBeenCalledTimes(2)
    expect(expansion(b.view)).toEqual([true])
    fireEvent.focus(window)
    expect(b.refreshIfStale).toHaveBeenCalledTimes(3)

    b.view.unmount()
    fireEvent.focus(window)
    expect(b.refreshIfStale).toHaveBeenCalledTimes(3)
  })

  it('waits to refresh until a hidden panel opens, also before the first state', () => {
    const b = tab(null, { visible: false })
    expect(b.view.container.innerHTML).toBe('')
    expect(b.refreshIfStale).not.toHaveBeenCalled()
    fireEvent.focus(window)
    expect(b.refreshIfStale).not.toHaveBeenCalled()
    act(() => { b.visibility.set(true) })
    expect(b.refreshIfStale).toHaveBeenCalledOnce()
    expect(b.view.container.innerHTML).toBe('')
  })
})
