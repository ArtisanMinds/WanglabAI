/**
 * The Tab domain: what a record carries that the layout does not, and how long.
 *
 * Every assertion here is a lifetime rule a tab type relies on through its
 * owner props: the signal aborts exactly when the record is gone, the pin lasts
 * exactly as long, an undone close is a new occurrence, another session's
 * records are left alone, and a tab's own actions name the tab's session and land where the tab is now.
 */
import { describe, expect, it, vi } from 'vitest'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { LayoutState, TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import { DockController, getPane } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import { TabDomain } from '../src/client/tab-domain.ts'
import type { SidebarRightNavigator } from '../src/client/tab-domain.ts'

// The params map is empty in this package; a test-only scheme lets specs hand
// parameters through the typed `open`/`navigate` faces.
declare module '../src/client/contract/params.ts' {
  interface SidebarRightResourceParamsMap {
    test: { line?: number; x?: number }
  }
}

const SESSION = 's-one' as SessionId
const OTHER = 's-two' as SessionId

/** A layout driven by the kit's own controller; the domain only ever reads snapshots. */
function layouts() {
  const controller = new DockController({
    makeInitialTab: id => ({ id, kind: 'guide', contentId: 'sidebar://guide', title: 'Start' }),
    makePaneTab: id => ({ id, kind: 'guide', contentId: 'sidebar://guide', title: 'Start' }),
  })
  controller.setExpanded(true)
  const current = (): LayoutState => controller.getSnapshot().state
  return { controller, current }
}

function harness() {
  const navigator = { openResourceIn: vi.fn(), openTabIn: vi.fn(), closeIn: vi.fn() } satisfies
    SidebarRightNavigator & Record<string, ReturnType<typeof vi.fn>>
  const pin = vi.fn<(address: string, signal: AbortSignal) => void>()
  const domain = new TabDomain(navigator, pin)
  return { domain, navigator, pin, ...layouts() }
}

/** The record for a tab id, as the seat would hand it over. */
function recordOf(state: LayoutState, tabId: TabId) {
  const tab = state.tabs[tabId]
  if (tab === undefined) throw new Error(`expected tab ${tabId}`)
  return tab
}

describe('TabDomain — occurrences follow records', () => {
  it('pins a record\'s address on first visibility, with the occurrence\'s signal', () => {
    const { domain, pin, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const occurrence = domain.occurrence(SESSION, recordOf(current(), tabId))
    expect(pin).toHaveBeenCalledWith('dsh-resource://file/session/s-one/a.txt', occurrence.signal)
    expect(occurrence.signal.aborted).toBe(false)
    // The inactive seeded guide keeps its occurrence without starting a resource.
    expect(pin).not.toHaveBeenCalledWith('sidebar://guide', expect.any(AbortSignal))
    expect(pin).toHaveBeenCalledTimes(1)
  })

  it('pins once per occurrence, however many times the layout commits', () => {
    const { domain, pin, controller, current } = harness()
    controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    controller.setExpanded(true)
    domain.sync(SESSION, current(), true)
    expect(pin).toHaveBeenCalledTimes(1)
  })

  it('keeps restored records without reading hidden resources and pins each only when first shown', () => {
    const { domain, pin, controller, current } = harness()
    const first = controller.openContent({ kind: 'text', contentId: 'file:a', title: 'a' })
    const second = controller.openContent({ kind: 'text', contentId: 'file:b', title: 'b' })
    domain.sync(SESSION, current(), false)
    const held = domain.occurrence(SESSION, { id: first })
    const selected = domain.occurrence(SESSION, { id: second })
    expect(pin).not.toHaveBeenCalled()
    const saved = current()
    domain.sync(SESSION, saved, true)
    expect(current()).toBe(saved)
    expect(pin.mock.calls.map(([address]) => address)).toEqual(['file:b'])
    controller.focusTab(first)
    domain.sync(SESSION, current(), true)
    expect(pin.mock.calls.map(([address]) => address)).toEqual(['file:b', 'file:a'])
    controller.setExpanded(false)
    domain.sync(SESSION, current(), true)
    expect(held.signal.aborted).toBe(false)
    expect(selected.signal.aborted).toBe(false)
    controller.setExpanded(true)
    domain.sync(SESSION, current(), true)
    expect(pin).toHaveBeenCalledTimes(2)
  })

  it('prepares selected files in both split panes and leaves inactive tabs deferred', () => {
    const { domain, pin, controller, current } = harness()
    controller.openContent({ kind: 'text', contentId: 'file:left', title: 'left' })
    controller.splitPane()
    controller.openContent({ kind: 'text', contentId: 'file:hidden-right', title: 'hidden' })
    controller.openContent({ kind: 'text', contentId: 'file:right', title: 'right' })
    domain.sync(SESSION, current(), true)
    expect(pin.mock.calls.map(([address]) => address).sort()).toEqual(['file:left', 'file:right'])
  })

  it('prepares visible floating content while the dock remains collapsed', () => {
    const { domain, pin, controller, current } = harness()
    controller.openContent({ kind: 'text', contentId: 'file:dock', title: 'dock' })
    const floating = controller.openContent({ kind: 'text', contentId: 'file:float', title: 'float' })
    controller.floatTab(floating)
    controller.setExpanded(false)
    domain.sync(SESSION, current(), true)
    expect(pin.mock.calls.map(([address]) => address)).toEqual(['file:float'])
  })

  it('releases one Session surface without changing another and restores fresh tab lifetimes on return', () => {
    const { domain, pin, controller, current } = harness()
    const first = controller.openContent({ kind: 'text', contentId: 'file:a', title: 'a' })
    domain.sync(SESSION, current(), true)
    const held = domain.occurrence(SESSION, { id: first })
    const other = layouts()
    const second = other.controller.openContent({ kind: 'text', contentId: 'file:b', title: 'b' })
    domain.sync(OTHER, other.current(), true)
    const retained = domain.occurrence(OTHER, { id: second })
    domain.forget(SESSION)
    domain.forget(SESSION)
    expect(held.signal.aborted).toBe(true)
    expect(retained.signal.aborted).toBe(false)
    const saved = current()
    domain.sync(SESSION, saved, true)
    const restored = domain.occurrence(SESSION, { id: first })
    expect(restored).not.toBe(held)
    expect(restored.signal.aborted).toBe(false)
    expect(current()).toBe(saved)
    expect(pin.mock.calls.filter(([address]) => address === 'file:a')).toHaveLength(2)
  })

  it('aborts the occurrence when its record vanishes, and builds a new one when undo restores it', () => {
    const { domain, pin, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const first = domain.occurrence(SESSION, recordOf(current(), tabId))
    controller.closeTab(tabId)
    domain.sync(SESSION, current(), true)
    expect(first.signal.aborted).toBe(true)
    controller.undo()
    domain.sync(SESSION, current(), true)
    const second = domain.occurrence(SESSION, recordOf(current(), tabId))
    expect(second).not.toBe(first)
    expect(second.signal.aborted).toBe(false)
    expect(second.navigation.getSnapshot()).toEqual({ address: 'dsh-resource://file/session/s-one/a.txt', params: undefined, revision: 0 })
    expect(pin.mock.calls.filter(([address]) => address === 'dsh-resource://file/session/s-one/a.txt')).toHaveLength(2)
  })

  it('leaves another session\'s occurrences alone when a session is synced', () => {
    const { domain, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const held = domain.occurrence(SESSION, recordOf(current(), tabId))
    const other = layouts()
    domain.sync(OTHER, other.current(), true)
    expect(held.signal.aborted).toBe(false)
  })

  it('aborts every occurrence of every session on dispose', () => {
    const { domain, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    domain.sync(OTHER, layouts().current(), true)
    const held = domain.occurrence(SESSION, recordOf(current(), tabId))
    domain.dispose()
    expect(held.signal.aborted).toBe(true)
  })
})

describe('TabDomain — navigation', () => {
  it('creates the occurrence for a tab the seat has not shown yet, at revision 1, and pins it on the next sync', () => {
    const { domain, pin, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.navigate(SESSION, tabId, { address: 'dsh-resource://file/session/s-one/a.txt', params: { line: 7 } })
    expect(pin).not.toHaveBeenCalled()
    const occurrence = domain.occurrence(SESSION, recordOf(current(), tabId))
    expect(occurrence.navigation.getSnapshot()).toEqual({ address: 'dsh-resource://file/session/s-one/a.txt', params: { line: 7 }, revision: 1 })
    domain.sync(SESSION, current(), true)
    expect(domain.occurrence(SESSION, recordOf(current(), tabId))).toBe(occurrence)
    expect(pin).toHaveBeenCalledWith('dsh-resource://file/session/s-one/a.txt', occurrence.signal)
  })

  it('steps the revision on every navigation, params changed or not, and notifies', () => {
    const { domain, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const occurrence = domain.occurrence(SESSION, recordOf(current(), tabId))
    const seen = vi.fn()
    occurrence.navigation.subscribe(seen)
    domain.navigate(SESSION, tabId, { address: 'dsh-resource://file/session/s-one/a.txt', params: { line: 3 } })
    domain.navigate(SESSION, tabId, { address: 'dsh-resource://file/session/s-one/a.txt', params: { line: 3 } })
    expect(occurrence.navigation.getSnapshot()).toEqual({ address: 'dsh-resource://file/session/s-one/a.txt', params: { line: 3 }, revision: 2 })
    expect(seen).toHaveBeenCalledTimes(2)
  })

  it('refuses an uncommitted occurrence without creating it during a read', () => {
    const { domain, pin, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    expect(() => domain.occurrence(SESSION, { id: tabId })).toThrow('has no committed occurrence')
    expect(pin).not.toHaveBeenCalled()
    domain.sync(SESSION, current(), true)
    const occurrence = domain.occurrence(SESSION, { id: tabId })
    expect(domain.occurrence(SESSION, { id: tabId })).toBe(occurrence)
    expect(pin).toHaveBeenCalledWith('dsh-resource://file/session/s-one/a.txt', occurrence.signal)
    controller.closeTab(tabId)
    domain.sync(SESSION, current(), true)
    expect(() => domain.occurrence(SESSION, { id: tabId })).toThrow('has no committed occurrence')
  })
})

describe('TabDomain — a tab\'s own actions', () => {
  it('opens into the pane holding the tab at call time, including after it was moved', () => {
    const { domain, navigator, controller, current } = harness()
    controller.setExpanded(true)
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    controller.splitPane()
    domain.sync(SESSION, current(), true)
    const occurrence = domain.occurrence(SESSION, recordOf(current(), tabId))
    const home = current().nodes[current().rootId]
    if (home?.kind !== 'split') throw new Error('expected a split root')
    const [left, right] = home.children
    if (left === undefined || right === undefined) throw new Error('expected two panes')
    const leftPane = getPane(current(), left).id
    const rightPane = getPane(current(), right).id
    occurrence.tabActions.openResource('dsh-resource://file/session/s-one/b.txt')
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt', { paneId: leftPane })
    controller.placeTab(tabId, rightPane, 0)
    domain.sync(SESSION, current(), true)
    occurrence.tabActions.openResource('dsh-resource://file/session/s-one/b.txt', { params: { line: 1 } })
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt', { paneId: rightPane, params: { line: 1 } })
    // The caller's pane wins over the default.
    occurrence.tabActions.openResource('dsh-resource://file/session/s-one/b.txt', { paneId: leftPane })
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt', { paneId: leftPane })
  })

  it('opens unplaced from a floating tab, since a floating pane holds one tab', () => {
    const { domain, navigator, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    controller.floatTab(tabId)
    domain.sync(SESSION, current(), true)
    domain.occurrence(SESSION, recordOf(current(), tabId)).tabActions.openResource('dsh-resource://file/session/s-one/b.txt')
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt', {})
  })

  it('replaces itself and closes itself through the navigator', () => {
    const { domain, navigator, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const { tabActions } = domain.occurrence(SESSION, recordOf(current(), tabId))
    tabActions.openTab('files', { replaceTab: true })
    expect(navigator.openTabIn).toHaveBeenLastCalledWith(SESSION, 'files', { replaceTab: tabId })
    tabActions.openResource('dsh-resource://file/session/s-one/b.txt', { replaceTab: true })
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt', { replaceTab: tabId })
    tabActions.close()
    expect(navigator.closeIn).toHaveBeenCalledWith(SESSION, tabId)
  })

  it('passes placement options through, so a tab may prefer a new pane and open a second copy', () => {
    const { domain, navigator, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const { tabActions } = domain.occurrence(SESSION, recordOf(current(), tabId))
    tabActions.openResource('dsh-resource://file/session/s-one/a.txt', {
      preferNewPane: true,
      revealIfOpened: false,
    })
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(
      SESSION,
      'dsh-resource://file/session/s-one/a.txt',
      { paneId: current().rootId, preferNewPane: true, revealIfOpened: false },
    )
  })

  it('passes only an explicit host and params, never this tab\'s pane or itself for replacement', () => {
    const { domain, navigator, controller, current } = harness()
    const tabId = controller.openContent({ kind: 'text', contentId: 'dsh-resource://file/session/s-one/a.txt', title: 'a' })
    domain.sync(SESSION, current(), true)
    const { tabActions } = domain.occurrence(SESSION, recordOf(current(), tabId))
    tabActions.openResource('dsh-resource://file/session/s-one/b.txt', {
      destination: 'float', replaceTab: true, paneId: getPane(current(), current().rootId).id, preferNewPane: true, revealIfOpened: false, params: { line: 8 },
    })
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt',
      { destination: 'float', params: { line: 8 } })
    tabActions.openResource('dsh-resource://file/session/s-one/b.txt', { destination: 'sidebar' })
    expect(navigator.openResourceIn).toHaveBeenLastCalledWith(SESSION, 'dsh-resource://file/session/s-one/b.txt',
      { destination: 'sidebar', params: undefined })
  })
})
