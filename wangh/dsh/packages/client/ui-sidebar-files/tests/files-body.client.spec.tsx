import { DEFAULT_FILE_TREE_SORT, orderEntries } from '../src/client/file-tree-sort.ts'
import { en } from '../src/client/locales.ts'
import { installWorkspaceLabels } from '../src/client/workspace-labels.ts'
import type { WorkspaceOperations } from '../src/client/workspace-ops.ts'
import type { WorkspaceEdit } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { SnapshotSelectorHook } from '@deepseek-ai/dsh-client-store'
import { SessionInputShell } from '@deepseek-ai/dsh-client-ui-conversation/src/client/input/facade.ts'
import { insertWorkspaceReference } from '../src/client/reference.ts'
// @vitest-environment jsdom
/** File-tree presentation over controlled directory watches and deferred listings. */
import { beforeEach, afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { act, cleanup, fireEvent, waitFor, within } from '@testing-library/react'
import { useSyncExternalStore } from 'react'
import { Context } from '@deepseek-ai/cordis'
import { makeTranslate, RemoteError } from '@deepseek-ai/dsh-client-test-runtime'
import type { RemoteFailure } from '@deepseek-ai/dsh-api-remotes/client'
import { fileAddressFor } from '@deepseek-ai/dsh-util-workspace-path'
import { failureLine } from '../src/client/workspace-tree.ts'
import type { PaneId, TabId } from '@deepseek-ai/dsh-client-ui-dockkit/client'
import type { DirLevel } from '../src/client/store.ts'
import { zh } from '../src/client/locales.ts'
import { mountBody, PANE, ROOT, SESSION, TAB } from './mount.client.tsx'
import { answer, searchesSettled } from './search-fixture.client.ts'
import { mountBody as mountPage } from './navigator-mount.client.tsx'

const ROOT_LEVEL: DirLevel = {
  entries: [
    { name: 'README.md', type: 'file', size: 12 },
    { name: 'src', type: 'directory' },
    { name: '.env', type: 'file', size: 2 },
    { name: 'pipe', type: 'other' },
  ],
  truncated: false,
}

/** The page tab's own content address, as the tab record carries it. */
const PAGE = 'sidebar://files'
const SRC_LEVEL: DirLevel = { entries: [{ name: 'a.ts', type: 'file', size: 1 }], truncated: false }
const WITH_OTHER: DirLevel = { entries: [...ROOT_LEVEL.entries, { name: 'other', type: 'directory' }], truncated: false }
const WITH_DEEP: DirLevel = { entries: [...SRC_LEVEL.entries, { name: 'deep', type: 'directory' }], truncated: false }
const WITH_HIDDEN: DirLevel = { entries: [...ROOT_LEVEL.entries, { name: '.agents', type: 'directory' }], truncated: false }

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener() {}, removeEventListener() {} }))
  Element.prototype.scrollIntoView = vi.fn()
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
})

function fileManagement(change = vi.fn(), restore = vi.fn()): WorkspaceOperations {
  return { compare: vi.fn(), binding: async () => ({ root: ROOT, uploadEnabled: true }),
    createFile: vi.fn(), mkdir: vi.fn(), change, restore, upload: vi.fn(), downloadEntries: vi.fn() }
}

/** Row labels in document order. */
function names(root: HTMLElement): string[] {
  return [...root.querySelectorAll('[data-files-entry]')].map(li => li.getAttribute('data-files-path')!)
}

