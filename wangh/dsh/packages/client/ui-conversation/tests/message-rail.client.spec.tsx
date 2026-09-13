// @vitest-environment jsdom

import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import type { ConversationSnapshot, SessionId, UserMessageNode } from '@deepseek-ai/dsh-client-runtime/client'
import { EMPTY_CONVERSATION_VIEWS } from '@deepseek-ai/dsh-client-runtime/client'
import { bindSnapshotSelector, makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { MessageRail } from '../src/client/chat/MessageRail.tsx'
import { en } from '../src/client/locales.ts'
import { chatSnapshotFixture } from './chat-snapshot-fixture.client.ts'

let columnWidth = 1_000
let gutter = 100
let viewportLeft = 0
let viewportTop = 0
let composerTop = 700
let resize: () => void

beforeEach(() => {
  columnWidth = 1_000
  gutter = 100
  viewportLeft = 0
  viewportTop = 0
  composerTop = 700
  vi.useFakeTimers()
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) { resize = callback }
    observe() {}
    disconnect() {}
  })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    if (this.hasAttribute('data-conversation-scroll')) {
      return { left: viewportLeft, top: viewportTop, right: viewportLeft + columnWidth, bottom: 700, width: columnWidth, height: 700 - viewportTop } as DOMRect
    }
    if (this.hasAttribute('data-chat-flow')) {
      return { left: viewportLeft + gutter, top: 0, right: viewportLeft + columnWidth - gutter, bottom: 20_000, width: columnWidth - 2 * gutter, height: 20_000 } as DOMRect
    }
    if (this.hasAttribute('data-composer-seat')) return { top: composerTop } as DOMRect
    const index = Number(this.dataset.railFixtureIndex ?? 0)
    return { left: 100, top: index * 80, bottom: index * 80 + 40, width: 700, height: 40 } as DOMRect
  })
})

