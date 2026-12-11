// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { SlotTestRuntime } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import { SidebarSessionView } from '../src/client/session-view.ts'
import { SidebarSessionViews } from '../src/client/session-views.ts'

const A = 'a' as SessionId
const B = 'b' as SessionId
const TAB = 'tab' as TabId
const runtimes: SlotTestRuntime[] = []
const owners: { dispose(): void }[] = []

afterEach(async () => {
  for (const owner of owners.splice(0)) owner.dispose()
  for (const runtime of runtimes.splice(0)) await runtime.dispose()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function runtime(fixture: Omit<Parameters<SlotTestRuntime['sessions']['add']>[0], 'id'> = {}) {
  const runtime = await SlotTestRuntime.create()
  runtimes.push(runtime)
  await runtime.sessions.add({ id: A, ...fixture })
  await runtime.sessions.add({ id: B })
  return runtime
}

function frames() {
  let next = 0
  const pending = new Map<number, FrameRequestCallback>()
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    const id = ++next
    pending.set(id, callback)
    return id
  })
  vi.stubGlobal('cancelAnimationFrame', (id: number) => { pending.delete(id) })
  return () => {
    const batch = [...pending.values()]
    pending.clear()
    for (const callback of batch) callback(performance.now())
  }
}

it('keeps one reference per View until the final committed root of a retired View unmounts', async () => {
  const r = await runtime()
  const disposed = vi.fn()
  const changed = vi.fn()
  const view = new SidebarSessionView(A, r.sessions, disposed, changed)
  owners.push(view)
  await view.reference.ready
  const release = vi.spyOn(view.reference, 'release')
  const firstMount = view.mount()
  const secondMount = view.mount()
  const first = new AbortController()
  const second = new AbortController()
  const firstHold = view.retainTab(TAB, first.signal)
  const secondHold = view.retainTab(TAB, second.signal)
  firstHold()
  firstHold()
  expect(view.hasRetainedTabs).toBe(true)
  expect(changed).toHaveBeenCalledOnce()
  second.abort()
  secondHold()
  expect(view.hasRetainedTabs).toBe(false)
  view.retainTab(TAB, second.signal)()
  view.retire()
  firstMount()
  expect(release).not.toHaveBeenCalled()
  secondMount()
  expect(release).toHaveBeenCalledOnce()
  view.retainTab(TAB, first.signal)()
  view.dispose()
  expect(disposed).toHaveBeenCalledExactlyOnceWith(view)
})

it('retires only unselected Views without retained bodies and rejects released reference identities', async () => {
  const r = await runtime()
  const views = new SidebarSessionViews(r.sessions)
  owners.push(views)
  views.select(A)
  const first = views.source.getSnapshot()
  const a = first[0]!
  views.select(A)
  expect(views.source.getSnapshot()).toBe(first)
  const unmount = views.mount(a.reference)
  const lifetime = new AbortController()
  const release = vi.spyOn(a.reference, 'release')
  a.retainTab(TAB, lifetime.signal)
  views.select(B)
  expect(views.source.getSnapshot().map(view => [view.sessionId, view.selected])).toEqual([[A, false], [B, true]])
  lifetime.abort()
  expect(views.source.getSnapshot().map(view => view.sessionId)).toEqual([B])
  expect(release).not.toHaveBeenCalled()
  unmount()
  expect(release).toHaveBeenCalledOnce()
  expect(() => views.mount(a.reference)).toThrow('no longer owned')
  views.select(undefined)
  expect(views.source.getSnapshot()).toEqual([])
  views.dispose()
  views.select(A)
  views.mount(a.reference)()
  expect(views.source.getSnapshot()).toEqual([])
})

it('reports opening failure and releases Views even when committed roots are still present', async () => {
  const r = await runtime()
  const reference = r.sessions.retain(A, { source: 'sidebarView' })
  const failure = new Error('opening failed')
  const release = vi.fn(() => { reference.release() })
  vi.spyOn(r.sessions, 'retain').mockReturnValueOnce({
    sessionId: reference.sessionId,
    get binding() { return reference.binding },
    ready: Promise.reject(failure),
    release,
    [Symbol.dispose]: () => { reference.release() },
  })
  const error = vi.spyOn(console, 'error').mockImplementation(() => {})
  const views = new SidebarSessionViews(r.sessions)
  owners.push(views)
  views.select(A)
  const view = views.source.getSnapshot()[0]!
  const unmount = views.mount(view.reference)
  await expect(view.reference.ready).rejects.toBe(failure)
  expect(error).toHaveBeenCalledWith('Sidebar Session opening failed:', failure)
  views.dispose()
  expect(release).toHaveBeenCalledOnce()
  unmount()
  expect(release).toHaveBeenCalledOnce()
})

it('waits for the history snapshot and committed root before allowing a conversation paint ahead of content', async () => {
  const paint = frames()
  const opening = Promise.withResolvers<void>()
  const r = await runtime({ snapshot: { openState: 'loading' }, initialOpen: () => opening.promise })
  const prepared = vi.fn()
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn(), prepared)
  owners.push(view)
  const unmount = view.mount()
  paint()
  paint()
  expect(view.contentReady).toBe(false)
  opening.resolve()
  await view.reference.ready
  paint()
  paint()
  expect(view.contentReady).toBe(false)
  await r.sessions.updateSessionSnapshot(A, snapshot => { snapshot.openState = 'open' })
  paint()
  expect(view.contentReady).toBe(false)
  paint()
  expect(view.contentReady).toBe(true)
  expect(prepared).toHaveBeenCalledExactlyOnceWith(view)
  unmount()
})