describe('FilesBody', () => {
  it.each(['create', 'mkdir'] as const)('creates through the empty workspace menu: %s', async action => {
    const management = fileManagement()
    const { view, script } = mountBody(ROOT, undefined, { management })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [] } }))
    fireEvent.contextMenu(view.container.querySelector('[data-files-body]')!, { clientX: 15, clientY: 20 })
    const label = zh[action === 'create' ? 'file.newFile' : 'file.newFolder']
    await waitFor(() => expect((view.getByRole('menuitem', { name: label }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(view.getByRole('menuitem', { name: label }))
    fireEvent.change(view.getByRole('textbox', { name: zh['file.name'] }), { target: { value: 'new-entry' } })
    fireEvent.click(view.getByRole('button', { name: zh['file.confirm'] }))
    await waitFor(() => expect(action === 'create' ? management.createFile : management.mkdir)
      .toHaveBeenCalledWith(ROOT, 'new-entry', expect.any(AbortSignal)))
  })
  it('shows the actual drop destination only inside Files and uploads into the hovered folder', async () => {
    const management = fileManagement()
    const { view, script } = mountBody(ROOT, undefined, { management })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [{ name: 'papers', type: 'directory' }] } }))
    const region = view.container.querySelector('[data-files-root]')!
    const folder = view.getByRole('button', { name: 'papers' })
    const dataTransfer = { types: ['Files'], files: [new File(['test'], 'synthetic.txt')], items: [], dropEffect: 'none' }
    fireEvent.dragEnter(folder, { dataTransfer })
    expect(folder.closest('li')?.hasAttribute('data-files-drop-target')).toBe(true)
    expect(view.getByRole('status').textContent).toBe(zh['file.dropHere'].replace('{name}', 'papers'))
    fireEvent.dragOver(document.body, { dataTransfer })
    expect(folder.closest('li')?.hasAttribute('data-files-drop-target')).toBe(false)
    expect(view.queryByText(zh['file.dropHere'].replace('{name}', 'papers'))).toBeNull()
    fireEvent.dragOver(region, { dataTransfer })
    expect(view.getByRole('status').textContent).toContain(ROOT)
    fireEvent.dragOver(folder, { dataTransfer })
    expect(dataTransfer.dropEffect).toBe('copy')
    fireEvent.drop(folder, { dataTransfer })
    await waitFor(() => { expect(management.upload).toHaveBeenCalledWith(`${ROOT}/papers`, dataTransfer.files[0], expect.any(AbortSignal), expect.any(Function), 'synthetic.txt') })
    expect(view.queryByText(zh['file.dropHere'].replace('{name}', 'papers'))).toBeNull()
  })

  it('sorts loaded rows locally in either direction and preserves the order after remount and refresh', async () => {
    const { view, script, remount } = mountBody()
    await act(() => script.watches.ready(ROOT))
    const level: DirLevel = { truncated: false, entries: [
      { name: 'a.md', type: 'file', modified: 100 }, { name: 'b.md', type: 'file', modified: 200 },
      { name: 'unknown.md', type: 'file' }, { name: 'folder', type: 'directory' },
    ] }
    await act(() => script.settle({ ok: true, value: level }))
    const expected = (files: string[]) => [`${ROOT}/folder`, ...files.map(file => `${ROOT}/${file}`)]
    const calls = script.list.mock.calls.length
    fireEvent.click(view.getByRole('button', { name: zh['file.name'] }))
    expect(names(view.container)).toEqual(expected(['unknown.md', 'b.md', 'a.md']))
    fireEvent.click(view.getByRole('button', { name: zh['file.time'] }))
    expect(names(view.container)).toEqual(expected(['b.md', 'a.md', 'unknown.md']))
    fireEvent.click(view.getByRole('button', { name: zh['file.time'] }))
    expect(names(view.container)).toEqual(expected(['a.md', 'b.md', 'unknown.md']))
    expect(script.list).toHaveBeenCalledTimes(calls)
    view.unmount()
    const back = remount()
    expect(names(back.container)).toEqual(expected(['a.md', 'b.md', 'unknown.md']))
    expect(back.getByRole('button', { name: zh['file.time'] }).getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(back.getByRole('button', { name: zh.reload }))
    await act(() => script.settle({ ok: true, value: { ...level, entries: [
      ...level.entries, { name: 'new.md', type: 'file', uploaded_at: 300 },
    ] } }))
    expect(names(back.container)).toEqual(expected(['a.md', 'b.md', 'new.md', 'unknown.md']))
  })

  it('keeps empty-directory uploads available and applies a chosen sort when files arrive', async () => {
    const { view, script, instance } = mountBody(ROOT, undefined, { management: fileManagement() })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [] } }))
    expect(view.getByText(zh.empty)).toBeTruthy()
    expect(view.queryByRole('toolbar', { name: zh['file.selection'] })).toBeNull()
    expect(view.getByRole('button', { name: zh['file.actions'] })).toBeTruthy()
    fireEvent.click(view.getByRole('button', { name: zh['file.time'] }))
    act(() => instance.actions.loaded(PANE, ROOT, { truncated: false, entries: [
      { name: 'old.md', type: 'file', modified: 100 }, { name: 'new.md', type: 'file', modified: 200 },
    ] }))
    expect(view.queryByText(zh.empty)).toBeNull()
    expect(names(view.container)).toEqual([`${ROOT}/new.md`, `${ROOT}/old.md`])
    expect(view.getByRole('toolbar', { name: zh['file.selection'] })).toBeTruthy()
  })

  it('uses the sorted nested visual order for Shift selection without reopening directories', async () => {
    const { view, script, instance } = mountBody(ROOT, undefined, { management: fileManagement() })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [
      { name: 'folder', type: 'directory' }, { name: 'old.md', type: 'file', modified: 100 },
      { name: 'new.md', type: 'file', modified: 300 }, { name: 'middle.md', type: 'file', modified: 200 },
    ] } }))
    act(() => {
      instance.actions.loaded(PANE, `${ROOT}/folder`, { truncated: false, entries: [
        { name: 'older.txt', type: 'file', modified: 100 }, { name: 'newer.txt', type: 'file', modified: 200 },
      ] })
      instance.actions.toggled(PANE, `${ROOT}/folder`)
    })
    const calls = script.list.mock.calls.length
    fireEvent.click(view.getByRole('button', { name: zh['file.time'] }))
    expect(names(view.container)).toEqual(['folder', 'folder/newer.txt', 'folder/older.txt', 'new.md', 'middle.md', 'old.md'].map(path => `${ROOT}/${path}`))
    fireEvent.click(view.getByRole('button', { name: 'new.md' }), { ctrlKey: true })
    fireEvent.click(view.getByRole('button', { name: 'middle.md' }), { shiftKey: true })
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: middle.md` }) as HTMLInputElement).checked).toBe(true)
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: old.md` }) as HTMLInputElement).checked).toBe(false)
    expect(script.list).toHaveBeenCalledTimes(calls)
  })

  it.each([zh, en])('shows compact file dates with full localized timestamps on hover', async (dictionary) => {
    const { view, script, tabActions } = mountBody(ROOT, undefined, { t: makeTranslate(dictionary) })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [
      { name: 'uploaded.md', type: 'file', uploaded_at: 1_700_000_000, modified: 1_700_100_000 },
      { name: 'generated.md', type: 'file', modified: 1_700_100_000 },
      { name: 'legacy.md', type: 'file' },
      { name: 'invalid.md', type: 'file', modified: NaN },
    ] } }))
    const times = [...view.container.querySelectorAll('time')]
    expect(times).toHaveLength(2)
    const uploadedTime = times.find(time => time.dateTime === '2023-11-14T22:13:20.000Z')!
    const modifiedTime = times.find(time => time.dateTime === '2023-11-16T02:00:00.000Z')!
    const compact = new Intl.DateTimeFormat(dictionary['file.timeLocale'], {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
    })
    expect(uploadedTime.textContent).toBe(compact.format(new Date(uploadedTime.dateTime)))
    expect(modifiedTime.textContent).toBe(compact.format(new Date(modifiedTime.dateTime)))
    expect(uploadedTime.textContent).not.toMatch(/上传于|修改于|Uploaded|Modified|2023/)
    const uploaded = view.getByRole('button', { name: 'uploaded.md' })
    const fullTimestamp = dictionary['file.uploadedAt'].replace('{time}', new Intl.DateTimeFormat(dictionary['file.timeLocale'], {
      dateStyle: 'short', timeStyle: 'short',
    }).format(new Date(uploadedTime.dateTime)))
    expect(uploaded.getAttribute('aria-description')).toBe(fullTimestamp)
    fireEvent.pointerEnter(uploadedTime, { pointerType: 'mouse' })
    expect((await view.findByRole('tooltip')).textContent).toBe(fullTimestamp)
    fireEvent.pointerLeave(uploadedTime)
    fireEvent.click(uploaded)
    expect(tabActions.openResource).toHaveBeenCalledWith(fileAddressFor(SESSION, ROOT, `${ROOT}/uploaded.md`))
  })
  it('references the selected files and folder in order through the live composer without opening or deleting them', async () => {
    const ctx = new Context()
    const scope = ctx.extend({})
    const shell = new SessionInputShell({ actx: scope, defaultSink: vi.fn(), commandAttachments: {
      serialize: async () => [], release: () => {}, unsupportedNotice: () => '',
    } })
    ctx.provide('sessions', { binding: () => ({ ctx: scope }),
      list: { getSnapshot: () => ({ byId: { [SESSION]: { cwd: ROOT } } }) } } as never)
    ctx.provide('conversation', { input: { for: () => ({ focus: vi.fn() }) } } as never)
    scope.on('slash/input-insert-reference', req => shell.insertReference(req.reference, req.span) ? true : undefined)
    const management = fileManagement()
    try {
      shell.setDraft('question ')
      const { view, script, tabActions } = mountBody(ROOT, undefined, {
        management, inputActions: shell.actions,
        insertReference: (path, directory, span, label) => insertWorkspaceReference(ctx, SESSION, path, directory, span, label),
      })
      await act(() => script.watches.ready(ROOT))
      await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
      fireEvent.click(view.getByRole('checkbox', { name: zh['file.selectAll'] }))
      const reference = view.getByRole('button', { name: zh['file.referenceSelected'] })
      expect(fireEvent.mouseDown(reference)).toBe(false)
      fireEvent.click(reference)
      expect(shell.snapshot.draft).toBe('question @src/ @.env @README.md ')
      expect(shell.snapshot.occurrences.map(item => item.label)).toEqual(['src/', '.env', 'README.md'])
      expect(view.queryByRole('button', { name: zh['file.referenceSelected'] })).toBeNull()
      expect(view.getAllByRole('checkbox').every(input => !(input as HTMLInputElement).checked)).toBe(true)
      expect(tabActions.openResource).not.toHaveBeenCalled()
      expect(management.change).not.toHaveBeenCalled()
    } finally { shell.dispose() }
  })

  it('keeps refused and pending references selected and uses original paths', async () => {
    let revision = 0
    const insertReference = vi.fn().mockImplementationOnce(() => { revision++; return true }).mockReturnValue(false)
    const { view, script } = mountBody(ROOT, undefined, {
      management: fileManagement(), insertReference,
      inputActions: { captureInsertion: () => ({ start: revision, end: revision, draftRev: revision }) } as never,
    })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { ...ROOT_LEVEL, entries: ROOT_LEVEL.entries.map(entry =>
      entry.name === 'src' ? { ...entry, absolute_path: '/original/src' } : entry) } }))
    fireEvent.click(view.getByRole('checkbox', { name: zh['file.selectAll'] }))
    fireEvent.click(view.getByRole('button', { name: zh['file.referenceSelected'] }))
    expect(insertReference.mock.calls).toEqual([
      ['/original/src', true, { start: 0, end: 0, draftRev: 0 }, 'src'],
      [`${ROOT}/.env`, false, { start: 1, end: 1, draftRev: 1 }, '.env'],
    ])
    expect(view.getByRole('alert').textContent).toBe(zh['file.referenceUnavailable'])
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: src` }) as HTMLInputElement).checked).toBe(false)
    for (const name of ['.env', 'README.md']) {
      expect((view.getByRole('checkbox', { name: `${zh['file.select']}: ${name}` }) as HTMLInputElement).checked).toBe(true)
    }
  })

  it('preserves the selection and explains when a batch has no available composer', async () => {
    const { view, script } = mountBody(ROOT, undefined, { management: fileManagement() })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    fireEvent.click(view.getByRole('checkbox', { name: zh['file.selectAll'] }))
    fireEvent.click(view.getByRole('button', { name: zh['file.referenceSelected'] }))
    expect(view.getByRole('alert').textContent).toBe(zh['file.referenceUnavailable'])
    expect((view.getByRole('checkbox', { name: zh['file.selectAll'] }) as HTMLInputElement).checked).toBe(true)
  })

  it('selects through checkboxes and modified clicks while ordinary clicks still preview files', async () => {
    const { view, script, tabActions } = mountBody(ROOT, undefined, { management: fileManagement() })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const selectAll = view.getByRole('checkbox', { name: zh['file.selectAll'] }) as HTMLInputElement
    fireEvent.click(selectAll)
    expect(selectAll.checked).toBe(true)
    expect(view.getAllByRole('checkbox').every(input => (input as HTMLInputElement).checked)).toBe(true)
    fireEvent.click(selectAll)
    expect(selectAll.checked).toBe(false)
    expect(view.getAllByRole('checkbox').every(input => !(input as HTMLInputElement).checked)).toBe(true)
    fireEvent.click(view.getByRole('button', { name: 'README.md' }), { ctrlKey: true })
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: README.md` }) as HTMLInputElement).checked).toBe(true)
    expect(selectAll.indeterminate).toBe(true)
    fireEvent.click(view.getByRole('button', { name: '.env' }), { shiftKey: true })
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: .env` }) as HTMLInputElement).checked).toBe(true)
    expect(tabActions.openResource).not.toHaveBeenCalled()
    fireEvent.click(view.getByRole('button', { name: 'README.md' }))
    expect(tabActions.openResource).toHaveBeenCalledWith(fileAddressFor(SESSION, ROOT, `${ROOT}/README.md`))
    fireEvent.click(view.getByRole('checkbox', { name: `${zh['file.select']}: .env` }))
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: .env` }) as HTMLInputElement).checked).toBe(false)
    fireEvent.click(view.getByRole('button', { name: zh['file.clearSelection'] }))
    expect(selectAll.indeterminate).toBe(false)
    expect(view.queryByRole('button', { name: zh['file.trashSelected'] })).toBeNull()
    expect(view.getAllByRole('checkbox').every(input => !(input as HTMLInputElement).checked)).toBe(true)
  })

  it('trashes a selected directory once without confirmation, clears its selected descendants, and keeps shared rows readable', async () => {
    const change = vi.fn().mockResolvedValue('a'.repeat(32))
    const { view, script, tabActions } = mountBody(ROOT, undefined, { management: fileManagement(change) })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [
      { name: 'src', type: 'directory' }, { name: 'shared.txt', type: 'file', shared: true },
    ] } }))
    fireEvent.click(view.getByRole('button', { name: 'shared.txt' }))
    expect(tabActions.openResource).toHaveBeenCalledWith(fileAddressFor(SESSION, ROOT, `${ROOT}/shared.txt`))
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: shared.txt` }) as HTMLInputElement).disabled).toBe(true)
    fireEvent.click(view.getByRole('button', { name: 'src' }))
    await act(() => script.watches.ready(`${ROOT}/src`))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [{ name: 'a.ts', type: 'file' }] } }))
    fireEvent.click(view.getByRole('checkbox', { name: `${zh['file.select']}: src` }))
    fireEvent.click(view.getByRole('checkbox', { name: `${zh['file.select']}: a.ts` }))
    await act(async () => { fireEvent.click(view.getByRole('button', { name: zh['file.trashSelected'] })) })
    expect(view.queryByRole('dialog')).toBeNull()
    expect(change).toHaveBeenCalledOnce()
    expect(change).toHaveBeenCalledWith(`${ROOT}/src`, 'trash', '', expect.any(AbortSignal))
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: src` }) as HTMLInputElement).checked).toBe(false)
    expect((view.getByRole('checkbox', { name: `${zh['file.select']}: a.ts` }) as HTMLInputElement).checked).toBe(false)
    expect(view.queryByRole('button', { name: zh['file.trashSelected'] })).toBeNull()
  })

  it('undoes a trash from its toast by restoring each moved entry', async () => {
    const ids = new Map<string, string>()
    const change = vi.fn(async (path: string) => { const id = String(ids.size).repeat(32); ids.set(path, id); return id })
    const restore = vi.fn().mockResolvedValue(undefined)
    const { view, script } = mountBody(ROOT, undefined, { management: fileManagement(change, restore) })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    fireEvent.click(view.getByRole('checkbox', { name: zh['file.selectAll'] }))
    await act(async () => { fireEvent.click(view.getByRole('button', { name: zh['file.trashSelected'] })) })
    const toast = view.getByRole('alert')
    expect(toast.textContent).toContain(zh['file.trashed'].replace('{count}', String(ids.size)))
    await act(async () => { fireEvent.click(within(toast).getByRole('button', { name: zh['file.undo'] })) })
    expect(new Map(restore.mock.calls.map(([path, id]) => [path, id]))).toEqual(ids)
    expect(view.queryByRole('button', { name: zh['file.undo'] })).toBeNull()
  })

  it('moves the checked rows to trash with the Delete key but leaves text fields alone', async () => {
    const change = vi.fn().mockResolvedValue('a'.repeat(32))
    const { view, script } = mountBody(ROOT, undefined, { management: fileManagement(change) })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const readme = view.getByRole('checkbox', { name: `${zh['file.select']}: README.md` })
    fireEvent.click(readme)
    const input = document.createElement('input')
    view.container.querySelector('[data-files-state="tree"]')!.append(input)
    fireEvent.keyDown(input, { key: 'Delete' })
    expect(change).not.toHaveBeenCalled()
    await act(async () => { fireEvent.keyDown(readme, { key: 'Delete' }) })
    expect(change).toHaveBeenCalledOnce()
    expect(change).toHaveBeenCalledWith(`${ROOT}/README.md`, 'trash', '', expect.any(AbortSignal))
  })

  it('does not repeat a request while a trash is still running', async () => {
    let finish!: (id: string) => void
    const pending = new Promise<string>((resolve) => { finish = resolve })
    const change = vi.fn(() => pending)
    const { view, script } = mountBody(ROOT, undefined, { management: fileManagement(change) })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    fireEvent.click(view.getByRole('checkbox', { name: `${zh['file.select']}: README.md` }))
    const trash = view.getByRole('button', { name: zh['file.trashSelected'] })
    act(() => { fireEvent.click(trash); fireEvent.click(trash) })
    expect(change).toHaveBeenCalledOnce()
    expect(change).toHaveBeenCalledWith(`${ROOT}/README.md`, 'trash', '', expect.any(AbortSignal))
    await act(async () => { finish('a'.repeat(32)); await pending })
  })

  it('opens changes in the Files pane, reloads records with the existing control, and returns to the same expanded tree', async () => {
    const changes: WorkspaceEdit[] = [{ id: 'saved', time: 1, path: './README.md', source: 'manual' }]
    const readChanges = vi.fn()
    const useFileChanges: SnapshotSelectorHook<WorkspaceEdit[]> = (select) => { readChanges(); return select(changes) }
    const listChanges = vi.fn(() => changes)
    const management: WorkspaceOperations = { listChanges, compare: vi.fn(), binding: async () => ({ root: ROOT, uploadEnabled: true }),
      createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(), downloadEntries: vi.fn() }
    const { view, script, instance, tabActions } = mountBody(ROOT, undefined, { management, useFileChanges })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    fireEvent.click(view.getByRole('button', { name: 'src' }))
    const tree = view.container.querySelector<HTMLElement>('[data-files-body]')!
    tree.scrollTop = 137
    fireEvent.scroll(tree)
    expect(readChanges).not.toHaveBeenCalled()
    fireEvent.click(view.getByRole('button', { name: zh['file.changes'] }))
    expect(view.queryByRole('dialog')).toBeNull()
    expect(tree.hidden).toBe(true)
    fireEvent.click(view.getByRole('button', { name: zh['file.openChanged'] }))
    expect(tabActions.openResource).toHaveBeenCalledWith(fileAddressFor(SESSION, ROOT, `${ROOT}/README.md`))
    fireEvent.click(view.getByRole('button', { name: zh.reload }))
    expect(listChanges).toHaveBeenCalledOnce()
    fireEvent.click(view.getByRole('button', { name: zh['file.backToFiles'] }))
    expect(view.container.querySelector('[data-files-body]')).toBe(tree)
    expect(tree.hidden).toBe(false)
    expect(tree.scrollTop).toBe(137)
    expect(instance.getSnapshot().byPane[PANE]?.tree?.expanded).toContain(`${ROOT}/src`)
    fireEvent.click(view.getByRole('button', { name: zh['file.changes'] }))
    expect(tree.hidden).toBe(true)
    fireEvent.click(view.getByRole('button', { name: zh['file.changes'] }))
    expect(view.container.querySelector('[data-files-body]')).toBe(tree)
    expect(tree.hidden).toBe(false)
    expect(tree.scrollTop).toBe(137)
    expect(view.queryByRole('region', { name: zh['file.changes'] })).toBeNull()
  })

  it('displays the effective file-tree refresh accelerator', async () => {
    const { view, script } = mountBody(ROOT, { id: 'page.refresh' as never, label: 'Refresh', aliases: [],
      binding: null, keys: ['Ctrl', 'R'], aria: 'Control+R', modified: true, conflicts: [], issue: null })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(view.getByRole('button', { name: zh.reload }).getAttribute('aria-keyshortcuts')).toBe('Control+R')
  })
  it('opens at the directory a link named: expands it, marks its row, and scrolls to it', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const { view, script } = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => script.watches.ready(`${ROOT}/src`))
    await act(() => script.settle({ ok: true, value: SRC_LEVEL }))
    const src = view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(within(src).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('true')
    expect(src.querySelector('[aria-current="true"]')).not.toBeNull()
    const scrolledRow = scrolled.mock.contexts[0] as Element | undefined
    expect(scrolledRow?.closest('[data-files-path]')).toBe(src)
    expect(scrolled).toHaveBeenCalledTimes(1)
  })

  it('reveals a named directory once, so a remount of the page neither reopens nor rescrolls it', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    expect(scrolled).toHaveBeenCalledTimes(1)
    // The reader collapses the folder; switching tabs and back neither reopens nor rescrolls it.
    const src = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    act(() => { fireEvent.click(within(src).getByRole('button', { name: 'src' })) })
    h.view.unmount()
    const back = h.remount()
    const row = back.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(within(row).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('false')
    expect(scrolled).toHaveBeenCalledTimes(1)
  })

  it('keeps walking to the named directory when the page draws again before its listing arrives', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    // The tree draws again while the walk to the folder is still waiting on its level.
    h.view.unmount()
    const back = h.remount()
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    const row = back.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(within(row).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('true')
    expect(row.querySelector('[aria-current="true"]')).not.toBeNull()
    expect(scrolled).toHaveBeenCalledTimes(1)
  })

  it('resumes the walk when the tree redraws after its body went', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    // A drawing that goes and comes back, as the tree and the results share a body.
    act(() => { h.shared.bodyDrawn(PANE, PAGE, null) })
    act(() => { h.shared.bodyDrawn(PANE, PAGE, document.createElement('div')) })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    const row = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(within(row).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('true')
    const scrolledRow = scrolled.mock.contexts[0] as Element | undefined
    expect(scrolledRow?.closest('[data-files-path]')).toBe(row)
  })

  it('leaves another tab\'s drawing to reveal its own file', async () => {
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    // The page's walk is still waiting on a listing when a preview tab draws the pane's tree.
    act(() => { h.shared.bodyDrawn(PANE, PAGE, null) })
    act(() => { h.shared.bodyDrawn(PANE, fileAddressFor(SESSION, ROOT, 'other/x.txt'), document.createElement('div')) })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_OTHER }))
    // The preview's own file, not the page's directory, is what the tree walks to.
    expect(h.script.watches.opened.map(stream => stream.path)).toContain(`${ROOT}/other`)
    expect(h.instance.getSnapshot().byPane[PANE]?.tree?.expanded).not.toContain(`${ROOT}/src`)
  })

  it('reveals a directory a link spells with a trailing separator', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src/` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    const row = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(within(row).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('true')
    expect(row.querySelector('[aria-current="true"]')).not.toBeNull()
  })

  it('reveals a directory a link spells with a dot segment', async () => {
    // `.` names the directory it sits in, so this link names `src/deep`.
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src/./deep` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: WITH_DEEP }))
    await act(() => h.script.watches.ready(`${ROOT}/src/deep`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    const src = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    const deep = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src/deep"]`)!
    expect(within(src).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('true')
    expect(deep.querySelector('[aria-current="true"]')).not.toBeNull()
  })

  it('ends a search when a link names another directory, so the folder it names shows', async () => {
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_OTHER }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    // The reader searches first; the results own the drawing until the field is cleared.
    const toggle = h.view.getByRole('button', { name: zh['search.placeholder'] })
    await act(async () => { fireEvent.click(toggle) })
    const input = h.view.container.querySelector<HTMLInputElement>('[data-files-search]')!
    h.searches.answerWith(answer(['src/a.ts']))
    await act(async () => {
      fireEvent.change(input, { target: { value: 'a' } })
      await searchesSettled()
    })
    expect(h.view.container.querySelector('[data-files-body]')?.getAttribute('data-files-view')).toBe('search')
    // A second directory link opens the page at that folder, which ends the search.
    h.placement.params = { path: `${ROOT}/other` }
    h.rerender()
    await act(() => h.script.watches.ready(`${ROOT}/other`))
    await act(() => h.script.settle({ ok: true, value: { entries: [], truncated: false } }))
    expect(h.view.container.querySelector('[data-files-body]')?.getAttribute('data-files-view')).toBe('tree')
    const other = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/other"]`)!
    expect(other.querySelector('[aria-current="true"]')).not.toBeNull()
    expect(h.instance.getSnapshot().byPane[PANE]?.search).toBeUndefined()
  })

  it('draws and marks a hidden folder a link opens', async () => {
    const h = mountPage(ROOT, { params: { path: `${ROOT}/.agents` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_HIDDEN }))
    await act(() => h.script.watches.ready(`${ROOT}/.agents`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    const agents = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/.agents"]`)!
    expect(agents.querySelector('[aria-current="true"]')).not.toBeNull()
    expect(within(agents).getByRole('button', { name: '.agents' }).getAttribute('aria-expanded')).toBe('true')
  })

  it('draws a hidden folder a link spells through a dot segment', async () => {
    const h = mountPage(ROOT, { params: { path: `${ROOT}/./.agents` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_HIDDEN }))
    await act(() => h.script.watches.ready(`${ROOT}/.agents`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    // `.` names the directory it sits in, so this link names the hidden folder itself.
    const agents = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/.agents"]`)
    expect(agents).not.toBeNull()
    expect(agents!.querySelector('[aria-current="true"]')).not.toBeNull()
  })

  it('scrolls to a directory a link names while results show, when nothing is left to list', async () => {
    const scrolled = vi.fn()
    // A real scroll moves the container; ending the search replaces that container in the same commit.
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled(this)
      const body = this.closest<HTMLElement>('[data-files-body]')
      if (body !== null) body.scrollTop = 120
    }
    const h = mountPage(ROOT)
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_OTHER }))
    // The reader opens the folder first, so the link's walk has every level already listed.
    const src = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    act(() => { fireEvent.click(within(src).getByRole('button', { name: 'src' })) })
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    // A search takes the drawing over until the link ends it, which also rebinds the body.
    await act(async () => { fireEvent.click(h.view.getByRole('button', { name: zh['search.placeholder'] })) })
    const input = h.view.container.querySelector<HTMLInputElement>('[data-files-search]')!
    h.searches.answerWith(answer(['src/a.ts']))
    await act(async () => {
      fireEvent.change(input, { target: { value: 'a' } })
      await searchesSettled()
    })
    expect(h.view.container.querySelector('[data-files-body]')?.getAttribute('data-files-view')).toBe('search')
    h.placement.params = { path: `${ROOT}/src` }
    h.rerender()
    expect(h.view.container.querySelector('[data-files-body]')?.getAttribute('data-files-view')).toBe('tree')
    const row = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(row.querySelector('[aria-current="true"]')).not.toBeNull()
    // The walk finished before the body it was drawn in was replaced, so its row still scrolls,
    // and the offset restored for that replacement does not put the view back.
    const scrolledRow = scrolled.mock.calls.at(-1)?.[0] as Element | undefined
    expect(scrolledRow?.closest('[data-files-path]')).toBe(row)
    expect(h.view.container.querySelector<HTMLElement>('[data-files-body]')?.scrollTop).toBe(120)
  })

  it('ends the walk when the reader collapses a folder on the way, and never scrolls it later', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src/deep` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_OTHER }))
    // The walk expanded `src` and waits on its listing; collapsing it ends the walk there.
    const src = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    act(() => { fireEvent.click(within(src).getByRole('button', { name: 'src' })) })
    expect(scrolled).not.toHaveBeenCalled()
    // Opening it again lists the row the link named; the walk it ended does not scroll it.
    const reopened = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    act(() => { fireEvent.click(within(reopened).getByRole('button', { name: 'src' })) })
    await act(() => h.script.watches.ready(`${ROOT}/src`, 1))
    await act(() => h.script.settle({ ok: true, value: WITH_DEEP }))
    expect(scrolled).not.toHaveBeenCalled()
  })

  it('scrolls the row of the directory named second, not the one marked before it', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: WITH_OTHER }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    h.placement.params = { path: `${ROOT}/other` }
    h.rerender()
    await act(() => h.script.watches.ready(`${ROOT}/other`))
    await act(() => h.script.settle({ ok: true, value: { entries: [], truncated: false } }))
    const other = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/other"]`)!
    expect(other.querySelector('[aria-current="true"]')).not.toBeNull()
    const last = scrolled.mock.contexts.at(-1) as Element | undefined
    expect(last?.closest('[data-files-path]')).toBe(other)
  })

  it('keeps a directory the reader collapsed during its walk collapsed', async () => {
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    // The walk waits on the folder's own listing; the reader collapses it meanwhile.
    const src = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    act(() => { fireEvent.click(within(src).getByRole('button', { name: 'src' })) })
    h.view.unmount()
    const back = h.remount()
    const row = back.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src"]`)!
    expect(within(row).getByRole('button', { name: 'src' }).getAttribute('aria-expanded')).toBe('false')
  })

  it('reveals a directory again once the tree is rooted somewhere else', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const h = mountPage(ROOT, { params: { path: `${ROOT}/src` } })
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    expect(scrolled).toHaveBeenCalledTimes(1)
    // A page whose Session enters another checkout lists that root afresh and reveals there.
    h.view.unmount()
    h.placement.cwd = `${ROOT}/other`
    h.placement.params = { path: `${ROOT}/other/src` }
    const back = h.remount()
    await act(() => h.script.watches.ready(`${ROOT}/other`))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => h.script.watches.ready(`${ROOT}/other/src`))
    await act(() => h.script.settle({ ok: true, value: SRC_LEVEL }))
    expect(back.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/other/src"] [aria-current="true"]`)).not.toBeNull()
    expect(scrolled).toHaveBeenCalledTimes(2)
  })

  it('resolves a relative directory against the session\'s working directory', async () => {
    const { script } = mountPage(ROOT, { params: { path: 'src' } })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => script.watches.ready(`${ROOT}/src`))
    expect(script.list).toHaveBeenCalledWith(SESSION, `${ROOT}/src`, expect.any(AbortSignal))
  })

  it('marks nothing when the page is opened without a directory', async () => {
    const { view, script } = mountPage()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(view.container.querySelector('[aria-current="true"]')).toBeNull()
  })

  it('says so when the session has no workspace directory, and asks for nothing', () => {
    const { view, script } = mountBody(null)
    expect(view.container.querySelector('[data-files-state="no-workspace"]')?.textContent).toBe(zh.noWorkspace)
    expect(script.list).not.toHaveBeenCalled()
  })

  it('keeps embedded files available when the idle session is absent from the catalog', async () => {
    const { view, script } = mountBody(null, undefined, {
      useWorkspaceLabels: select => select({ embedded: true, bySession: { [SESSION]: {
        root: ROOT, label: 'Files', scope: 'owned-chat', folderId: null, folderRoot: null,
      } } }),
    })
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(view.container.querySelector('[data-files-state="no-workspace"]')).toBeNull()
    expect(view.container.querySelector('[data-files-state="tree"]')?.getAttribute('data-files-root')).toBe(ROOT)
  })

  it('defers a files-page focus request until its pane attaches without changing the preview-tree choice', () => {
    const h = mountBody()
    const paneId = 'pane-before-attach' as PaneId
    const navigator = document.createElement('aside')
    h.view.container.append(navigator)
    const controller = new AbortController()
    onTestFinished(() => { controller.abort() })
    h.face.navigatorDrawn(paneId, navigator, false)
    h.face.focus(paneId)
    expect(h.instance.getSnapshot().byPane[paneId]).toBeUndefined()
    h.face.attach(paneId, 'tab-before-attach' as TabId, controller.signal)
    expect(h.instance.getSnapshot().byPane[paneId]).toMatchObject({ open: undefined, searchBarOpen: true })
    h.face.navigatorDrawn(paneId, null, false)
    navigator.remove()
  })

  it('starts with the search bar collapsed and retains the query and results through collapse and remount', async () => {
    const h = mountPage()
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    const toggle = h.view.getByRole('button', { name: zh['search.placeholder'] })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(h.view.queryByRole('searchbox')).toBeNull()
    expect(h.beside(TAB)).toBe(true)
    await act(async () => { fireEvent.click(toggle) })
    const input = h.view.container.querySelector<HTMLInputElement>('[data-files-search]')!
    expect(document.activeElement).toBe(input)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(h.instance.getSnapshot().byPane[PANE]?.open).toBeUndefined()
    h.searches.answerWith(answer(['src/target.ts']))
    await act(async () => {
      fireEvent.change(input, { target: { value: 'target' } })
      await searchesSettled()
    })
    const search = h.instance.getSnapshot().byPane[PANE]!.search
    const body = h.view.container.querySelector('[data-files-body]')!
    expect(body.getAttribute('data-files-view')).toBe('search')
    expect(names(h.view.container)).toContain(`${ROOT}/src/target.ts`)
    fireEvent.click(toggle)
    expect(document.activeElement).toBe(toggle)
    expect(h.view.queryByRole('searchbox')).toBeNull()
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(h.instance.getSnapshot().byPane[PANE]!.query).toBe('target')
    expect(h.instance.getSnapshot().byPane[PANE]!.search).toBe(search)
    expect(h.view.container.querySelector('[data-files-body]')).toBe(body)
    h.view.unmount()
    const back = h.remount()
    expect(back.queryByRole('searchbox')).toBeNull()
    expect(names(back.container)).toContain(`${ROOT}/src/target.ts`)
    await act(async () => { fireEvent.click(back.getByRole('button', { name: zh['search.placeholder'] })) })
    expect(back.container.querySelector<HTMLInputElement>('[data-files-search]')?.value).toBe('target')
    expect(h.search).toHaveBeenCalledTimes(1)
  })

  it('keeps focus in the tree when Escape clears results while the search bar is collapsed', async () => {
    const h = mountPage()
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    const toggle = h.view.getByRole('button', { name: zh['search.placeholder'] })
    await act(async () => { fireEvent.click(toggle) })
    h.searches.answerWith(answer(['src/target.ts']))
    await act(async () => {
      fireEvent.change(h.view.getByRole('searchbox'), { target: { value: 'target' } })
      await searchesSettled()
    })
    fireEvent.click(toggle)
    const result = h.view.container.querySelector<HTMLElement>(`[data-files-path="${ROOT}/src/target.ts"] button`)!
    result.focus()
    await act(async () => { fireEvent.keyDown(result, { key: 'Escape' }) })
    const body = h.view.container.querySelector('[data-files-body]')!
    expect(body.getAttribute('data-files-view')).toBe('tree')
    expect(h.instance.getSnapshot().byPane[PANE]!.query).toBe('')
    expect(h.view.queryByRole('searchbox')).toBeNull()
    expect(document.activeElement).toBe(body)
  })

  it('keeps a search running and draws its answer while the search bar is collapsed', async () => {
    const h = mountPage()
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    const toggle = h.view.getByRole('button', { name: zh['search.placeholder'] })
    await act(async () => { fireEvent.click(toggle) })
    h.searches.answerWith(undefined)
    fireEvent.change(h.view.getByRole('searchbox'), { target: { value: 'target' } })
    const running = h.searches.started[0]!
    fireEvent.click(toggle)
    expect(running.signal.aborted).toBe(false)
    expect(h.view.container.querySelector('[data-files-body]')?.getAttribute('aria-busy')).toBe('true')
    await act(async () => {
      running.settle(answer(['src/target.ts']))
      await searchesSettled()
    })
    expect(h.view.queryByRole('searchbox')).toBeNull()
    expect(names(h.view.container)).toContain(`${ROOT}/src/target.ts`)
    expect(h.view.container.querySelector('[data-files-body]')?.getAttribute('aria-busy')).toBe('false')
    await act(async () => { h.face.focus(PANE) })
    expect(h.view.container.querySelector<HTMLInputElement>('[data-files-search]')?.value).toBe('target')
    expect(document.activeElement).toBe(h.view.getByRole('searchbox'))
    expect(h.search).toHaveBeenCalledTimes(1)
  })

  it('closes search settings when the toolbar collapses the search bar', async () => {
    const h = mountPage()
    await act(() => h.script.watches.ready(ROOT))
    await act(() => h.script.settle({ ok: true, value: ROOT_LEVEL }))
    const toggle = h.view.getByRole('button', { name: zh['search.placeholder'] })
    await act(async () => { fireEvent.click(toggle) })
    fireEvent.click(h.view.getByRole('button', { name: zh['search.settings'] }))
    expect(h.view.queryByRole('dialog')).not.toBeNull()
    fireEvent.click(toggle)
    expect(h.view.queryByRole('dialog')).toBeNull()
    await act(async () => { fireEvent.click(toggle) })
    expect(h.view.queryByRole('dialog')).toBeNull()
  })

  it('lists the root on mount, heads it with its path split at the last segment, and draws directories first with dotfiles kept', async () => {
    const { view, script } = mountBody()
    expect(script.list).not.toHaveBeenCalled()
    await act(() => script.watches.ready(ROOT))
    expect(script.list).toHaveBeenCalledWith(SESSION, ROOT, expect.any(AbortSignal))
    expect(view.container.querySelector('[data-files-row="loading"]')).not.toBeNull()
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(view.container.querySelector('[data-files-state="tree"]')?.getAttribute('data-files-root')).toBe(ROOT)
    const path = view.container.querySelector('[data-files-path]')
    expect(path?.getAttribute('title')).toBe(ROOT)
    expect([...path?.firstElementChild?.children ?? []].map(span => span.textContent)).toEqual(['/work/', 'app'])
    expect(names(view.container)).toEqual([`${ROOT}/src`, `${ROOT}/.env`, `${ROOT}/pipe`, `${ROOT}/README.md`])
    const envIcon = view.container.querySelector(`[data-files-path="${ROOT}/.env"] svg`)?.innerHTML
    const readmeIcon = view.container.querySelector(`[data-files-path="${ROOT}/README.md"] svg`)?.innerHTML
    expect(envIcon).not.toBe(readmeIcon)
  })

  it('heads a separator-only root by the root itself, since it has no final segment', async () => {
    const { view, script } = mountBody('/')
    await act(() => script.watches.ready('/'))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const path = view.container.querySelector('[data-files-path]')
    expect([...path?.firstElementChild?.children ?? []].map(span => span.textContent)).toEqual(['/'])
    expect(names(view.container)).toEqual(['/src', '/.env', '/pipe', '/README.md'])
  })

  it('marks the root path clipped while its text is wider than its box, re-reading on resize', async () => {
    class FakeResizeObserver implements ResizeObserver {
      static latest: FakeResizeObserver | undefined
      readonly observe = vi.fn()
      readonly unobserve = vi.fn()
      readonly disconnect = vi.fn()
      constructor(private readonly callback: ResizeObserverCallback) {
        FakeResizeObserver.latest = this
      }

      fire(): void {
        this.callback([], this)
      }
    }
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    let boxWidth = 300
    const offsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')
    const clientWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 200 })
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => boxWidth })
    try {
      const { view, script } = mountBody()
      await act(() => script.watches.ready(ROOT))
      await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
      const path = view.container.querySelector<HTMLElement>('[data-files-path]')
      const text = path?.firstElementChild
      expect(path?.hasAttribute('data-path-clipped')).toBe(false)
      const observer = FakeResizeObserver.latest
      if (observer === undefined) throw new Error('expected the path to observe its size')
      expect(observer.observe).toHaveBeenCalledWith(path)
      expect(observer.observe).toHaveBeenCalledWith(text)

      boxWidth = 120
      act(() => { observer.fire() })
      expect(path?.hasAttribute('data-path-clipped')).toBe(true)

      boxWidth = 300
      act(() => { observer.fire() })
      expect(path?.hasAttribute('data-path-clipped')).toBe(false)
      view.unmount()
      expect(observer.disconnect).toHaveBeenCalledTimes(1)
    } finally {
      vi.unstubAllGlobals()
      for (const [name, descriptor] of [['offsetWidth', offsetWidth], ['clientWidth', clientWidth]] as const) {
        if (descriptor === undefined) Reflect.deleteProperty(HTMLElement.prototype, name)
        else Object.defineProperty(HTMLElement.prototype, name, descriptor)
      }
    }
  })

  it('reopening a directory shows its cache and replaces it after the new subscription is ready', async () => {
    const { view, script } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const dir = view.container.querySelector(`[data-files-path="${ROOT}/src"] > button`)!
    act(() => { fireEvent.click(dir) })
    expect(script.list).toHaveBeenCalledTimes(1)
    const childStream = await act(() => script.watches.ready(`${ROOT}/src`))
    expect(script.list).toHaveBeenLastCalledWith(SESSION, `${ROOT}/src`, expect.any(AbortSignal))
    expect(dir.getAttribute('aria-expanded')).toBe('true')
    await act(() => script.settle({ ok: true, value: { entries: [{ name: 'a.ts', type: 'file' }], truncated: false } }))
    expect(names(view.container)).toContain(`${ROOT}/src/a.ts`)
    act(() => { fireEvent.click(dir) })
    expect(childStream.signal.aborted).toBe(true)
    await childStream.released.promise
    expect(dir.getAttribute('aria-expanded')).toBe('false')
    expect(names(view.container)).not.toContain(`${ROOT}/src/a.ts`)
    act(() => { fireEvent.click(dir) })
    expect(names(view.container)).toContain(`${ROOT}/src/a.ts`)
    expect(script.list).toHaveBeenCalledTimes(2)
    await act(() => script.watches.ready(`${ROOT}/src`, 1))
    expect(script.list).toHaveBeenCalledTimes(3)
    expect(names(view.container)).toContain(`${ROOT}/src/a.ts`)
    await act(() => script.settle({ ok: true, value: { entries: [{ name: 'b.ts', type: 'file' }], truncated: false } }))
    expect(names(view.container)).toContain(`${ROOT}/src/b.ts`)
    expect(names(view.container)).not.toContain(`${ROOT}/src/a.ts`)
  })

  it('a file click opens its session-scoped file: address through the owner; an other entry offers no button', async () => {
    const { view, script, tabActions } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    fireEvent.click(view.container.querySelector(`[data-files-path="${ROOT}/README.md"] > button`)!)
    // Every row sits under the tree's root, so the address is the path relative to it.
    expect(tabActions.openResource).toHaveBeenCalledWith(fileAddressFor(SESSION, ROOT, `${ROOT}/README.md`))
    const other = view.container.querySelector(`[data-files-path="${ROOT}/pipe"]`)!
    expect(other.querySelector('button')).toBeNull()
    expect(other.querySelector('[aria-disabled="true"]')?.getAttribute('title')).toBe(zh['entry.other'])
  })

  it('marks a cut listing and an empty one', async () => {
    const { view, script } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: { entries: [{ name: 'd', type: 'directory' }], truncated: true } }))
    expect(view.container.querySelector('[data-files-row="truncated"]')?.textContent).toBe(zh.truncated)
    act(() => { fireEvent.click(view.container.querySelector(`[data-files-path="${ROOT}/d"] > button`)!) })
    await act(() => script.watches.ready(`${ROOT}/d`))
    await act(() => script.settle({ ok: true, value: { entries: [], truncated: false } }))
    expect(view.container.querySelector('[data-files-row="empty"]')?.textContent).toBe(zh.empty)
  })

  it('shows a failed level under its directory with the failure code', async () => {
    const { view, script } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({
      ok: false,
      error: new RemoteError('workspace-file/not-found', 'gone', { path: ROOT }),
    }))
    const failed = view.container.querySelector('[data-files-row="failed"]')
    expect(failed?.getAttribute('data-files-code')).toBe('workspace-file/not-found')
    expect(failed?.textContent).toBe(zh['error.notFound'])
  })

  it('shows a refresh failure beside the existing directory rows and clears it on retry', async () => {
    const { view, script } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const rows = names(view.container)
    const reload = view.getByRole('button', { name: zh.reload })
    act(() => { fireEvent.click(reload) })
    await act(() => script.settle({
      ok: false, error: new RemoteError('workspace-file/not-found', 'gone', { path: ROOT }),
    }))
    expect(view.container.querySelector('[data-files-row="failed"]')?.textContent).toBe(zh['error.notFound'])
    expect(names(view.container)).toEqual(rows)
    act(() => { fireEvent.click(reload) })
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(view.container.querySelector('[data-files-row="failed"]')).toBeNull()
    expect(names(view.container)).toEqual(rows)
  })

  it.each(['button', 'shortcut'])('%s refreshes expanded nodes without clearing cached rows or the scroll position', async (source) => {
    const { view, script, instance, tabActions } = mountBody()
    const child = `${ROOT}/src`
    const collapsed = `${ROOT}/docs`
    const rootStream = await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    act(() => { fireEvent.click(view.container.querySelector(`[data-files-path="${child}"] > button`)!) })
    const childStream = await act(() => script.watches.ready(child))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    act(() => { instance.actions.loaded(PANE, collapsed, ROOT_LEVEL) })
    const cached = instance.getSnapshot().byPane[PANE]!.tree!
    const childRow = view.container.querySelector(`[data-files-path="${child}"]`)
    const cachedRows = names(view.container)
    const body = view.container.querySelector('[data-files-body]')!
    fireEvent.scroll(body, { target: { scrollTop: 120 } })

    act(() => {
      if (source === 'button') fireEvent.click(view.container.querySelector('[data-files-reload]')!)
      else tabActions.bindCommands.mock.calls.at(-1)![0].refresh!()
    })
    expect(script.list.mock.calls.slice(2).map(call => call[1])).toEqual([ROOT, child])
    expect(script.list.mock.calls[2]).toEqual([SESSION, ROOT, rootStream.signal])
    expect(script.list.mock.calls[3]).toEqual([SESSION, child, childStream.signal])
    expect(instance.getSnapshot().byPane[PANE]!.tree!.levels).toEqual({ ...cached.levels,
      [ROOT]: { ...cached.levels[ROOT], refreshing: true }, [child]: { ...cached.levels[child], refreshing: true } })
    expect(view.getByRole('button', { name: zh.reload }).getAttribute('aria-busy')).toBe('true')
    expect(view.container.querySelector('[data-files-row="loading"]')).toBeNull()
    expect(names(view.container)).toEqual(cachedRows)
    expect(view.container.querySelector(`[data-files-path="${child}"]`)).toBe(childRow)
    expect(body.scrollTop).toBe(120)
    await act(async () => {
      await script.settle({ ok: true, value: ROOT_LEVEL })
      await script.waitForList(3)
    })
    expect(script.list.mock.calls.slice(2).map(call => call[1])).toEqual([ROOT, child])
    expect(instance.getSnapshot().byPane[PANE]!.tree!.levels).toEqual({ ...cached.levels, [child]: { ...cached.levels[child], refreshing: true } })
    expect(view.getByRole('button', { name: zh.reload }).getAttribute('aria-busy')).toBe('true')
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(view.getByRole('button', { name: zh.reload }).getAttribute('aria-busy')).toBe('false')
    expect(names(view.container)).toEqual(cachedRows)
    expect(view.container.querySelector(`[data-files-path="${child}"]`)).toBe(childRow)
    expect(body.scrollTop).toBe(120)
    expect(instance.getSnapshot().byPane[PANE]!.tree!.expanded).toEqual([ROOT, child])
    expect(script.watches.opened.map(stream => stream.path)).toEqual([ROOT, child])
    expect(view.container.querySelector('[data-files-reload]')?.getAttribute('aria-label')).toBe(zh.reload)
  })

  it('removes a child during concurrent refresh and ignores its cancelled late listing', async () => {
    const { view, script, instance } = mountBody()
    const child = `${ROOT}/src`
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    act(() => { fireEvent.click(view.container.querySelector(`[data-files-path="${child}"] > button`)!) })
    const childStream = await act(() => script.watches.ready(child))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const body = view.container.querySelector('[data-files-body]')!
    fireEvent.scroll(body, { target: { scrollTop: 120 } })
    act(() => { fireEvent.click(view.container.querySelector('[data-files-reload]')!) })
    expect(script.outstanding()).toEqual([ROOT, child])
    await act(() => script.settle({ ok: true, value: { entries: [], truncated: false } }))
    expect(childStream.signal.aborted).toBe(true)
    expect(view.container.querySelector(`[data-files-path="${child}"]`)).toBeNull()
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(names(view.container)).toEqual([])
    expect(instance.getSnapshot().byPane[PANE]!.tree!.levels[ROOT]).toEqual({ kind: 'ready', level: { entries: [], truncated: false } })
    expect(instance.getSnapshot().byPane[PANE]!.tree!.levels[child]).toBeUndefined()
    expect(view.getByRole('button', { name: zh.reload }).getAttribute('aria-busy')).toBe('false')
    expect(body.scrollTop).toBe(120)
    expect(script.list).toHaveBeenCalledTimes(4)
  })

  it('keeps the automatic control hidden and enabled by default, with manual reload independent of its setting', async () => {
    const { view, script, instance } = mountBody()
    const stream = await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const automatic = view.container.querySelector('[data-files-auto-refresh]')!
    expect(automatic.closest('span[hidden]')).not.toBeNull()
    expect(automatic.getAttribute('aria-pressed')).toBe('true')
    expect(view.queryByRole('button', { name: zh.autoRefresh })).toBeNull()
    expect(view.getByRole('button', { name: zh.reload })).toBeDefined()
    act(() => { fireEvent.click(automatic) })
    expect(automatic.getAttribute('aria-pressed')).toBe('false')
    await act(() => stream.deliver('change'))
    expect(script.list).toHaveBeenCalledTimes(1)
    act(() => { fireEvent.click(view.getByRole('button', { name: zh.reload })) })
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    expect(script.list).toHaveBeenCalledTimes(2)
    expect(instance.getSnapshot().byPane[PANE]!.tree!.autoRefresh).toBe(false)
    expect(automatic.getAttribute('aria-pressed')).toBe('false')
  })

  it('captures the body scroll offset on unmount and restores it when a tab switch remounts the tree', async () => {
    const { view, script, instance, remount } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    const body = view.container.querySelector('[data-files-body]')!
    fireEvent.scroll(body, { target: { scrollTop: 120 } })
    // The face records scroll outside React and the pane owner retains it for a later binding.
    expect(instance.getSnapshot().byPane[PANE]!.scrollTop).toBe(120)
    view.unmount()
    expect(instance.getSnapshot().byPane[PANE]!.scrollTop).toBe(120)
    const back = remount()
    expect(back.container.querySelector('[data-files-body]')!.scrollTop).toBe(120)
  })

  it('restores the tree and scroll offset under a new Session store and replaces the earlier watches', async () => {
    const { view, script, rebind } = mountBody()
    const child = `${ROOT}/src`
    const rootStream = await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    act(() => { fireEvent.click(view.container.querySelector(`[data-files-path="${child}"] > button`)!) })
    const childStream = await act(() => script.watches.ready(child))
    await act(() => script.settle({ ok: true, value: { entries: [{ name: 'a.ts', type: 'file' }], truncated: false } }))
    fireEvent.scroll(view.container.querySelector('[data-files-body]')!, { target: { scrollTop: 120 } })
    view.unmount()

    const back = await act(() => rebind())
    expect(rootStream.signal.aborted).toBe(true)
    expect(childStream.signal.aborted).toBe(true)
    expect(names(back.view.container)).toContain(`${child}/a.ts`)
    expect(back.view.container.querySelector('[data-files-body]')!.scrollTop).toBe(120)
    expect(back.instance.getSnapshot().byPane[PANE]!.tree!.expanded).toEqual([ROOT, child])
    await act(() => script.watches.ready(ROOT, 1))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    await act(() => script.watches.ready(child, 1))
    await act(() => script.settle({ ok: true, value: { entries: [{ name: 'b.ts', type: 'file' }], truncated: false } }))
    expect(names(back.view.container)).toContain(`${child}/b.ts`)
    expect(names(back.view.container)).not.toContain(`${child}/a.ts`)
  })

  it('a scroll before the owner aborts is not written to a forgotten bucket', async () => {
    const { view, script, controller, instance } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    fireEvent.scroll(view.container.querySelector('[data-files-body]')!, { target: { scrollTop: 80 } })
    act(() => { controller.abort() })
    view.unmount()
    await act(() => Promise.resolve())
    expect(instance.getSnapshot().byPane[PANE]?.tree).toBeUndefined()
  })

  it('an aborted record is forgotten and not seeded again while the body is still mounted', async () => {
    const { view, script, controller, instance } = mountBody()
    await act(() => script.watches.ready(ROOT))
    await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
    act(() => { controller.abort(); view.unmount() })
    await act(() => Promise.resolve())
    expect(instance.getSnapshot().byPane[PANE]?.tree).toBeUndefined()
    expect(view.container.querySelector('[data-files-state="tree"]')).toBeNull()
    expect(script.list).toHaveBeenCalledTimes(1)
  })
})

