// @vitest-environment jsdom
/** Workspace upload availability and its visible refusal share the existing menu. */
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { WorkspaceActions } from '../src/client/WorkspaceActions.tsx'
import { createWorkspaceOperations, type WorkspaceOperations } from '../src/client/workspace-ops.ts'
import { zh } from '../src/client/locales.ts'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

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
  const operations: WorkspaceOperations = { binding: async () => binding, mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(),
    upload: vi.fn(), download: () => '', compare: vi.fn() }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={undefined} onDismiss={vi.fn()} onTrash={vi.fn()}
    onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  await waitFor(() => { expect(view.queryByText(zh['file.checkingWorkspace'])).toBeNull() })
  fireEvent.click(view.getByRole('button', { name: zh['file.uploadAttachments'] }))
  await waitFor(() => { expect(view.getByText(reason)).toBeTruthy() })
  expect((view.getByRole('menuitem', { name: zh['file.upload'] }) as HTMLButtonElement).disabled).toBe(true)
  expect((view.getByRole('menuitem', { name: zh['file.uploadFolder'] }) as HTMLButtonElement).disabled).toBe(true)
})

it('keeps the synthetic shared conversation root immutable while allowing operations inside it', async () => {
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(),
    download: () => '', compare: vi.fn() }
  const selected = { path: '/work/.folder-files/.conversation-files/hash-id', name: 'Previous conversation', directory: true, shared: true,
    rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected} onDismiss={vi.fn()} onTrash={vi.fn()}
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
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }), mkdir: vi.fn(), change: vi.fn(), restore: vi.fn(), upload: vi.fn(),
    download: () => '', compare: vi.fn() }
  const selected = { path, name: 'report.txt', directory: false, rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected} onDismiss={vi.fn()} onTrash={vi.fn()}
    onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.rename'] }))
  expect((view.getByRole('textbox', { name: zh['file.name'] }) as HTMLInputElement).value).toBe('report.txt')
  fireEvent.change(view.getByRole('textbox', { name: zh['file.name'] }), { target: { value: 'renamed.txt' } })
  fireEvent.click(view.getByRole('button', { name: zh['file.confirm'] }))
  await waitFor(() => { expect(operations.change).toHaveBeenCalledWith(path, 'rename', 'renamed.txt', expect.any(AbortSignal)) })
  expect(view.container.textContent).not.toContain('hash-id')
})

it('hands a menu trash to the owner without a confirmation dialog', () => {
  const change = vi.fn()
  const onTrash = vi.fn()
  const operations: WorkspaceOperations = { binding: async () => ({ root: '/work', uploadEnabled: true }),
    mkdir: vi.fn(), change, restore: vi.fn(), upload: vi.fn(), download: () => '', compare: vi.fn() }
  const selected = { path: '/work/report.md', name: 'report.md', directory: false,
    rect: { left: 0, top: 0, right: 30, bottom: 20, width: 30, height: 20 } }
  const view = render(<WorkspaceActions root="/work" operations={operations} scope="s" selected={selected}
    onDismiss={vi.fn()} onTrash={onTrash} onDropReady={vi.fn()} refresh={vi.fn()} t={makeTranslate(zh)} />)
  fireEvent.click(view.getByRole('menuitem', { name: zh['file.trash'] }))
  expect(onTrash).toHaveBeenCalledWith(selected)
  expect(view.queryByRole('dialog')).toBeNull()
  expect(change).not.toHaveBeenCalled()
})
