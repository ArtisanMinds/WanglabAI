/** Directory subscriptions and read settlements through the face's real store actions. */
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { RemoteError } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { WorkspaceDirectoryListing } from '@deepseek-ai/dsh-api-workspace-files/types'
import { childPath, createList, filesFace } from '../src/client/face.ts'
import type { WorkspaceFilesListRemote } from '../src/client/face.ts'
import { createFilesStore } from '../src/client/store.ts'
import type { DirLevel } from '../src/client/store.ts'
import { DirectoryNode } from '../src/client/directory-node.ts'
import { scriptedList } from './scripted-list.client.ts'
import type { TabId } from '@deepseek-ai/dsh-client-ui-dockkit'

const SESSION = 's-1' as SessionId
const ROOT = '/work/app'
const TAB = 'tab-1' as TabId

const LEVEL: DirLevel = { entries: [{ name: 'src', type: 'directory' }], truncated: false }

function mount() {
  const instance = createFilesStore().create()
  const script = scriptedList()
  const face = filesFace(script.list, script.watch)(SESSION, instance.actions)
  const controller = new AbortController()
  onTestFinished(async () => {
    controller.abort()
    await script.dispose()
  })
  return { ...script, face, controller, instance, actions: instance.actions, snapshot: () => instance.getSnapshot().byTab[TAB] }
}