describe('orderEntries', () => {
  it('puts directories first and orders each group by name, numbers included', () => {
    const ordered = orderEntries([
      { name: 'file10.txt', type: 'file' },
      { name: 'zeta', type: 'directory' },
      { name: 'file2.txt', type: 'file' },
      { name: '.env', type: 'file' },
      { name: 'Alpha', type: 'directory' },
      { name: 'sock', type: 'other' },
    ], DEFAULT_FILE_TREE_SORT)
    expect(ordered.map(entry => entry.name)).toEqual(['Alpha', 'zeta', '.env', 'file2.txt', 'file10.txt', 'sock'])
  })

  it('leaves the endpoint\'s array untouched', () => {
    const entries = [{ name: 'b', type: 'file' as const }, { name: 'a', type: 'file' as const }]
    orderEntries(entries, DEFAULT_FILE_TREE_SORT)
    expect(entries.map(entry => entry.name)).toEqual(['b', 'a'])
  })
})

describe('failureLine', () => {
  const t = makeTranslate(zh)

  it('names each directory failure', () => {
    expect(failureLine(t, new RemoteError('workspace-file/not-found', 'x', { path: 'p' }))).toBe(zh['error.notFound'])
    expect(failureLine(t, new RemoteError('workspace-file/outside-workspace', 'x', { path: 'p' })))
      .toBe(zh['error.outsideWorkspace'])
    expect(failureLine(t, new RemoteError('workspace-file/not-directory', 'x', { path: 'p', kind: 'file' })))
      .toBe(zh['error.notDirectory'])
  })

  it('carries an unclassified failure\'s own message', () => {
    const failure = { code: 'remote/transport', message: 'socket closed' } as unknown as RemoteFailure
    expect(failureLine(t, failure)).toBe('读取失败：socket closed')
  })
})


