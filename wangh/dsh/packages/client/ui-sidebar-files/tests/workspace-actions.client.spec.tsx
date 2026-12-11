// @vitest-environment jsdom
/** Workspace upload availability and its visible refusal share the existing menu. */
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useState } from 'react'
import type { EntrySelection } from '../src/client/WorkspaceActions.tsx'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { WorkspaceActions } from '../src/client/WorkspaceActions.tsx'
import { createWorkspaceOperations, type WorkspaceOperations } from '../src/client/workspace-ops.ts'
import { zh } from '../src/client/locales.ts'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('opens file actions beside the selected row, keeps the toolbar in place, and restores row focus', async () => {
  const onDownload = vi.fn()
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }),
    createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(), downloadEntries: vi.fn(), compare: vi.fn() }
  const t = makeTranslate(zh)
  function Fixture() {
    const [selected, setSelected] = useState<EntrySelection>()
    return <>
      <button onClick={event => { event.currentTarget.focus(); setSelected({ path: '/work/report.pdf', name: 'report.pdf', directory: false,
        rect: { left: 580, right: 604, top: 400, bottom: 424, width: 24, height: 24 } }) }}>report.pdf</button>
      <WorkspaceActions root="/work" operations={operations} scope="s" selected={selected} onDismiss={() => { setSelected(undefined) }}
        onDownload={onDownload} onTrash={vi.fn()} onDropReady={vi.fn()} refresh={vi.fn()} t={t} />
    </>
  }
  const view = render(<Fixture />)
  const trigger = view.getByRole('button', { name: 'report.pdf' })
  fireEvent.click(trigger)
  const menu = view.getByRole('menu')
  const anchor = Array.from(view.container.querySelectorAll('span')).find(node => node.style.anchorName === menu.style.positionAnchor)
  expect(anchor?.style.left).toBe('604px')
  expect(anchor?.style.top).toBe('424px')
  expect(anchor?.contains(view.getByRole('button', { name: zh['file.actions'] }))).toBe(false)
  await waitFor(() => { expect(document.activeElement).toBe(view.getByRole('menuitem', { name: zh['file.download'] })) })
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  expect(view.queryByRole('menu')).toBeNull()
  expect(document.activeElement).toBe(trigger)
  fireEvent.click(trigger)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.download'] }))
  expect(onDownload).toHaveBeenCalledWith({ path: '/work/report.pdf', name: 'report.pdf', directory: false })
  expect(view.queryByRole('menu')).toBeNull()
  await waitFor(() => { expect(document.activeElement).toBe(trigger) })
  fireEvent.click(view.getByRole('button', { name: zh['file.actions'] }))
  expect(view.getByRole('menuitem', { name: zh['file.newFile'] })).toBeTruthy()
  expect(view.queryByRole('menuitem', { name: zh['file.download'] })).toBeNull()
  fireEvent.pointerDown(document.body)
  expect(view.queryByRole('menu')).toBeNull()
})

it('captures the directory separately from the folder hierarchy before asynchronous drop collection', async () => {
  const upload = vi.fn().mockResolvedValue(undefined)
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }),
    createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload, downloadEntries: vi.fn(), compare: vi.fn() }
  const onDropReady = vi.fn()
  render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={undefined} onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={vi.fn()}
    onDropReady={onDropReady} refresh={vi.fn()} t={makeTranslate(zh)} />)
  await waitFor(() => { expect(onDropReady.mock.lastCall?.[0]).toBeTypeOf('function') })
  const accept = onDropReady.mock.lastCall![0] as (transfer: DataTransfer, directory: string) => void
  const file = new File(['synthetic'], 'test.pdf')
  let finish: ((file: File) => void) | undefined
  let listed = false
  const entry = { isFile: false, isDirectory: true, name: 'papers', createReader: () => ({
    readEntries: (done: (entries: object[]) => void) => {
      done(listed ? [] : [{ isFile: true, isDirectory: false, name: 'test.pdf', file: (done: (file: File) => void) => { finish = done } }]); listed = true
    },
  }) }
  const transfer = { items: [{ kind: 'file', webkitGetAsEntry: () => entry }], files: [] } as unknown as DataTransfer
  accept(transfer, '/work/.folder-files/target')
  await waitFor(() => { expect(finish).toBeTypeOf('function') })
  finish!(file)
  await waitFor(() => { expect(upload).toHaveBeenCalledWith('/work/.folder-files/target', file, expect.any(AbortSignal), expect.any(Function), 'papers/test.pdf') })
})

