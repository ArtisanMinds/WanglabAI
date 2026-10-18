// @vitest-environment jsdom
import { Context } from '@deepseek-ai/cordis'
import { afterEach, expect, it, vi } from 'vitest'
import { installWorkspaceLabels } from '../src/client/workspace-labels.ts'

afterEach(() => { vi.unstubAllGlobals() })

it('keeps host folder labels scoped to their session and refreshes renamed folders', async () => {
  const binding = { chatId: 'chat', sessionId: 'session', root: '/private/chat-cwd', folderId: 'folder', folders: [{ id: 'folder', name: 'Research', root: '/private/folder-id' }] }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', binding)
  const ctx = new Context()
  const labels = installWorkspaceLabels(ctx)
  const scope = JSON.stringify(['chat', 'folder'])
  expect(labels.getSnapshot().bySession.session).toEqual({ root: binding.root, label: 'Research', scope, folderId: 'folder', folderRoot: '/private/folder-id' })
  const catalog = (sessionId: string): void => { window.dispatchEvent(new MessageEvent('message', {
    origin: window.location.origin, source: window.parent,
    data: { type: 'wangh:dsh:folder-catalog', chatId: 'chat', sessionId, folders: [{ id: 'folder', name: 'Renamed', label: 'Parent / Renamed' }] },
  })) }
  catalog('other')
  expect(labels.getSnapshot().bySession.session?.label).toBe('Research')
  catalog('session')
  expect(labels.getSnapshot().bySession.session?.label).toBe('Renamed')
  expect(labels.getSnapshot().bySession.session?.scope).toBe(scope)
  expect(labels.getSnapshot().bySession.session?.folderRoot).toBe('/private/folder-id')
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, folderId: null } }))
  expect(labels.getSnapshot().bySession.session).toEqual({ root: binding.root, label: null, scope: JSON.stringify(['chat', null]), folderId: null, folderRoot: null })
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, sessionId: 'default', folderId: null } }))
  expect(labels.getSnapshot().bySession.default?.label).toBeNull()
  expect(labels.getSnapshot().bySession.session?.label).toBeNull()
  await ctx.fiber.dispose()
})

it('does not carry a folder root across a scope switch or untrusted catalog', async () => {
  const binding = { chatId: 'chat', sessionId: 'session', root: '/private/cwd', folderId: 'first',
    folders: [{ id: 'first', name: 'First', root: '/private/first' }, { id: 'second', name: 'Second' }] }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', binding)
  const ctx = new Context()
  const labels = installWorkspaceLabels(ctx)
  window.dispatchEvent(new MessageEvent('message', { origin: 'https://untrusted.test', source: window.parent,
    data: { type: 'wangh:dsh:folder-catalog', chatId: 'chat', sessionId: 'session', folders: [{ id: 'first', name: 'Wrong', root: '/wrong' }] } }))
  expect(labels.getSnapshot().bySession.session?.folderRoot).toBe('/private/first')
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, folderId: 'second' } }))
  expect(labels.getSnapshot().bySession.session?.folderRoot).toBeNull()
  await ctx.fiber.dispose()
})

it('preserves confirmed folder facts through empty and partial catalogs until the binding changes', async () => {
  const binding = { chatId: 'chat', sessionId: 'session', root: '/private/cwd', folderId: 'folder',
    folders: [{ id: 'folder', name: 'patent', root: '/private/folder' }] }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', binding)
  const ctx = new Context()
  const labels = installWorkspaceLabels(ctx)
  const catalog = (folders: { id: string; name: string }[]): void => { window.dispatchEvent(new MessageEvent('message', {
    origin: window.location.origin, source: window.parent,
    data: { type: 'wangh:dsh:folder-catalog', chatId: 'chat', sessionId: 'session', folders },
  })) }
  catalog([])
  catalog([{ id: 'unrelated', name: 'Other folder' }])
  expect(labels.getSnapshot().bySession.session).toMatchObject({ label: 'patent', folderRoot: '/private/folder', folderId: 'folder' })
  catalog([{ id: 'folder', name: 'patent-renamed' }])
  expect(labels.getSnapshot().bySession.session).toMatchObject({ label: 'patent-renamed', folderRoot: '/private/folder' })
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, folderId: 'different', folders: [] } }))
  expect(labels.getSnapshot().bySession.session).toMatchObject({ label: null, folderRoot: null, folderId: 'different' })
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, folderId: null, folders: [] } }))
  expect(labels.getSnapshot().bySession.session).toMatchObject({ label: null, folderRoot: null, folderId: null })
  await ctx.fiber.dispose()
})