it('offers file and folder @ controls without opening the row, and reports refused insertions', async () => {
  const insertReference = vi.fn().mockReturnValueOnce(true).mockReturnValueOnce(false)
  const span = { start: 6, end: 6, draftRev: 2 }
  const { view, script, tabActions } = mountBody(ROOT, undefined, {
    insertReference, inputActions: { captureInsertion: () => span } as never,
  })
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
  fireEvent.click(view.getByRole('button', { name: `${zh['file.reference']}: README.md` }))
  expect(insertReference).toHaveBeenLastCalledWith(`${ROOT}/README.md`, false, span, 'README.md')
  expect(tabActions.openResource).not.toHaveBeenCalled()
  fireEvent.click(view.getByRole('button', { name: `${zh['file.reference']}: src` }))
  expect(insertReference).toHaveBeenLastCalledWith(`${ROOT}/src`, true, span, 'src')
  expect(view.getByRole('alert').textContent).toBe(zh['file.referenceUnavailable'])
  expect(view.getByRole('button', { name: 'src', expanded: false })).toBeTruthy()
})

it.each([null, 'Research'])('only displays semantic embedded workspace names (%s)', async (label) => {
  const { view, script } = mountBody(ROOT, undefined, {
    useWorkspaceLabels: select => select({ embedded: true, bySession: { [SESSION]: { root: ROOT, label, scope: 'folder', folderId: 'folder', folderRoot: '/private/folder' } } }),
  })
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
  const header = view.container.querySelector<HTMLElement>('[data-files-path]')
  expect(header?.textContent).toBe(label ?? zh['workspace.default'])
  if (label !== null) {
    expect(header?.getAttribute('title')).toBe(label)
    return
  }
  // The private default workspace explains on hover that it serves only this conversation.
  // It keeps PathLabel's flexible width, so the header tools stay at the right edge.
  expect(header?.className).toMatch(/defaultRoot/)
  fireEvent.pointerEnter(header!, { pointerType: 'mouse' })
  expect(view.container.querySelector('[role="tooltip"]')?.textContent).toBe(zh['workspace.default.hint'])
})