it('allows uploads for an authorized default conversation workspace', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce({ ok: true, json: async () => ({ root: '/chats/private', folderId: null, projectId: null }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ metered: false }) }))
  const operations = createWorkspaceOperations(new URL('https://chat.example/chat/'), 'failed')
  await expect(operations.binding(new AbortController().signal)).resolves.toEqual({ root: '/chats/private', uploadEnabled: true })
})

it('returns the recycle-bin id of a trash and restores it through the same entry route', async () => {
  const fetch = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => ({ action: 'trash', trash_id: 'a'.repeat(32) }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ action: 'restore' }) })
  vi.stubGlobal('fetch', fetch)
  const operations = createWorkspaceOperations(new URL('https://chat.example/chat/'), 'failed')
  const signal = new AbortController().signal
  await expect(operations.change('/work/a.md', 'trash', '', signal)).resolves.toBe('a'.repeat(32))
  await operations.restore('/work/a.md', 'a'.repeat(32), signal)
  expect(fetch).toHaveBeenNthCalledWith(2, new URL('https://chat.example/chat/_wangh/workspace/entry'), expect.objectContaining({
    body: JSON.stringify({ path: '/work/a.md', action: 'restore', trash_id: 'a'.repeat(32) }),
  }))
})

it.each([
  [{ root: '/work', uploadEnabled: false }, zh['file.uploadUnavailable']],
  [{ root: '/other', uploadEnabled: true }, zh['file.workspaceChanged']],
] as const)('explains why upload menu items cannot be used', async (binding, reason) => {
  const operations: WorkspaceOperations = { binding: async () => binding, createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(),
    upload: vi.fn(), downloadEntries: vi.fn(), compare: vi.fn() }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={undefined} onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={vi.fn()}
    onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  await waitFor(() => { expect(view.queryByText(zh['file.checkingWorkspace'])).toBeNull() })
  fireEvent.click(view.getByRole('button', { name: zh['file.actions'] }))
  await waitFor(() => { expect(view.getByText(reason)).toBeTruthy() })
  expect((view.getByRole('menuitem', { name: zh['file.upload'] }) as HTMLButtonElement).disabled).toBe(true)
  expect((view.getByRole('menuitem', { name: zh['file.uploadFolder'] }) as HTMLButtonElement).disabled).toBe(true)
})

it('keeps the synthetic shared conversation root immutable while allowing operations inside it', async () => {
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }), createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(),
    downloadEntries: vi.fn(), compare: vi.fn() }
  const selected = { path: '/work/.folder-files/.conversation-files/hash-id', name: 'Previous conversation', directory: true, shared: true,
    rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected} onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={vi.fn()}
    onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  await waitFor(() => { expect((view.getByRole('menuitem', { name: zh['file.upload'] }) as HTMLButtonElement).disabled).toBe(false) })
  expect(view.queryByRole('menuitem', { name: zh['file.rename'] })).toBeNull()
  expect(view.queryByRole('menuitem', { name: zh['file.trash'] })).toBeNull()
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.newFolder'] }))
  fireEvent.change(view.getByRole('textbox', { name: zh['file.name'] }), { target: { value: 'nested' } })
  fireEvent.click(view.getByRole('button', { name: zh['file.confirm'] }))
  await waitFor(() => { expect(operations.mkdir).toHaveBeenCalledWith('/work/.folder-files/.conversation-files/hash-id', 'nested', expect.any(AbortSignal)) })
})