describe('filesFace', () => {
  it('shares one face across body and title registrations using the same store actions', () => {
    const script = scriptedList()
    const factory = filesFace(script.list, script.watch)
    const instance = createFilesStore().create()
    expect(factory(SESSION, instance.actions)).toBe(factory(SESSION, instance.actions))
    expect(factory(SESSION, createFilesStore().create().actions)).not.toBe(factory(SESSION, instance.actions))
  })

  it('prepares only the root once without a watch, then adopts its cached tree without resetting view state', async () => {
    const h = mount()
    const preparation = new AbortController()
    h.face.prepare(TAB, ROOT, h.controller.signal, preparation.signal, 'folder')
    h.face.prepare(TAB, ROOT, h.controller.signal, preparation.signal, 'folder')
    expect(h.outstanding()).toEqual([ROOT])
    expect(h.watches.opened).toEqual([])
    await h.settle({ ok: true, value: LEVEL })
    h.face.prepare(TAB, ROOT, h.controller.signal, preparation.signal, 'folder')
    expect(h.list).toHaveBeenCalledTimes(1)
    h.actions.scrolled(TAB, 120)
    h.actions.toggled(TAB, `${ROOT}/src`)
    preparation.abort()
    h.face.start(TAB, ROOT, h.controller.signal, 'folder')
    h.face.start(TAB, ROOT, h.controller.signal, 'folder')
    expect(h.snapshot()).toMatchObject({ levels: { [ROOT]: { kind: 'ready', level: LEVEL } }, expanded: [ROOT, `${ROOT}/src`], scrollTop: 120 })
    expect(h.watches.opened).toHaveLength(1)
    await h.watches.ready(ROOT)
    expect(h.snapshot()?.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL, refreshing: true })
    await h.settle({ ok: true, value: LEVEL })
  })

  it('leaves an already observed root to its existing reader', async () => {
    const h = mount()
    h.face.start(TAB, ROOT, h.controller.signal)
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal)
    expect(h.list).not.toHaveBeenCalled()
    await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal)
    expect(h.list).toHaveBeenCalledTimes(1)
  })

  it('cancels old root preparation and ignores its late settlement after a folder scope changes', async () => {
    const h = mount()
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal, 'private')
    const previous = await h.waitForList(0)
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal, 'folder')
    expect(previous.signal.aborted).toBe(true)
    const current: DirLevel = { entries: [{ name: 'current.txt', type: 'file' }], truncated: false }
    await h.settleLatest({ ok: true, value: current })
    await h.settle({ ok: true, value: LEVEL })
    expect(h.snapshot()).toMatchObject({ scope: 'folder', levels: { [ROOT]: { kind: 'ready', level: current } } })
    expect(h.watches.opened).toEqual([])
  })

  it('retires a replaced root and lets only its new tab lifetime forget the adopted bucket', async () => {
    const h = mount()
    const next = new AbortController()
    onTestFinished(() => { next.abort() })
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal)
    const previous = await h.waitForList(0)
    const replacement = '/work/replacement'
    h.face.prepare(TAB, replacement, next.signal, new AbortController().signal)
    expect(previous.signal.aborted).toBe(true)
    h.controller.abort()
    expect(h.snapshot()?.root).toBe(replacement)
    const level: DirLevel = { entries: [{ name: 'replacement.txt', type: 'file' }], truncated: false }
    await h.settleLatest({ ok: true, value: level })
    await h.settle({ ok: true, value: LEVEL })
    expect(h.snapshot()?.levels).toEqual({ [replacement]: { kind: 'ready', level } })
    next.abort()
    expect(h.snapshot()).toBeUndefined()
  })

  it('keeps an observed root with its watch reader when preparation notices a moved folder', async () => {
    const h = mount()
    h.face.start(TAB, ROOT, h.controller.signal, 'private')
    const previous = await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal, 'folder')
    expect(previous.signal.aborted).toBe(true)
    expect(h.list).toHaveBeenCalledTimes(1)
    await h.watches.ready(ROOT, 1)
    await h.settle({ ok: true, value: LEVEL })
    expect(h.list).toHaveBeenCalledTimes(2)
    expect(h.snapshot()?.scope).toBe('folder')
  })

  it('prepares a restored tab occurrence without inheriting the previous occurrence watch', async () => {
    const h = mount()
    const replacement = new AbortController()
    onTestFinished(() => { replacement.abort() })
    h.face.start(TAB, ROOT, h.controller.signal)
    const previous = await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    h.face.prepare(TAB, ROOT, replacement.signal, new AbortController().signal)
    expect(previous.signal.aborted).toBe(true)
    expect(h.watches.opened).toHaveLength(1)
    expect(h.outstanding()).toEqual([ROOT])
    await h.settle({ ok: true, value: LEVEL })
    h.controller.abort()
    expect(h.snapshot()?.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL })
  })

  it('keeps the tab bucket after preparation cancellation and allows a later foreground attempt', async () => {
    const h = mount()
    const preparation = new AbortController()
    h.face.prepare(TAB, ROOT, h.controller.signal, preparation.signal)
    const previous = await h.waitForList(0)
    preparation.abort()
    expect(previous.signal.aborted).toBe(true)
    await h.settle({ ok: true, value: LEVEL })
    expect(h.snapshot()?.levels[ROOT]).toEqual({ kind: 'loading' })
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal)
    await h.settle({ ok: true, value: LEVEL })
    expect(h.snapshot()?.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL })
    h.controller.abort()
    expect(h.snapshot()).toBeUndefined()
  })

  it('makes no preparation request for an ended foreground or tab lifetime', () => {
    const h = mount()
    const preparation = new AbortController()
    preparation.abort()
    h.face.prepare(TAB, ROOT, h.controller.signal, preparation.signal)
    h.controller.abort()
    h.face.prepare(TAB, ROOT, h.controller.signal, new AbortController().signal)
    expect(h.list).not.toHaveBeenCalled()
    expect(h.snapshot()).toBeUndefined()
  })

  it('retains expanded shared directories across title changes and resolves nested virtual addresses from the tree root', async () => {
    const h = mount()
    const directory = '.folder-files/.conversation-files/old'
    const child = `${ROOT}/${directory}`
    const nested = `${child}/nested`
    h.face.start(TAB, ROOT, h.controller.signal)
    await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: { entries: [{ name: 'First title', type: 'directory', path: directory }], truncated: false } })
    h.face.toggle(TAB, ROOT, child, h.snapshot()!.expanded, h.controller.signal)
    const childStream = await h.watches.ready(child)
    await h.settle({ ok: true, value: { entries: [{ name: 'nested', type: 'directory', path: `${directory}/nested` }], truncated: false } })
    h.face.toggle(TAB, child, nested, h.snapshot()!.expanded, h.controller.signal)
    await h.watches.ready(nested)
    await h.settle({ ok: true, value: { entries: [], truncated: false } })
    h.face.refresh(TAB)
    await h.waitForList(3)
    await h.settle({ ok: true, value: { entries: [{ name: 'Changed title', type: 'directory', path: directory }], truncated: false } })
    await h.waitForList(4)
    expect(childStream.signal.aborted).toBe(false)
    expect(h.snapshot()?.expanded).toEqual([ROOT, child, nested])
    await h.settle({ ok: true, value: { entries: [{ name: 'nested', type: 'directory', path: `${directory}/nested` }], truncated: false } })
    await h.waitForList(5)
    await h.settle({ ok: true, value: { entries: [], truncated: false } })
    expect(h.watches.opened.map(stream => stream.path)).toEqual([ROOT, child, nested])
  })

  it('ends old folder watches and rejects an uncancelled late manual read after rebinding its Files scope', async () => {
    const h = mount()
    h.face.start(TAB, ROOT, h.controller.signal, 'private')
    const previous = await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    h.face.load(TAB, ROOT, h.controller.signal)
    h.face.setAutoRefresh(TAB, false)
    h.actions.scrolled(TAB, 120)
    h.face.setScope(TAB, 'folder', false)
    expect(previous.signal.aborted).toBe(true)
    expect(h.snapshot()).toMatchObject({ root: ROOT, scope: 'folder', levels: {}, expanded: [ROOT], scrollTop: 120, autoRefresh: false, sort: { key: 'name', direction: 'asc' } })
    const current = await h.watches.ready(ROOT, 1)
    const shared: DirLevel = { entries: [{ name: 'shared.txt', type: 'file', path: '.folder-files/shared.txt' }], truncated: false }
    await h.settleLatest({ ok: true, value: shared })
    await h.settle({ ok: true, value: LEVEL })
    expect(h.snapshot()?.levels[ROOT]).toEqual({ kind: 'ready', level: shared })
    expect(current.signal.aborted).toBe(false)
    h.controller.abort()
    await Promise.all([current.released.promise, previous.released.promise])
    expect(h.snapshot()).toBeUndefined()
  })

  it.each(['/', 'C:/', 'C:\\', '/work/app/'])('expands a child of the exact root key %s', async (root) => {
    const h = mount()
    const child = childPath(root, 'src')
    h.face.start(TAB, root, h.controller.signal)
    await h.watches.ready(root)
    await h.settle({ ok: true, value: LEVEL })
    h.face.toggle(TAB, root, child, [root], h.controller.signal)
    const stream = await h.watches.ready(child)
    expect(h.snapshot()?.expanded).toEqual([root, child])
    expect(h.list).toHaveBeenLastCalledWith(SESSION, child, stream.signal)
    await h.settle({ ok: true, value: { entries: [], truncated: false } })
  })

  it('subscribes to the root before listing it and waits for ready', async () => {
    const { face, list, watches, settle, snapshot, controller } = mount()
    face.start(TAB, ROOT, controller.signal)
    const stream = await watches.forPath(ROOT)
    expect(stream.sessionId).toBe(SESSION)
    expect(stream.signal.aborted).toBe(false)
    expect(list).not.toHaveBeenCalled()
    expect(snapshot()).toEqual({ root: ROOT, expanded: [ROOT], levels: {}, scrollTop: 0, autoRefresh: true, sort: { key: 'name', direction: 'asc' } })
    await stream.deliver('ready')
    expect(list).toHaveBeenCalledWith(SESSION, ROOT, stream.signal)
    expect(snapshot()!.levels[ROOT]).toEqual({ kind: 'loading' })
    await settle({ ok: true, value: LEVEL })
    expect(snapshot()!.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL })
  })

  it('records a failed listing under its level', async () => {
    const { face, watches, settle, snapshot, controller } = mount()
    face.start(TAB, ROOT, controller.signal)
    await watches.ready(ROOT)
    const error = new RemoteError('workspace-file/not-directory', 'not a directory', { path: ROOT, kind: 'file' })
    await settle({ ok: false, error })
    expect(snapshot()!.levels[ROOT]).toEqual({ kind: 'failed', failure: error })
  })

  it('subscribes on expansion, releases on collapse, and rereads a reopened directory after ready', async () => {
    const { face, list, watches, settle, snapshot, controller } = mount()
    const { signal } = controller
    const child = `${ROOT}/src`
    face.start(TAB, ROOT, signal)
    const rootStream = await watches.ready(ROOT)
    await settle({ ok: true, value: LEVEL })
    face.toggle(TAB, ROOT, child, [ROOT], signal)
    expect(snapshot()!.expanded).toEqual([ROOT, child])
    expect(list).toHaveBeenCalledTimes(1)
    const childStream = await watches.ready(child)
    expect(list).toHaveBeenLastCalledWith(SESSION, child, childStream.signal)
    await settle({ ok: true, value: LEVEL })
    face.toggle(TAB, ROOT, child, [ROOT, child], signal)
    expect(childStream.signal.aborted).toBe(true)
    await childStream.released.promise
    expect(rootStream.signal.aborted).toBe(false)
    expect(snapshot()!.expanded).toEqual([ROOT])
    expect(list).toHaveBeenCalledTimes(2)
    face.toggle(TAB, ROOT, child, [ROOT], signal)
    expect(snapshot()!.levels[child]).toEqual({ kind: 'ready', level: LEVEL })
    expect(list).toHaveBeenCalledTimes(2)
    const reopened = await watches.ready(child, 1)
    expect(reopened.signal).not.toBe(childStream.signal)
    expect(reopened.signal.aborted).toBe(false)
    expect(list).toHaveBeenLastCalledWith(SESSION, child, reopened.signal)
    const current: DirLevel = { entries: [{ name: 'new.ts', type: 'file' }], truncated: false }
    await settle({ ok: true, value: current })
    expect(snapshot()!.levels[child]).toEqual({ kind: 'ready', level: current })
  })

  it.each([false, true])('keeps deep expansion intent while restoring an ancestor (reopen: %s)', async (reopen) => {
    const h = mount()
    const refresh = vi.spyOn(DirectoryNode.prototype, 'refresh')
    onTestFinished(() => { refresh.mockRestore() })
    const src = `${ROOT}/src`
    const components = `${src}/components`
    const nested = `${components}/nested`
    const srcLevel: DirLevel = { entries: [{ name: 'components', type: 'directory' }], truncated: false }
    const componentsLevel: DirLevel = { entries: [{ name: 'nested', type: 'directory' }], truncated: false }
    const empty: DirLevel = { entries: [], truncated: false }
    const toggle = (parent: string, path: string): void => {
      h.face.toggle(TAB, parent, path, h.snapshot()!.expanded, h.controller.signal)
    }
    h.face.start(TAB, ROOT, h.controller.signal)
    await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    for (const [parent, path, level] of [[ROOT, src, srcLevel], [src, components, componentsLevel], [components, nested, empty]] as const) {
      toggle(parent, path)
      await h.watches.ready(path)
      await h.settle({ ok: true, value: level })
    }
    toggle(ROOT, src)
    await Promise.all(h.watches.opened.slice(1).map(stream => stream.released.promise))
    toggle(ROOT, src)
    await h.watches.ready(src, 1)
    expect(h.outstanding()).toEqual([src])
    expect(h.watches.opened.filter(stream => !stream.signal.aborted).map(stream => stream.path)).toEqual([ROOT, src])

    toggle(components, nested)
    expect(h.snapshot()!.expanded).not.toContain(nested)
    if (reopen) {
      toggle(components, nested)
      expect(h.snapshot()!.expanded).toContain(nested)
    }
    await h.settle({ ok: true, value: srcLevel })
    await h.watches.ready(components, 1)
    const reading = refresh.mock.results.at(-1)
    if (reading?.type !== 'return') throw new Error('Expected the restored directory to start listing')
    await h.settle({ ok: true, value: componentsLevel })
    await reading.value
    expect(h.watches.opened.filter(stream => stream.path === nested)).toHaveLength(reopen ? 2 : 1)
    if (reopen) {
      await h.watches.ready(nested, 1)
      await h.settle({ ok: true, value: empty })
    }
  })

  it('abort forgets the bucket and a late settlement writes nothing', async () => {
    const { face, watches, settle, snapshot, controller } = mount()
    face.start(TAB, ROOT, controller.signal)
    const stream = await watches.ready(ROOT)
    controller.abort()
    expect(stream.signal.aborted).toBe(true)
    expect(snapshot()).toBeUndefined()
    await settle({ ok: true, value: LEVEL })
    await stream.released.promise
    expect(snapshot()).toBeUndefined()
  })

  it('abort before ready closes the subscription without starting a listing', async () => {
    const { face, list, watches, snapshot, controller } = mount()
    face.start(TAB, ROOT, controller.signal)
    const stream = await watches.forPath(ROOT)
    controller.abort()
    await stream.released.promise
    expect(stream.signal.aborted).toBe(true)
    expect(list).not.toHaveBeenCalled()
    expect(snapshot()).toBeUndefined()
  })

  it('makes no request for a record that already ended', () => {
    const { face, list, controller } = mount()
    controller.abort()
    face.load(TAB, ROOT, controller.signal)
    expect(list).not.toHaveBeenCalled()
  })

  it('ignores expansion after cancellation or when its parent is not active', async () => {
    const h = mount()
    h.face.toggle(TAB, ROOT, `${ROOT}/src`, [ROOT], h.controller.signal)
    expect(h.snapshot()).toBeUndefined()
    h.face.start(TAB, ROOT, h.controller.signal)
    const stream = await h.watches.ready(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    const before = h.snapshot()
    h.face.toggle(TAB, `${ROOT}/src`, `${ROOT}/src/nested`, [ROOT], h.controller.signal)
    expect(h.snapshot()).toBe(before)
    expect(h.watches.opened.map(watch => watch.path)).toEqual([ROOT])
    h.controller.abort()
    await stream.released.promise
    h.face.toggle(TAB, ROOT, `${ROOT}/src`, [ROOT], h.controller.signal)
    expect(h.snapshot()).toBeUndefined()
    expect(h.list).toHaveBeenCalledTimes(1)
    expect(h.watches.opened).toHaveLength(1)
  })

  it.each([new Error('watch disconnected'), 'watch disconnected'])('records a watch failure without an Error prefix: %s', async (failure) => {
    const h = mount()
    const reported = Promise.withResolvers<undefined>()
    const unsubscribe = h.instance.subscribe(() => {
      const level = h.snapshot()?.levels[ROOT]
      if (level?.kind === 'ready' && level.failure !== undefined) reported.resolve(undefined)
    })
    onTestFinished(unsubscribe)
    h.face.start(TAB, ROOT, h.controller.signal)
    const stream = await h.watches.forPath(ROOT)
    stream.fail(failure)
    expect((await h.waitForList(0)).path).toBe(ROOT)
    await h.settle({ ok: true, value: LEVEL })
    await reported.promise
    expect(h.snapshot()!.levels[ROOT]).toMatchObject({
      kind: 'ready', level: LEVEL,
      failure: { code: 'gateway/internal', message: 'watch disconnected' },
    })
    await stream.released.promise
  })

  it('does not publish a watch failure when the tab closes during its fallback list', async () => {
    const close = vi.spyOn(DirectoryNode.prototype, 'close')
    onTestFinished(() => { close.mockRestore() })
    const h = mount()
    h.face.start(TAB, ROOT, h.controller.signal)
    const stream = await h.watches.forPath(ROOT)
    stream.fail(new Error('watch disconnected'))
    await h.waitForList(0)
    h.controller.abort()
    const closing = close.mock.results[0]
    if (closing?.type !== 'return') throw new Error('expected the tab to close its directory tree')
    await h.settle({ ok: true, value: LEVEL })
    await expect(closing.value).resolves.toBeUndefined()
    expect(h.snapshot()).toBeUndefined()
    expect(h.watches.opened).toHaveLength(1)
  })

  it('lets the latest listing of a level win, whichever settles first', async () => {
    const { face, list, watches, settle, settleLatest, snapshot, outstanding, controller } = mount()
    const { signal } = controller
    const older: DirLevel = { entries: [{ name: 'old.txt', type: 'file' }], truncated: false }
    face.start(TAB, ROOT, signal)
    await watches.ready(ROOT)
    face.load(TAB, ROOT, signal)
    expect(list).toHaveBeenCalledTimes(2)
    expect(outstanding()).toEqual([ROOT, ROOT])
    await settleLatest({ ok: true, value: LEVEL })
    expect(snapshot()!.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL })
    await settle({ ok: true, value: older })
    expect(snapshot()!.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL })
    face.load(TAB, ROOT, signal)
    face.load(TAB, ROOT, signal)
    await settleLatest({ ok: true, value: LEVEL })
    await settle({ ok: false, error: new RemoteError('workspace-file/not-found', 'gone', { path: ROOT }) })
    expect(snapshot()!.levels[ROOT]).toEqual({ kind: 'ready', level: LEVEL })
  })

  it('manually refreshes expanded nodes while preserving cached levels, scroll, and the automatic setting', async () => {
    const { face, watches, settle, waitForList, snapshot, controller, actions } = mount()
    const child = `${ROOT}/src`
    const collapsed = `${ROOT}/docs`
    face.start(TAB, ROOT, controller.signal)
    await watches.ready(ROOT)
    await settle({ ok: true, value: LEVEL })
    face.toggle(TAB, ROOT, child, snapshot()!.expanded, controller.signal)
    await watches.ready(child)
    await settle({ ok: true, value: LEVEL })
    await new Promise<void>(resolve => { setTimeout(resolve, 0) })
    actions.loaded(TAB, collapsed, LEVEL)
    actions.scrolled(TAB, 120)
    face.setAutoRefresh(TAB, false)
    const cached = snapshot()!

    face.refresh(TAB)
    expect((await waitForList(2)).path).toBe(ROOT)
    expect(snapshot()!.levels).toEqual({ ...cached.levels,
      [ROOT]: { ...cached.levels[ROOT], refreshing: true }, [child]: { ...cached.levels[child], refreshing: true } })
    await settle({ ok: true, value: LEVEL })
    expect((await waitForList(3)).path).toBe(child)
    expect(snapshot()!.levels[child]).toEqual({ ...cached.levels[child], refreshing: true })
    await settle({ ok: true, value: { entries: [], truncated: false } })
    expect(snapshot()!.levels[collapsed]).toEqual(cached.levels[collapsed])
    expect(snapshot()).toMatchObject({ expanded: [ROOT, child], scrollTop: 120, autoRefresh: false, sort: { key: 'name', direction: 'asc' } })
    expect(watches.opened.map(stream => stream.path)).toEqual([ROOT, child])
    expect(watches.opened.every(stream => !stream.signal.aborted)).toBe(true)
  })
})

