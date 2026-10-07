// @vitest-environment jsdom
import { Context } from '@deepseek-ai/cordis'
import { afterEach, expect, it, vi } from 'vitest'
import { installEmbeddedWorkspace } from '../src/client/embedded-workspace.ts'

const initial = { chatId: 'draft', sessionId: 'old', root: '/private', chatPath: '/',
  folderId: null, locked: false, projectId: null,
  folders: [{ id: 'folder', name: 'Child', label: 'Parent / Child' }] }

afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(window, '__WANGH_WORKSPACE__')
  Reflect.deleteProperty(window, '__DSH_BASE_PATH__')
})

it('uses the host folder selection and existing resident rebind', async () => {
  Object.assign(window, { __WANGH_WORKSPACE__: initial, __DSH_BASE_PATH__: '/api/v1/wanglab/dsh/chats/draft' })
  const next = { ...initial, sessionId: 'next', root: '/folder', folderId: 'folder' }
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => next })
  vi.stubGlobal('fetch', fetch)
  const rebound = vi.fn((event: Event): void => {
    expect((event as CustomEvent).detail).toEqual(next)
  })
  window.addEventListener('wangh:workspace-bound', rebound)
  const ctx = new Context()
  const folders = installEmbeddedWorkspace(ctx, () => 'Failed')
  await folders.select('folder')
  expect(JSON.parse(fetch.mock.calls[0]?.[1].body as string)).toEqual({ folderId: 'folder', projectId: null })
  expect(rebound).toHaveBeenCalledOnce()
  expect(folders.state.getSnapshot()).toMatchObject({ binding: { sessionId: 'next', folderId: 'folder', root: '/folder' }, pending: false })
  window.removeEventListener('wangh:workspace-bound', rebound)
  await ctx.fiber.dispose()
})

it('keeps folder metadata current but rejects another conversation catalog and locked selection', async () => {
  Object.assign(window, { __WANGH_WORKSPACE__: { ...initial, locked: true } })
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const ctx = new Context()
  const folders = installEmbeddedWorkspace(ctx, () => 'Failed')
  const catalog = (chatId: string): void => { window.dispatchEvent(new MessageEvent('message', {
    source: window.parent, origin: window.location.origin,
    data: { type: 'wangh:dsh:folder-catalog', chatId, sessionId: 'old', folders: [] },
  })) }
  catalog('other')
  expect(folders.state.getSnapshot().binding?.folders).toHaveLength(1)
  catalog('draft')
  expect(folders.state.getSnapshot().binding?.folders).toHaveLength(0)
  await folders.select('folder')
  expect(fetch).not.toHaveBeenCalled()
  await ctx.fiber.dispose()
})

it('opens the existing host folder dialog for the active unlocked conversation', async () => {
  Object.assign(window, { __WANGH_WORKSPACE__: initial })
  const postMessage = vi.spyOn(window.parent, 'postMessage').mockImplementation(() => {})
  const ctx = new Context()
  const folders = installEmbeddedWorkspace(ctx, () => 'Failed')
  folders.create()
  expect(postMessage).toHaveBeenCalledWith({
    type: 'wangh:dsh:create-folder', chatId: 'draft', sessionId: 'old',
  }, window.location.origin)
  window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: { ...initial, locked: true } }))
  folders.create()
  expect(postMessage).toHaveBeenCalledOnce()
  postMessage.mockRestore()
  await ctx.fiber.dispose()
})

it('uses the current language when a folder request fails', async () => {
  Object.assign(window, { __WANGH_WORKSPACE__: initial })
  const ctx = new Context()
  let message = 'Could not switch folders'
  const folders = installEmbeddedWorkspace(ctx, () => message)
  message = '无法切换文件夹'
  await expect(folders.select('missing')).rejects.toThrow(message)
  await ctx.fiber.dispose()
})