it('uses shared child virtual paths for rename and displays their listed names', async () => {
  const path = '/work/.folder-files/.conversation-files/hash-id/report.txt'
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }), createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(),
    downloadEntries: vi.fn(), compare: vi.fn() }
  const selected = { path, name: 'report.txt', directory: false, rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected} onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={vi.fn()}
    onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.rename'] }))
  expect((view.getByRole('textbox', { name: zh['file.name'] }) as HTMLInputElement).value).toBe('report.txt')
  const input = view.getByRole('textbox', { name: zh['file.name'] })
  fireEvent.change(input, { target: { value: 'renamed.txt' } })
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
  fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 })
  expect(operations.change).not.toHaveBeenCalled()
  fireEvent.keyDown(input, { key: 'Enter' })
  await waitFor(() => { expect(operations.change).toHaveBeenCalledWith(path, 'rename', 'renamed.txt', expect.any(AbortSignal)) })
  expect(view.container.textContent).not.toContain('hash-id')
})

it.each([
  ['report.txt', false, 'report'],
  ['report.v2.md', false, 'report.v2'],
  ['.env', false, '.env'],
  ['README', false, 'README'],
  ['folder.v2', true, 'folder.v2'],
])('preselects the rename stem of %s only on the initial focus', async (name, directory, stem) => {
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }),
    createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(),
    downloadEntries: vi.fn(), compare: vi.fn() }
  const selected = { path: `/work/${name}`, name, directory,
    rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected}
    onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={vi.fn()} onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.rename'] }))
  const field = view.getByRole('textbox', { name: zh['file.name'] }) as HTMLInputElement
  await waitFor(() => { expect(document.activeElement).toBe(field) })
  expect(field.value.slice(field.selectionStart!, field.selectionEnd!)).toBe(stem)
  field.setSelectionRange(name.length, name.length)
  fireEvent.blur(field)
  fireEvent.focus(field)
  expect(field.selectionStart).toBe(name.length)
  expect(field.selectionEnd).toBe(name.length)
})

it('hands a menu trash to the owner without a confirmation dialog', () => {
  const change = vi.fn()
  const onTrash = vi.fn()
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }),
    createFile: vi.fn(), mkdir: vi.fn(), change, restore: vi.fn(), upload: vi.fn(), downloadEntries: vi.fn(), compare: vi.fn() }
  const selected = { path: '/work/report.md', name: 'report.md', directory: false,
    rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected}
    onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={onTrash} onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.trash'] }))
  expect(onTrash).toHaveBeenCalledWith(selected)
  expect(view.queryByRole('dialog')).toBeNull()
  expect(change).not.toHaveBeenCalled()
})

it('downloads multiple entries through one scoped ZIP request and one browser handoff', async () => {
  vi.useFakeTimers()
  const createObjectURL = vi.fn(() => 'blob:workspace-archive')
  const revokeObjectURL = vi.fn()
  class DownloadURL extends URL { static override createObjectURL = createObjectURL; static override revokeObjectURL = revokeObjectURL }
  vi.stubGlobal('URL', DownloadURL)
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const blob = new Blob(['ZIP'])
  const fetch = vi.fn().mockResolvedValue({ ok: true, blob: async () => blob })
  vi.stubGlobal('fetch', fetch)
  try {
    const operations = createWorkspaceOperations(new URL('https://chat.example/chat/'), 'failed')
    const entries = [{ path: '/work/中文 目录', name: '中文 目录', directory: true }, { path: '/work/b.txt', name: 'b.txt', directory: false }]
    await operations.downloadEntries(entries, new AbortController().signal)
    expect(fetch).toHaveBeenCalledOnce()
    expect(fetch).toHaveBeenCalledWith(new URL('https://chat.example/chat/_wangh/workspace/archive'), expect.objectContaining({
      method: 'POST', credentials: 'same-origin', body: JSON.stringify({ entries: entries.map(({ path, name }) => ({ path, name })) }),
    }))
    expect(createObjectURL).toHaveBeenCalledWith(blob)
    expect(click).toHaveBeenCalledOnce()
    expect(document.querySelector('a[download]')).toBeNull()
    vi.advanceTimersByTime(60_000)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:workspace-archive')
  } finally { click.mockRestore(); vi.useRealTimers() }
})