describe('createList', () => {
  it('passes the session, the absolute path, and the signal through, and keeps entries and truncation', async () => {
    const listing: WorkspaceDirectoryListing = {
      path: 'src',
      entries: [{ name: 'a.ts', type: 'file', size: 3 }],
      truncated: true,
    }
    const list = vi.fn<WorkspaceFilesListRemote['workspaceFiles']['list']>()
      .mockResolvedValue({ ok: true, value: listing })
    const signal = new AbortController().signal
    const result = await createList({ workspaceFiles: { list } })(SESSION, `${ROOT}/src`, signal)
    expect(list).toHaveBeenCalledWith(SESSION, `${ROOT}/src`, signal)
    expect(result).toEqual({ ok: true, value: { entries: listing.entries, truncated: true } })
  })

  it('returns a failure as the endpoint reported it', async () => {
    const error = new RemoteError('workspace-file/not-directory', 'file', { path: 'x', kind: 'file' })
    const list = vi.fn<WorkspaceFilesListRemote['workspaceFiles']['list']>()
      .mockResolvedValue({ ok: false, error })
    const result = await createList({ workspaceFiles: { list } })(SESSION, `${ROOT}/x`, new AbortController().signal)
    expect(result).toEqual({ ok: false, error })
  })
})

describe('childPath', () => {
  it('joins with one slash whatever the parent ends in', () => {
    expect(childPath('/work/app', 'src')).toBe('/work/app/src')
    expect(childPath('/work/app/', 'src')).toBe('/work/app/src')
    expect(childPath('/', 'etc')).toBe('/etc')
    expect(childPath('C:\\work\\', 'src')).toBe('C:\\work/src')
  })
})

