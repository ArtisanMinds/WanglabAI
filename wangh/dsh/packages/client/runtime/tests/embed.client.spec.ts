import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  DSH_EMBEDDED_REBIND_MESSAGE,
  dshEmbeddedTargetMessage,
  setDshEmbeddedTarget,
} from '../src/client/embed.ts'

const parent = {} as Window
const origin = 'https://wangh.test'

function message(overrides: Record<string, unknown> = {}): Pick<MessageEvent, 'origin' | 'source' | 'data'> {
  return {
    origin,
    source: parent,
    data: {
      type: DSH_EMBEDDED_REBIND_MESSAGE,
      requestId: 'request-1',
      basePath: '/api/v1/wanglab/dsh/chats/draft-a',
      sessionId: 'session-a',
      workspaceRoot: '/workspace/user-a',
      workspace: { sessionId: 'session-a', root: '/workspace/user-a' },
      ...overrides,
    },
  }
}

describe('embedded chat target', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    const host = globalThis as typeof globalThis & Record<string, unknown>
    delete host.__DSH_BASE_PATH__
    delete host.__DSH_SESSION_ID__
    delete host.__DSH_WORKSPACE_ROOT__
    delete host.__WANGH_WORKSPACE__
  })

  it('validates and commits a same-origin parent target', () => {
    const target = dshEmbeddedTargetMessage(message(), parent, origin)
    expect(target).toEqual({
      requestId: 'request-1',
      basePath: '/api/v1/wanglab/dsh/chats/draft-a',
      sessionId: 'session-a',
      workspaceRoot: '/workspace/user-a',
      workspace: { sessionId: 'session-a', root: '/workspace/user-a' },
    })
    setDshEmbeddedTarget(target!)
    expect(globalThis).toMatchObject({
      __DSH_BASE_PATH__: target?.basePath,
      __DSH_SESSION_ID__: target?.sessionId,
      __DSH_WORKSPACE_ROOT__: target?.workspaceRoot,
      __WANGH_WORKSPACE__: target?.workspace,
    })
  })

  it.each([
    ['origin', { origin: 'https://other.test' }],
    ['source', { source: {} as Window }],
    ['body', { data: null }],
  ])('rejects a mismatched %s', (_label, replacement) => {
    expect(dshEmbeddedTargetMessage({ ...message(), ...replacement }, parent, origin)).toBeNull()
  })

  it.each([
    ['type', { type: 'other' }],
    ['request id', { requestId: '../bad' }],
    ['relative base path', { basePath: 'api/chat' }],
    ['scheme-relative base path', { basePath: '//other.test/api' }],
    ['query base path', { basePath: '/api/chat?other=1' }],
    ['fragment base path', { basePath: '/api/chat#other' }],
    ['traversal base path', { basePath: '/api/../other' }],
    ['session id', { sessionId: '../bad' }],
    ['workspace root', { workspaceRoot: '' }],
    ['workspace', { workspace: null }],
    ['workspace session', { workspace: { sessionId: 'session-b', root: '/workspace/user-a' } }],
    ['workspace root match', { workspace: { sessionId: 'session-a', root: '/workspace/user-b' } }],
  ])('rejects an invalid %s', (_label, replacement) => {
    expect(dshEmbeddedTargetMessage(message(replacement), parent, origin)).toBeNull()
  })
})
