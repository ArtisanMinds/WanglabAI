// @vitest-environment jsdom
import { Context } from '@deepseek-ai/cordis'
import { afterEach, expect, it, vi } from 'vitest'
import { installWorkspaceLabels } from '../src/client/workspace-labels.ts'

afterEach(() => { vi.unstubAllGlobals() })

it('keeps host folder labels scoped to their session and refreshes renamed folders', async () => {
  const binding = { chatId: 'chat', sessionId: 'session', root: '/private/folder-id', folderId: 'folder', folders: [{ id: 'folder', name: 'Research' }] }
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', binding)
  const ctx = new Context()
  const labels = installWorkspaceLabels(ctx)
  const scope = JSON.stringify(['chat', 'folder'])
  expect(labels.getSnapshot().bySession.session).toEqual({ root: binding.root, label: 'Research', scope })
  const catalog = (sessionId: string): void => { window.dispatchEvent(new MessageEvent('message', {
    origin: window.location.origin, source: window.parent,
    data: { type: 'wangh:dsh:folder-catalog', chatId: 'chat', sessionId, folders: [{ id: 'folder', name: 'Renamed', label: 'Parent / Renamed' }] },
  })) }
  catalog('other')
  expect(labels.getSnapshot().bySession.session?.label).toBe('Research')
  catalog('session')
  expect(labels.getSnapshot().bySession.session?.label).toBe('Renamed')
  expect(labels.getSnapshot().bySession.session?.scope).toBe(scope)
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, folderId: null } }))
  expect(labels.getSnapshot().bySession.session).toEqual({ root: binding.root, label: null, scope: JSON.stringify(['chat', null]) })
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...binding, sessionId: 'default', folderId: null } }))
  expect(labels.getSnapshot().bySession.default?.label).toBeNull()
  expect(labels.getSnapshot().bySession.session?.label).toBeNull()
  await ctx.fiber.dispose()
})