describe('filesFace retention across Session store instances', () => {
  it('seeds a returning tab with its retained tree and automatic setting, and starts fresh at another root', async () => {
    const script = scriptedList()
    const bind = filesFace(script.list, script.watch)
    const controller = new AbortController()
    onTestFinished(async () => {
      controller.abort()
      await script.dispose()
    })
    const first = createFilesStore().create()
    const firstFace = bind(SESSION, first.actions)
    firstFace.start(TAB, ROOT, controller.signal)
    const firstStream = await script.watches.ready(ROOT)
    await script.settle({ ok: true, value: LEVEL })
    firstFace.setAutoRefresh(TAB, false)
    firstFace.retain(TAB, { ...first.getSnapshot().byTab[TAB]!, scrollTop: 40 })

    const second = createFilesStore().create()
    bind(SESSION, second.actions).start(TAB, ROOT, controller.signal)
    expect(firstStream.signal.aborted).toBe(true)
    // Only the current binding's cleanup forgets the tab when it closes.
    const forgetFirst = vi.spyOn(first.actions, 'forget')
    expect(second.getSnapshot().byTab[TAB]).toMatchObject({
      root: ROOT, expanded: [ROOT], levels: { [ROOT]: { kind: 'ready', level: LEVEL } }, scrollTop: 40, autoRefresh: false,
    })
    const secondStream = await script.watches.ready(ROOT, 1)
    await script.settle({ ok: true, value: LEVEL })
    await secondStream.deliver('change')
    expect(script.list).toHaveBeenCalledTimes(2)

    const third = createFilesStore().create()
    const thirdFace = bind(SESSION, third.actions)
    thirdFace.retain(TAB, { ...second.getSnapshot().byTab[TAB]!, scrollTop: 40 })
    thirdFace.start(TAB, '/work/other', controller.signal)
    expect(third.getSnapshot().byTab[TAB]).toMatchObject({ root: '/work/other', expanded: ['/work/other'], levels: {}, scrollTop: 0, autoRefresh: true })
    controller.abort()
    expect(third.getSnapshot().byTab[TAB]).toBeUndefined()
    expect(second.getSnapshot().byTab[TAB]).toBeDefined()
    expect(forgetFirst).not.toHaveBeenCalled()
  })

  it('ignores a tree retained by a binding that a later binding replaced', () => {
    const script = scriptedList()
    const bind = filesFace(script.list, script.watch)
    const controller = new AbortController()
    onTestFinished(async () => {
      controller.abort()
      await script.dispose()
    })
    const first = createFilesStore().create()
    const firstFace = bind(SESSION, first.actions)
    firstFace.start(TAB, ROOT, controller.signal)
    const second = createFilesStore().create()
    const secondFace = bind(SESSION, second.actions)
    secondFace.start(TAB, ROOT, controller.signal)
    secondFace.retain(TAB, { ...second.getSnapshot().byTab[TAB]!, scrollTop: 30 })
    firstFace.retain(TAB, { ...first.getSnapshot().byTab[TAB]!, scrollTop: 90 })
    const third = createFilesStore().create()
    bind(SESSION, third.actions).start(TAB, ROOT, controller.signal)
    expect(third.getSnapshot().byTab[TAB]?.scrollTop).toBe(30)
  })

  it('does not restore a tree retained under another embedded folder scope', () => {
    const script = scriptedList()
    const bind = filesFace(script.list, script.watch)
    const controller = new AbortController()
    onTestFinished(async () => {
      controller.abort()
      await script.dispose()
    })
    const first = createFilesStore().create()
    const firstFace = bind(SESSION, first.actions)
    firstFace.start(TAB, ROOT, controller.signal, 'folder-a')
    firstFace.retain(TAB, { ...first.getSnapshot().byTab[TAB]!, scrollTop: 30 })
    const second = createFilesStore().create()
    bind(SESSION, second.actions).start(TAB, ROOT, controller.signal, 'folder-b')
    expect(second.getSnapshot().byTab[TAB]).toMatchObject({ scope: 'folder-b', scrollTop: 0 })
  })

  it('forgets a closed tab, so a later record with its id starts fresh', () => {
    const script = scriptedList()
    const bind = filesFace(script.list, script.watch)
    onTestFinished(() => script.dispose())
    const closed = new AbortController()
    const first = createFilesStore().create()
    const firstFace = bind(SESSION, first.actions)
    firstFace.start(TAB, ROOT, closed.signal)
    const tree = { ...first.getSnapshot().byTab[TAB]!, scrollTop: 40 }
    firstFace.retain(TAB, tree)
    closed.abort()
    // A retain after the record ended has no tab to attach to.
    firstFace.retain(TAB, tree)
    const reopened = new AbortController()
    onTestFinished(() => { reopened.abort() })
    const second = createFilesStore().create()
    bind(SESSION, second.actions).start(TAB, ROOT, reopened.signal)
    expect(second.getSnapshot().byTab[TAB]?.scrollTop).toBe(0)
  })
})
