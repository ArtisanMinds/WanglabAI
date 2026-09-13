import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  DSH_EMBEDDED_REBIND_MESSAGE,
  DSH_EMBEDDED_PROMPT_ACCEPTED_MESSAGE,
  dshEmbeddedChatTitle,
  dshEmbeddedChatTitleMessage,
  dshInjectedSessionBlank,
  dshEmbeddedTargetMessage,
  setDshEmbeddedChatTitle,
  setDshEmbeddedTarget,
  publishDshEmbeddedPromptAccepted,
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
      modelId: 'model-a',
      workspace: { sessionId: 'session-a', root: '/workspace/user-a', chatPath: '/c/chat-a' },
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
    delete host.__DSH_MODEL_IDENTITY__
    delete host.__DSH_MODEL_ICON_URL__
    delete host.__DSH_MODEL_ICON_BY_ID__
    delete host.__WANGH_CHAT_TITLE__
    delete host.__DSH_EMBED_HOST__
  })

  it('validates and commits a same-origin parent target', () => {
    const target = dshEmbeddedTargetMessage(message(), parent, origin)
    expect(target).toEqual({
      requestId: 'request-1',
      basePath: '/api/v1/wanglab/dsh/chats/draft-a',
      sessionId: 'session-a',
      workspaceRoot: '/workspace/user-a',
      modelId: 'model-a',
      blank: false,
      workspace: { sessionId: 'session-a', root: '/workspace/user-a', chatPath: '/c/chat-a' },
    })
    expect(setDshEmbeddedTarget(target!)).toBe(true)
    expect(setDshEmbeddedTarget(target!)).toBe(false)
    const nextSession = dshEmbeddedTargetMessage(message({
      sessionId: 'session-b',
      workspaceRoot: '/workspace/b',
      workspace: { sessionId: 'session-b', root: '/workspace/b', chatPath: '/c/chat-a' },
    }), parent, origin)
    expect(setDshEmbeddedTarget(nextSession!)).toBe(true)
    expect(globalThis).toMatchObject({
      __DSH_BASE_PATH__: nextSession?.basePath,
      __DSH_SESSION_ID__: nextSession?.sessionId,
      __DSH_WORKSPACE_ROOT__: nextSession?.workspaceRoot,
      __WANGH_WORKSPACE__: nextSession?.workspace,
      __DSH_MODEL_IDENTITY__: { provider: 'wangh', model: 'model-a', name: 'model-a' },
    })
  })

  it('marks an unmaterialized host draft as blank', () => {
    const target = dshEmbeddedTargetMessage(message({
      workspace: { sessionId: 'session-a', root: '/workspace/user-a', chatPath: '/' },
    }), parent, origin)
    expect(target?.blank).toBe(true)
  })

  it('reads the initial host draft state from the injected workspace', () => {
    const host = globalThis as typeof globalThis & Record<string, unknown>
    host.__WANGH_WORKSPACE__ = { chatPath: '/' }
    expect(dshInjectedSessionBlank()).toBe(true)
    host.__WANGH_WORKSPACE__ = { chatPath: '/c/chat-a' }
    expect(dshInjectedSessionBlank()).toBe(false)
    delete host.__WANGH_WORKSPACE__
    expect(dshInjectedSessionBlank()).toBeUndefined()
  })

  it('materializes once and publishes activity for each accepted prompt in the active conversation', () => {
    const postMessage = vi.fn()
    const dispatchEvent = vi.fn()
    const parentWindow = { postMessage }
    const frameWindow = {
      parent: parentWindow,
      location: { origin },
      dispatchEvent,
    }
    vi.stubGlobal('window', frameWindow)
    const host = globalThis as typeof globalThis & Record<string, unknown>
    host.__DSH_EMBEDDED__ = true
    host.__DSH_EMBED_HOST__ = parentWindow
    host.__WANGH_WORKSPACE__ = {
      chatId: 'draft-a',
      sessionId: 'session-a',
      chatPath: '/',
    }
    frameWindow.parent = frameWindow as never
    publishDshEmbeddedPromptAccepted('session-a' as never)
    publishDshEmbeddedPromptAccepted('session-a' as never)
    publishDshEmbeddedPromptAccepted('another-session' as never)

    expect(host.__WANGH_WORKSPACE__).toMatchObject({ chatPath: '/c/draft-a' })
    expect(dispatchEvent).toHaveBeenCalledOnce()
    expect(postMessage).toHaveBeenCalledTimes(2)
    expect(postMessage).toHaveBeenCalledWith({
      type: DSH_EMBEDDED_PROMPT_ACCEPTED_MESSAGE,
      sessionId: 'session-a',
    }, origin)
  })

  it('carries the OpenWebUI title across a resident chat rebind', () => {
    const target = dshEmbeddedTargetMessage(message({ chatTitle: '  Generated title  ' }), parent, origin)
    expect(target?.chatTitle).toBe('Generated title')
    setDshEmbeddedTarget(target!)
    expect(dshEmbeddedChatTitle()).toBe('Generated title')
  })

  it('accepts title updates only for the current same-origin session', () => {
    const host = globalThis as typeof globalThis & Record<string, unknown>
    host.__DSH_SESSION_ID__ = 'session-a'
    const update = (title: unknown, sessionId = 'session-a') => ({
      origin,
      source: parent,
      data: { type: 'wangh:dsh:chat-title', sessionId, title },
    })
    expect(dshEmbeddedChatTitleMessage(update('Generated title'), parent, origin))
      .toEqual({ title: 'Generated title' })
    expect(dshEmbeddedChatTitleMessage(update('Other', 'session-b'), parent, origin)).toBeNull()

    setDshEmbeddedChatTitle('New Chat')
    expect(dshEmbeddedChatTitle()).toBeUndefined()
  })

  it('does not expose numeric placeholder titles in the embedded header', () => {
    const target = dshEmbeddedTargetMessage(message({ chatTitle: '25' }), parent, origin)
    expect(target?.chatTitle).toBeUndefined()
    setDshEmbeddedTarget(target!)
    expect(dshEmbeddedChatTitle()).toBeUndefined()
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
    ['model id', { modelId: '' }],
    ['workspace', { workspace: null }],
    ['workspace session', { workspace: { sessionId: 'session-b', root: '/workspace/user-a' } }],
    ['workspace root match', { workspace: { sessionId: 'session-a', root: '/workspace/user-b' } }],
  ])('rejects an invalid %s', (_label, replacement) => {
    expect(dshEmbeddedTargetMessage(message(replacement), parent, origin)).toBeNull()
  })
})
