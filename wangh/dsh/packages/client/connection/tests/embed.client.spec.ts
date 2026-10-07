// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { SessionId } from '@deepseek-ai/dsh-session/types'
import { dshEmbeddedModelDirectoryScope, dshEmbeddedTargetMessage, publishDshEmbeddedPromptAccepted, setDshEmbeddedTarget } from '../src/client/embed.ts'

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('replaces the directory authority from a validated target and clears missing legacy fields', () => {
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__DSH_MODEL_DIRECTORY_CACHE_KEY__', 'old-owner')
  vi.stubGlobal('__DSH_MODEL_DIRECTORY_REVISION__', 'old-revision')
  const workspace = {
    sessionId: 'next', root: '/workspace', chatPath: '/',
    modelDirectoryCacheKey: 'next-owner', modelDirectoryRevision: 'next-revision',
  }
  const data = {
    type: 'wangh:dsh:chat-rebind', requestId: 'retarget', basePath: '/next', sessionId: 'next',
    workspaceRoot: '/workspace', modelId: 'model', workspace,
  }
  const target = dshEmbeddedTargetMessage(
    { origin: window.location.origin, source: window.parent, data }, window.parent, window.location.origin,
  )
  expect(target).not.toBeNull()
  setDshEmbeddedTarget(target!)
  expect(dshEmbeddedModelDirectoryScope()).toEqual({ cacheKey: 'next-owner', revision: 'next-revision' })
  const legacy = dshEmbeddedTargetMessage({
    origin: window.location.origin, source: window.parent,
    data: { ...data, workspace: { sessionId: 'next', root: '/workspace', chatPath: '/' } },
  }, window.parent, window.location.origin)
  setDshEmbeddedTarget(legacy!)
  expect(dshEmbeddedModelDirectoryScope()).toBeUndefined()
})

it('materializes the matching draft and notifies the iframe parent without a separate host global', () => {
  const postMessage = vi.spyOn(window.parent, 'postMessage')
  const bound = vi.fn<(event: Event) => void>()
  window.addEventListener('wangh:workspace-bound', bound, { once: true })
  vi.stubGlobal('__DSH_EMBED_HOST__', undefined)
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', { sessionId: 'current', chatId: 'draft', chatPath: '/' })
  publishDshEmbeddedPromptAccepted(SessionId('other'))
  expect(postMessage).not.toHaveBeenCalled()
  publishDshEmbeddedPromptAccepted(SessionId('current'))
  expect(bound).toHaveBeenCalledOnce()
  const event = bound.mock.calls[0]?.[0] as CustomEvent<{ chatPath: string }> | undefined
  expect(event?.detail.chatPath).toBe('/c/draft')
  expect(postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:prompt-accepted', sessionId: 'current' }, window.location.origin)
})

it.each(['/', '/api/v1/wanglab/dsh/chats/child', '/api/v1/wanglab/dsh/chats/child/'])(
  'retargets relative RPC URLs under the same origin for base %s', (basePath) => {
    const base = document.createElement('base')
    document.head.append(base)
    for (const key of ['__DSH_BASE_PATH__', '__DSH_SESSION_ID__', '__DSH_WORKSPACE_ROOT__', '__WANGH_WORKSPACE__',
      '__WANGH_CHAT_TITLE__', '__DSH_MODEL_DESCRIPTION__', '__DSH_MODEL_IDENTITY__', '__DSH_MODEL_ICON_URL__']) {
      vi.stubGlobal(key, undefined)
    }
    try {
      setDshEmbeddedTarget({ requestId: 'root-rebind', basePath, sessionId: SessionId('child'),
        workspaceRoot: '/workspace', modelId: 'test', blank: false, workspace: {} })
      const endpoint = new URL('api/remote.mux', document.baseURI)
      expect(endpoint.origin).toBe(window.location.origin)
      expect(endpoint.pathname).toBe(`${basePath.replace(/\/+$/, '')}/api/remote.mux`)
    } finally { base.remove() }
  },
)