it('uses host folder roots for history and comparison labels when cwd differs and preserves the mapping on a rootless rename', async () => {
  const root = '/home/user/workspace/.wangh/chats/native-chat-id'
  const folderRoot = '/home/user/workspace/.folders/00000000-1111-4222-8333-444444444444'
  const binding = { chatId: 'chat', sessionId: SESSION, root, folderId: 'folder',
    folders: [{ id: 'folder', name: 'patent', root: folderRoot }] }
  const changes: WorkspaceEdit[] = [{ id: 'legacy', time: 1, path: `${folderRoot}/report.md` }]
  const management: WorkspaceOperations = { listChanges: () => changes, compare: vi.fn(),
    binding: async () => ({ root, uploadEnabled: true }), createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(), downloadEntries: vi.fn() }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', binding)
  const ctx = new Context()
  const labels = installWorkspaceLabels(ctx)
  const { view, script } = mountBody(root, undefined, { management,
    useFileChanges: select => select(changes),
    useWorkspaceLabels: select => select(useSyncExternalStore(listener => labels.subscribe(listener), () => labels.getSnapshot())),
  })
  try {
    await act(() => script.watches.ready(root))
    await act(() => script.settle({ ok: true, value: { truncated: false, entries: [
      { name: 'report.md', type: 'file', path: '.folder-files/report.md', absolute_path: `${folderRoot}/report.md` },
    ] } }))
    act(() => { window.dispatchEvent(new MessageEvent('message', { origin: window.location.origin, source: window.parent,
      data: { type: 'wangh:dsh:folder-catalog', chatId: 'chat', sessionId: SESSION, folders: [] } })) })
    expect(view.container.querySelector('[data-files-path]')?.textContent).toBe('patent')
    fireEvent.click(view.getByRole('button', { name: zh['file.changes'] }))
    expect(view.getByRole('button', { name: 'patent/report.md' })).toBeTruthy()
    expect(view.getByRole('region', { name: zh['file.changes'] }).innerHTML).not.toMatch(/home\/user|00000000|native-chat-id/u)
    fireEvent.click(view.getByRole('tab', { name: zh['file.compare'] }))
    expect(view.container.querySelector('[data-file-comparison-picker="original"]')?.textContent).toBe('report.md')
    act(() => { window.dispatchEvent(new MessageEvent('message', { origin: window.location.origin, source: window.parent,
      data: { type: 'wangh:dsh:folder-catalog', chatId: 'chat', sessionId: SESSION,
        folders: [{ id: 'folder', name: 'patent-renamed' }] } })) })
    expect(view.container.querySelector('[data-file-comparison-picker="original"]')?.textContent).toBe('report.md')
    expect(view.container.querySelector('[data-files-path]')?.textContent).toBe('patent-renamed')
    expect(labels.getSnapshot().bySession[SESSION]?.folderRoot).toBe(folderRoot)
  } finally { await ctx.fiber.dispose() }
})

