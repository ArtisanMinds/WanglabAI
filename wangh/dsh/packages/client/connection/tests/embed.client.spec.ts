// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { SessionId } from '@deepseek-ai/dsh-session/types'
import { publishDshEmbeddedPromptAccepted, setDshEmbeddedTarget } from '../src/client/embed.ts'

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('materializes the matching draft and notifies the iframe parent without a separate host global', () => {
  const postMessage = vi.spyOn(window.parent, 'postMessage')
  const bound = vi.fn()
  window.addEventListener('wangh:workspace-bound', bound, { once: true })
  vi.stubGlobal('__DSH_EMBED_HOST__', undefined)
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  vi.stubGlobal('__WANGH_WORKSPACE__', { sessionId: 'current', chatId: 'draft', chatPath: '/' })
  publishDshEmbeddedPromptAccepted(SessionId('other'))
  expect(postMessage).not.toHaveBeenCalled()
  publishDshEmbeddedPromptAccepted(SessionId('current'))
  expect(bound).toHaveBeenCalledOnce()
  expect(bound.mock.calls[0]?.[0].detail.chatPath).toBe('/c/draft')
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