afterEach(() => {
  cleanup()
  document.documentElement.removeAttribute('data-sidebar-resizing')
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function harness(count: number) {
  const nodes: UserMessageNode[] = Array.from({ length: count }, (_, index) => ({
    kind: 'user', seq: index + 1, time: 1_800_000_000_000 + index * 1_000,
    content: [{ type: 'text', text: `Question ${index + 1}` }], source: null,
  }))
  const snapshot: ConversationSnapshot = {
    sessionId: 'rail' as SessionId, views: EMPTY_CONVERSATION_VIEWS,
    chat: chatSnapshotFixture({ nodes }), nodes,
    turnTimings: new Map(), turnEnds: new Map(), partial: null, runningCalls: [],
    pending: [], queue: [], running: false, composerPhase: 'active', removed: false,
    openState: 'open', openError: null, hasMore: true, loadingOlder: false,
    promptError: null, blank: false, subagent: null, lastAgentError: null,
  }
  const source = { getSnapshot: () => snapshot, subscribe: () => () => {} }
  const useSession = bindSnapshotSelector(source)
  const t = makeTranslate({ ...en, 'chat.messageRail': 'Message navigation', 'chat.messageRail.jump': 'Go to message' })
  const jumpTo = vi.fn()
  const loadOlder = vi.fn()
  function View({ hasMore = true, loadingOlder = false }: { hasMore?: boolean; loadingOlder?: boolean }) {
    const listRef = useRef<HTMLDivElement | null>(null)
    const columnRef = useRef<HTMLDivElement | null>(null)
    return <div ref={listRef} data-conversation-scroll="">
      <div ref={columnRef} data-chat-flow="">
        {snapshot.chat.order.map((key, index) => <div key={key}
          data-chat-anchor-key={key} data-chat-flow-kind="user" data-rail-fixture-index={index} />)}
      </div>
      <div data-composer-seat="" />
      <MessageRail nodeKeys={snapshot.chat.order} useSession={useSession} listRef={listRef}
        columnRef={columnRef} hasMore={hasMore} loadingOlder={loadingOlder} loadOlder={loadOlder} jumpTo={jumpTo} t={t} />
    </div>
  }
  return { View, jumpTo, loadOlder }
}

it('keeps 50 sampled turns without an arrow and pages on upward scrolling', () => {
  const h = harness(200)
  const view = render(<h.View />)
  expect(screen.getByRole('navigation', { name: 'Message navigation' })).toBeTruthy()
  expect(screen.getAllByRole('button', { name: /^Go to message:/ }).length).toBe(50)
  expect(screen.getByRole('button', { name: 'Go to message: Question 1' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Load earlier' })).toBeNull()
  expect(h.loadOlder).not.toHaveBeenCalled()
  const button = screen.getByRole('button', { name: 'Go to message: Question 200' })
  fireEvent.pointerEnter(button)
  expect(screen.getByRole('tooltip').textContent).toContain('Question 200')
  fireEvent.click(button)
  expect(h.jumpTo).toHaveBeenCalledWith('fixture:user:200')
  expect(view.container.querySelector('[data-message-rail-focus]')?.getAttribute('data-chat-anchor-key')).toBe('fixture:user:200')
  act(() => { vi.advanceTimersByTime(1_000) })
  expect(view.container.querySelector('[data-message-rail-focus]')).toBeNull()
  fireEvent.wheel(view.container.querySelector('[data-conversation-scroll]')!, { deltaY: -100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledTimes(1)
  fireEvent.wheel(view.container.querySelector('[data-conversation-scroll]')!, { deltaY: -100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledTimes(1)
})

it('waits for upward intent near the beginning and pauses while busy or exhausted', () => {
  const h = harness(200)
  const view = render(<h.View />)
  const viewport = view.container.querySelector<HTMLElement>('[data-conversation-scroll]')!
  viewport.scrollTop = 500
  fireEvent.scroll(viewport)
  fireEvent.wheel(viewport, { deltaY: -100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).not.toHaveBeenCalled()
  viewport.scrollTop = 120
  fireEvent.scroll(viewport)
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledOnce()
  view.rerender(<h.View loadingOlder />)
  fireEvent.wheel(viewport, { deltaY: -100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledOnce()
  view.rerender(<h.View />)
  fireEvent.wheel(viewport, { deltaY: 100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledOnce()
  fireEvent.wheel(viewport, { deltaY: -100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledTimes(2)
  view.rerender(<h.View hasMore={false} />)
  fireEvent.wheel(viewport, { deltaY: -100 })
  act(() => { vi.advanceTimersByTime(20) })
  expect(h.loadOlder).toHaveBeenCalledTimes(2)
})

it('keeps the rail and preview inside the current conversation when panels resize', () => {
  const h = harness(200)
  render(<h.View />)
  viewportLeft = 220
  viewportTop = 60
  columnWidth = 200
  composerTop = 310
  act(() => { resize(); vi.advanceTimersByTime(20) })
  const rail = screen.getByRole('navigation')
  expect(rail.style.left).toBe('232px')
  expect(Number.parseFloat(rail.style.top)).toBeGreaterThanOrEqual(viewportTop)
  expect(Number.parseFloat(rail.style.top) + Number.parseFloat(rail.style.height)).toBeLessThan(composerTop)
  fireEvent.pointerEnter(screen.getByRole('button', { name: 'Go to message: Question 200' }))
  const preview = screen.getByRole('tooltip')
  expect(preview.style.maxWidth).toBe('136px')
  expect(Number.parseFloat(preview.style.top) + preview.getBoundingClientRect().height).toBeLessThan(composerTop)
})

it('follows the actual message gutter even for a single turn and a narrow window', () => {
  const h = harness(1)
  const view = render(<h.View />)
  expect(screen.queryByRole('navigation')).not.toBeNull()
  columnWidth = 390
  gutter = 24
  fireEvent(window, new Event('resize'))
  act(() => { vi.advanceTimersByTime(20) })
  expect(screen.getByRole('navigation').style.width).toBe('8px')
  gutter = 0
  fireEvent(window, new Event('resize'))
  act(() => { vi.advanceTimersByTime(20) })
  expect(screen.queryByRole('navigation')).toBeNull()
  view.unmount()
  columnWidth = 1_000
  fireEvent(window, new Event('resize'))
  act(() => { vi.runOnlyPendingTimers() })
  expect(screen.queryByRole('navigation')).toBeNull()
})

it('keeps the sampled rail stable during sidebar drag and recalibrates on release', async () => {
  const h = harness(200)
  render(<h.View />)
  const rail = screen.getByRole('navigation')
  const left = rail.style.left
  await act(async () => { document.documentElement.setAttribute('data-sidebar-resizing', '') })
  viewportLeft = 340
  act(() => { resize(); vi.advanceTimersByTime(80) })
  expect(rail.style.left).toBe(left)
  expect(screen.getAllByRole('button', { name: /^Go to message:/ })).toHaveLength(50)
  await act(async () => { document.documentElement.removeAttribute('data-sidebar-resizing') })
  act(() => { vi.advanceTimersByTime(20) })
  expect(rail.style.left).toBe('352px')
  expect(screen.getAllByRole('button', { name: /^Go to message:/ })).toHaveLength(50)
})