it('expands shared title-labeled directories by their virtual paths and references their original files', async () => {
  const directory = '.folder-files/.conversation-files/old-chat'
  const child = `${directory}/report.txt`
  const originalRoot = '/private/old-execution'
  const insertReference = vi.fn(() => true)
  const span = { start: 3, end: 3, draftRev: 2 }
  const { view, script, tabActions, instance } = mountBody(ROOT, undefined, {
    insertReference, inputActions: { captureInsertion: () => span } as never,
  })
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: { entries: [
    { name: 'Previous conversation', type: 'directory', path: directory, absolute_path: originalRoot, shared: true },
  ], truncated: false } }))
  const row = view.getByRole('button', { name: 'Previous conversation', expanded: false })
  fireEvent.click(view.getByRole('button', { name: `${zh['file.reference']}: Previous conversation` }))
  expect(insertReference).toHaveBeenLastCalledWith(originalRoot, true, span, 'Previous conversation')
  fireEvent.click(row)
  await act(() => script.watches.ready(`${ROOT}/${directory}`))
  expect(script.list).toHaveBeenLastCalledWith(SESSION, `${ROOT}/${directory}`, expect.any(AbortSignal))
  await act(() => script.settle({ ok: true, value: { entries: [
    { name: 'report.txt', type: 'file', path: child, absolute_path: `${originalRoot}/report.txt` },
  ], truncated: false } }))
  fireEvent.click(view.getByRole('button', { name: 'report.txt' }))
  expect(tabActions.openResource).toHaveBeenLastCalledWith(fileAddressFor(SESSION, ROOT, `${ROOT}/${child}`))
  fireEvent.click(view.getByRole('button', { name: `${zh['file.reference']}: report.txt` }))
  expect(insertReference).toHaveBeenLastCalledWith(`${originalRoot}/report.txt`, false, span, 'report.txt')
  act(() => { instance.actions.loaded(PANE, ROOT, { entries: [
    { name: 'Renamed conversation', type: 'directory', path: directory, absolute_path: originalRoot, shared: true },
  ], truncated: false }) })
  expect(view.getByRole('button', { name: 'Renamed conversation', expanded: true })).toBe(row)
  expect(view.getByRole('button', { name: 'report.txt' })).toBeTruthy()
  expect(view.container.textContent).not.toContain('old-chat')
})