it('checks a single file then hands its original authenticated URL to the browser', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true })
  vi.stubGlobal('fetch', fetch)
  const links: string[] = []
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { links.push(this.href) })
  try {
    const operations = createWorkspaceOperations(new URL('https://chat.example/chat/'), 'failed')
    await operations.downloadEntries([{ path: '/work/中文 file.txt', name: '中文 file.txt', directory: false }], new AbortController().signal)
    const url = new URL('https://chat.example/chat/_wangh/workspace/download')
    url.searchParams.set('path', '/work/中文 file.txt')
    expect(fetch).toHaveBeenCalledWith(url.href, expect.objectContaining({ method: 'HEAD', credentials: 'same-origin' }))
    expect(links).toEqual([url.href])
  } finally { click.mockRestore() }
})

it('does not start the previous chat download when the embedded conversation changes during HEAD', async () => {
  vi.stubGlobal('__DSH_BASE_PATH__', '/chat/a')
  vi.stubGlobal('fetch', vi.fn(async () => {
    vi.stubGlobal('__DSH_BASE_PATH__', '/chat/b')
    return { ok: true }
  }))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  try {
    const operations = createWorkspaceOperations(new URL('https://chat.example/chat/a/'), 'failed')
    await expect(operations.downloadEntries([{ path: 'report.pdf', name: 'report.pdf', directory: false }], new AbortController().signal)).rejects.toThrow('failed')
    expect(click).not.toHaveBeenCalled()
  } finally { click.mockRestore() }
})

it('recognizes an old executor without handing an error response to the browser as a ZIP', async () => {
  const { WorkspaceUpdatingError } = await import('../src/client/workspace-ops.ts')
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, json: async () => ({ detail: { code: 'workspace-updating' } }) }))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  try {
    const operations = createWorkspaceOperations(new URL('https://chat.example/chat/'), 'failed')
    await expect(operations.downloadEntries([{ path: '/work/folder', name: 'folder', directory: true }], new AbortController().signal))
      .rejects.toBeInstanceOf(WorkspaceUpdatingError)
    expect(click).not.toHaveBeenCalled()
  } finally { click.mockRestore() }
})

 it('browses a destination with the shared folder menu and moves without renaming', async () => {
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }), createFile: vi.fn(), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(),
    downloadEntries: vi.fn(), compare: vi.fn() }
  const onBrowse = vi.fn()
  const selected = { path: '/work/report.txt', name: 'report.txt', directory: false,
    rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected} onDismiss={vi.fn()} onDownload={vi.fn()} onTrash={vi.fn()}
    onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} onBrowse={onBrowse}
    directories={[{ path: '/work/papers', name: 'papers', parent: '/work' }]} />)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.move'] }))
  fireEvent.click(view.getByRole('button', { name: 'papers' }))
  expect(onBrowse).toHaveBeenCalledWith('/work/papers')
  fireEvent.click(view.getByRole('button', { name: zh['file.moveHere'] }))
  await waitFor(() => expect(operations.change).toHaveBeenCalledWith('/work/report.txt', 'move', '/work/papers', expect.any(AbortSignal)))
 })


it('reads the binding and quota concurrently while preserving upload capacity', async () => {
  let finish: (value: unknown) => void = () => {}
  const fetch = vi.fn().mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce({ ok: true, json: async () => ({ metered: true, available_bytes: 42 }) })
  vi.stubGlobal('fetch', fetch)
  const operations = createWorkspaceOperations(new URL('https://chat.example/chat/'), 'failed')
  const pending = operations.binding(new AbortController().signal)
  expect(fetch).toHaveBeenCalledTimes(2)
  finish({ ok: true, json: async () => ({ root: '/work' }) })
  await expect(pending).resolves.toEqual({ root: '/work', uploadEnabled: true, availableBytes: 42 })
})