it('does not prepare an open Session before a root is committed', async () => {
  const paint = frames()
  const r = await runtime()
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn())
  owners.push(view)
  await view.reference.ready
  paint()
  paint()
  expect(view.contentReady).toBe(false)
  const unmount = view.mount()
  paint()
  expect(view.contentReady).toBe(false)
  paint()
  expect(view.contentReady).toBe(true)
  unmount()
})

it('waits through a reopening failure before first preparation and keeps prepared content through later reconnects', async () => {
  const paint = frames()
  const r = await runtime()
  const prepared = vi.fn()
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn(), prepared)
  owners.push(view)
  const unmount = view.mount()
  await view.reference.ready
  paint()
  await r.sessions.updateSessionSnapshot(A, snapshot => { snapshot.openState = 'loading' })
  paint()
  expect(view.contentReady).toBe(false)
  await r.sessions.updateSessionSnapshot(A, snapshot => { snapshot.openState = 'error' })
  paint()
  expect(view.contentReady).toBe(false)
  await r.sessions.updateSessionSnapshot(A, snapshot => { snapshot.openState = 'open' })
  paint()
  paint()
  expect(view.contentReady).toBe(true)
  await r.sessions.updateSessionSnapshot(A, snapshot => { snapshot.openState = 'loading' })
  paint()
  paint()
  expect(view.contentReady).toBe(true)
  expect(prepared).toHaveBeenCalledOnce()
  unmount()
})

it.each(['retire', 'dispose', 'unmount'] as const)('cancels pending content preparation when a root %s occurs between paints', async (action) => {
  const paint = frames()
  const r = await runtime()
  const prepared = vi.fn()
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn(), prepared)
  owners.push(view)
  const unmount = view.mount()
  await view.reference.ready
  paint()
  if (action === 'unmount') unmount()
  else view[action]()
  paint()
  expect(view.contentReady).toBe(false)
  expect(prepared).not.toHaveBeenCalled()
  if (action !== 'unmount') unmount()
})

it('allows preparation after an uncommitted root mounts again without acquiring another reference', async () => {
  const paint = frames()
  const r = await runtime()
  const retain = vi.spyOn(r.sessions, 'retain')
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn())
  owners.push(view)
  await view.reference.ready
  const unmount = view.mount()
  paint()
  unmount()
  paint()
  expect(view.contentReady).toBe(false)
  const again = view.mount()
  paint()
  paint()
  expect(view.contentReady).toBe(true)
  expect(retain).toHaveBeenCalledOnce()
  again()
})

it('releases an opening View without reporting cancellation as an opening error', async () => {
  const opening = Promise.withResolvers<void>()
  const r = await runtime({ initialOpen: () => opening.promise })
  const error = vi.spyOn(console, 'error').mockImplementation(() => {})
  const prepared = vi.fn()
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn(), prepared)
  owners.push(view)
  view.dispose()
  opening.resolve()
  await expect(view.reference.ready).rejects.toThrow('released')
  await Promise.resolve()
  expect(error).not.toHaveBeenCalled()
  expect(prepared).not.toHaveBeenCalled()
})

it('uses a guarded microtask in a renderer without animation frames', async () => {
  vi.stubGlobal('requestAnimationFrame', undefined)
  const r = await runtime()
  const prepared = vi.fn()
  const view = new SidebarSessionView(A, r.sessions, vi.fn(), vi.fn(), prepared)
  owners.push(view)
  await view.reference.ready
  const unmount = view.mount()
  expect(view.contentReady).toBe(false)
  await Promise.resolve()
  expect(view.contentReady).toBe(true)
  expect(prepared).toHaveBeenCalledOnce()
  unmount()
})

it('publishes readiness on the selected View and retains it with an already opened body', async () => {
  const paint = frames()
  const r = await runtime()
  const views = new SidebarSessionViews(r.sessions)
  owners.push(views)
  views.select(A)
  const first = views.source.getSnapshot()[0]!
  const unmount = views.mount(first.reference)
  const lifetime = new AbortController()
  first.retainTab(TAB, lifetime.signal)
  await first.reference.ready
  paint()
  expect(views.source.getSnapshot()[0]!.contentReady).toBe(false)
  paint()
  expect(views.source.getSnapshot()[0]!.contentReady).toBe(true)
  views.select(B)
  views.select(A)
  const returned = views.source.getSnapshot().find(view => view.selected)!
  expect(returned.reference).toBe(first.reference)
  expect(returned.contentReady).toBe(true)
  lifetime.abort()
  unmount()
})

it('releases withdrawn View resources only after its committed root leaves', async () => {
  const r = await runtime()
  const released = vi.fn()
  const views = new SidebarSessionViews(r.sessions, released)
  owners.push(views)
  views.select(A)
  const first = views.source.getSnapshot()[0]!
  const unmount = views.mount(first.reference)
  views.select(B)
  expect(released).not.toHaveBeenCalled()
  unmount()
  expect(released).toHaveBeenCalledExactlyOnceWith(A)
})

it('does not release a newer same-Session View when a superseded root finishes unmounting', async () => {
  const r = await runtime()
  const released = vi.fn()
  const views = new SidebarSessionViews(r.sessions, released)
  owners.push(views)
  views.select(A)
  const first = views.source.getSnapshot()[0]!
  const unmount = views.mount(first.reference)
  views.select(B)
  views.select(A)
  const replacement = views.source.getSnapshot()[0]!
  expect(replacement.reference).not.toBe(first.reference)
  released.mockClear()
  unmount()
  expect(released).not.toHaveBeenCalled()
  expect(replacement.reference.binding.sessionId).toBe(A)
})