it('refreshes a moved active chat in place and retires late reads from its previous folder scope', async () => {
  const binding = { chatId: 'chat', sessionId: SESSION, root: ROOT, folderId: null,
    folders: [{ id: 'folder', name: 'Research' }] }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', binding)
  const ctx = new Context()
  const labels = installWorkspaceLabels(ctx)
  const { view, script, instance } = mountBody(ROOT, undefined, {
    useWorkspaceLabels: select => select(useSyncExternalStore(listener => labels.subscribe(listener), () => labels.getSnapshot())),
  })
  try {
    const old = await act(() => script.watches.ready(ROOT))
    const body = view.container.querySelector('[data-files-root]')
    act(() => { window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, folderId: 'folder' } })) })
    expect(old.signal.aborted).toBe(true)
    expect(view.container.querySelector('[data-files-root]')).toBe(body)
    expect(instance.getSnapshot().byPane[PANE]?.tree?.root).toBe(ROOT)
    expect(view.container.querySelector('[data-files-path]')?.textContent).toBe('Research')
    await act(() => script.watches.ready(ROOT, 1))
    await act(() => script.settleLatest({ ok: true, value: { entries: [{ name: 'Shared.txt', type: 'file', path: '.folder-files/Shared.txt' }], truncated: false } }))
    await act(() => script.settle({ ok: true, value: { entries: [{ name: 'Old.txt', type: 'file' }], truncated: false } }))
    expect(view.getByRole('button', { name: 'Shared.txt' })).toBeTruthy()
    expect(view.queryByRole('button', { name: 'Old.txt' })).toBeNull()
    expect(script.list.mock.calls.map(call => [call[0], call[1]])).toEqual([[SESSION, ROOT], [SESSION, ROOT]])
  } finally { await ctx.fiber.dispose() }
})


it('shows busy feedback and a shared error toast when manual refresh fails', async () => {
  const { view, script } = mountBody()
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
  const reload = view.getByRole('button', { name: zh.reload }) as HTMLButtonElement
  fireEvent.click(reload)
  expect(reload.disabled).toBe(true)
  expect(reload.querySelector('[data-state="ongoing"]')).toBeTruthy()
  await act(() => script.settle({ ok: false, error: new RemoteError('workspace-file/not-found', 'gone', { path: ROOT }) }))
  expect(reload.disabled).toBe(false)
  expect(view.getAllByRole('alert').some(alert => alert.parentElement === document.body && alert.textContent === zh['error.notFound'])).toBe(true)
  expect(view.getByRole('button', { name: 'README.md' })).toBeTruthy()
})

it('downloads the context-menu file independently of the selected rows and allows retry', async () => {
  const management = fileManagement()
  management.downloadEntries = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined)
  const { view, script } = mountBody(ROOT, undefined, { management })
  await act(() => script.watches.ready(ROOT))
  const name = '中文 file.txt'
  await act(() => script.settle({ ok: true, value: { truncated: false, entries: [
    { name, type: 'file' }, { name: 'other.txt', type: 'file' },
  ] } }))
  const select = view.getByRole('checkbox', { name: /other\.txt/ })
  fireEvent.click(select)
  for (let attempt = 1; attempt <= 2; attempt++) {
    if (attempt === 1) fireEvent.click(view.getByRole('button', { name: zh['file.actions'] + ': ' + name }))
    else fireEvent.contextMenu(view.getByRole('button', { name }))
    fireEvent.click(view.getByRole('menuitem', { name: zh['file.download'] }))
    await waitFor(() => expect(management.downloadEntries).toHaveBeenCalledTimes(attempt))
    expect(management.downloadEntries).toHaveBeenLastCalledWith([{ path: ROOT + '/' + name, name, directory: false }], expect.any(AbortSignal))
    if (attempt === 1) expect((await view.findByRole('alert')).textContent).toBe(zh['file.downloadFailed'])
  }
  expect(view.queryByRole('alert')).toBeNull()
})

it('downloads selected directories once, keeps selection on failure, and locks batch actions until settled', async () => {
  let reject: ((error: Error) => void) | undefined
  const management = fileManagement()
  management.downloadEntries = vi.fn(() => new Promise<void>((_resolve, fail) => { reject = fail }))
  const { view, script, instance } = mountBody(ROOT, undefined, { management })
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: { truncated: false, entries: [{ name: '资料', type: 'directory' }, { name: 'report.txt', type: 'file' }] } }))
  act(() => {
    instance.actions.loaded(PANE, `${ROOT}/资料`, { truncated: false, entries: [{ name: '中文 file.txt', type: 'file' }] })
    instance.actions.toggled(PANE, `${ROOT}/资料`)
  })
  fireEvent.click(view.getByRole('checkbox', { name: zh['file.selectAll'] }))
  const download = view.getByRole('button', { name: zh['file.downloadSelected'] })
  fireEvent.click(download)
  expect(download.getAttribute('aria-busy')).toBe('true')
  expect((view.getByRole('button', { name: zh['file.trashSelected'] }) as HTMLButtonElement).disabled).toBe(true)
  expect(management.downloadEntries).toHaveBeenCalledWith([
    expect.objectContaining({ path: `${ROOT}/资料`, directory: true }),
    expect.objectContaining({ path: `${ROOT}/report.txt`, directory: false }),
  ], expect.any(AbortSignal))
  await act(async () => { reject!(new Error('offline')) })
  expect(view.getByRole('alert').textContent).toBe(zh['file.downloadFailed'])
  expect(download.getAttribute('aria-busy')).toBe('false')
  expect(view.getByText(zh['file.selectedCount'].replace('{count}', '3'))).toBeTruthy()
  management.downloadEntries = vi.fn().mockResolvedValue(undefined)
  fireEvent.click(download)
  await waitFor(() => { expect(management.downloadEntries).toHaveBeenCalledTimes(1) })
})

it('shows dotfiles after remount even when a retained tree contains an old hidden-file preference', async () => {
  const { view, script, instance, remount } = mountBody(ROOT, undefined, { management: fileManagement() })
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: { truncated: false, entries: [{ name: '.env', type: 'file' }] } }))
  const current = instance.getSnapshot()
  const pane = current.byPane[PANE]!
  const legacyTree = { ...pane.tree!, showHidden: false }
  act(() => instance.store.set({ ...current, byPane: { ...current.byPane, [PANE]: { ...pane, tree: legacyTree } } }))
  expect(names(view.container)).toEqual([`${ROOT}/.env`])
  expect(view.getAllByRole('toolbar').map(toolbar => toolbar.getAttribute('aria-label')))
    .toEqual([zh['file.sort'], zh['file.selection']])
  view.unmount()
  const back = remount()
  expect(names(back.container)).toEqual([`${ROOT}/.env`])
  fireEvent.click(back.getByRole('checkbox', { name: zh['file.selectAll'] }))
  expect(back.getByRole('button', { name: zh['file.referenceSelected'] })).toBeTruthy()
  expect(back.getByRole('button', { name: zh['file.downloadSelected'] })).toBeTruthy()
  expect(back.getByRole('button', { name: zh['file.trashSelected'] })).toBeTruthy()
})

 it('moves existing files into a folder by dragging and does not upload them', async () => {
  const management = fileManagement()
  const { view, script } = mountBody(ROOT, undefined, { management })
  await act(() => script.watches.ready(ROOT))
  await act(() => script.settle({ ok: true, value: ROOT_LEVEL }))
  const dataTransfer = { types: ['application/x-wanglab-workspace-entries'], setData: vi.fn(), effectAllowed: '', dropEffect: '' }
  fireEvent.dragStart(view.getByRole('button', { name: 'README.md' }), { dataTransfer })
  fireEvent.dragOver(view.getByRole('button', { name: 'src' }), { dataTransfer })
  expect(dataTransfer.dropEffect).toBe('move')
  fireEvent.drop(view.getByRole('button', { name: 'src' }), { dataTransfer })
  await waitFor(() => expect(management.change).toHaveBeenCalledWith(`${ROOT}/README.md`, 'move', `${ROOT}/src`, expect.any(AbortSignal)))
  expect(management.upload).not.toHaveBeenCalled()
 })

it('drops removed selections after refresh while retaining files inside collapsed directories', async () => {
  const management = fileManagement()
  const { view, script, instance } = mountBody(ROOT, undefined, { management })
  await act(() => script.watches.ready(ROOT))
  const entries = [{ name: 'fig1', type: 'directory' as const }, { name: 'old.pdf', type: 'file' as const }]
  await act(() => script.settle({ ok: true, value: { truncated: false, entries } }))
  act(() => {
    instance.actions.loaded(PANE, `${ROOT}/fig1`, { truncated: false, entries: [{ name: 'image.png', type: 'file' }] })
    instance.actions.toggled(PANE, `${ROOT}/fig1`)
  })
  fireEvent.click(view.getByRole('checkbox', { name: `${zh['file.select']}: old.pdf` }))
  fireEvent.click(view.getByRole('checkbox', { name: `${zh['file.select']}: image.png` }))
  act(() => { instance.actions.toggled(PANE, `${ROOT}/fig1`) })
  act(() => { instance.actions.loaded(PANE, ROOT, { truncated: true, entries: entries.slice(0, 1) }) })
  expect(view.getByText(zh['file.selectedCount'].replace('{count}', '2'))).toBeTruthy()
  act(() => { instance.actions.loaded(PANE, ROOT, { truncated: false, entries: entries.slice(0, 1) }) })
  fireEvent.click(view.getByRole('button', { name: zh['file.downloadSelected'] }))
  await waitFor(() => { expect(management.downloadEntries).toHaveBeenCalledWith([
    expect.objectContaining({ path: `${ROOT}/fig1/image.png` }),
  ], expect.any(AbortSignal)) })
  act(() => { instance.actions.loaded(PANE, ROOT, { truncated: false, entries: [] }) })
  expect(view.queryByText(zh['file.selectedCount'].replace('{count}', '1'))).toBeNull()
})
