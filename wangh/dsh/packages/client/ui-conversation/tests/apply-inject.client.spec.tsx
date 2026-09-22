// @vitest-environment jsdom
// apply inject factories exercised end to end against the terminal thin
// API: the strict session API (views triple, draft mirror), the
// provide-channel input face (machine-sink submit choreography incl.
// transactional clear + failure retention), the resident API (selectWorkspace
// draft carrying), the composer-bar stop face, openDetails = select action +
// layout orchestration, and the closeDetails details API. Complements
// chat-apply.spec.tsx (registration) and selection-survival.spec.tsx (store
// axis). History opening is NOT an inject concern — the runtime sessions
// service opens on watch (sessions-service.spec.ts owns that behavior).
//
// The inject APIs are read off the ledger entries deliberately (typed at
// this spec's own contract): these cases pin factory choreography the UI
// guards would mask. Rendering-path acceptance lives in
// chat-toolview-slot.spec.tsx.

import { describe, expect, it, vi } from 'vitest'
import { SlotTestRuntime, usePinnedBrowserLanguages, stubSettingsScope } from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionBehaviorOverrides } from '@deepseek-ai/dsh-client-test-runtime'
import { LocaleRuntime } from '@deepseek-ai/dsh-client-locale/client'
import { AttachmentId } from '@deepseek-ai/dsh-attachment'
import { dshInjectedSessionId } from '@deepseek-ai/dsh-client-runtime/client'
import type { ISession, SessionId, SnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import { apply, inject } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type {
  ChatViewInjected, ComposerBarInjected, ConversationInjected, ConversationSessionHeaderInjected,
  ConversationSessionInjected, DetailsInjected,
} from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { createChatStore } from '../src/client/stores.ts'
import type { DraftFileAttachment } from '../src/client/contract/attachments.ts'
import type { InputState } from '../src/client/input/contract.ts'
import type { TokenSpan } from '@deepseek-ai/dsh-client-ui-input-trigger/client'
import type { StatsLineProps } from '../src/client/chat/StatsLine.tsx'
import type {
  TerminalDockInjected, WorkspaceBindingState, WorkspaceSelection,
} from '../src/client/contract/slots.ts'

// The service reads its initial locale from the browser; these specs assert
// the shipped Chinese copy, so they state the browser they assume.
usePinnedBrowserLanguages('zh-CN')

const ROOT = 'root-1' as SessionId

type ChatInstance = ReturnType<ReturnType<typeof createChatStore>['create']>
type ChatActions = ChatInstance['actions']

/** ISession verb mocks, typed against the production face (['prompt'] etc. keep vitest mock ergonomics). */
function sessionFakeFor() {
  return {
    open: vi.fn(() => Promise.resolve()),
    loadOlder: vi.fn<ISession['loadOlder']>(() => Promise.resolve()),
    prompt: vi.fn<ISession['prompt']>(() => Promise.resolve({ ok: true, value: { accepted: true } })),
    cancel: vi.fn<ISession['cancel']>(() => Promise.resolve({ ok: true, value: { accepted: true } })),
    command: vi.fn<ISession['command']>(() => Promise.resolve({ ok: true, value: { matched: true } })),
  } satisfies SessionBehaviorOverrides
}

async function bench(embedded = false) {
  if (embedded) {
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    vi.stubGlobal('__DSH_BASE_PATH__', '/candidate/chats/source')
    vi.stubGlobal('__DSH_SESSION_ID__', ROOT)
    vi.stubGlobal('__DSH_WORKSPACE_ROOT__', '/proj')
    vi.stubGlobal('__WANGH_WORKSPACE__', {
      projectId: null, root: '/proj', locked: true, chatId: 'source', chatPath: '/c/source',
      sessionId: ROOT, folders: [],
    })
  }
  const runtime = await SlotTestRuntime.create()
  runtime.provide('connection', { api: { settings: {} }, isLoopback: false })
  // The plugin injects both; these specs exercise no settings path.
  runtime.provide('remote', { $on: () => () => {} })
  runtime.provide('settingsScope', { bind: () => stubSettingsScope().scope } as never)
  const sessionFake = sessionFakeFor()
  await runtime.sessions.add({
    id: ROOT,
    summary: { title: 'R', displayTitle: 'R', cwd: '/proj' },
    session: sessionFake,
  })
  const layoutFake = {
    openDetails: vi.fn(),
    closeDetails: vi.fn(),
    openTerminal: vi.fn(),
    closeTerminal: vi.fn(),
  }
  runtime.provide('layout', layoutFake)
  const locale = new LocaleRuntime(runtime.ctx)
  runtime.provide('locale', locale)
  runtime.slots.installLocale(locale)

  // The AppFrame role: the conversation-package slots must be declared by a
  // live entry before apply can contribute into them.
  await runtime.root.declare({
    'conversation': { kind: 'single', scope: 'session-maybe' },
    'details': { kind: 'single', scope: 'session' },
    'shell.bottom': { kind: 'single', scope: 'session-maybe' },
  }, (_p: { renderSlot?: unknown }) => null)

  const feature = await runtime.mount({ inject: [...inject], apply })

  // The host face (store resolution) exists only inside the installed
  // renderer, so materialize it the way the shell does.
  runtime.renderRoot()
  const entryOf = (key: 'conversation' | 'conversation.session' | 'conversation.session.header' | 'conversation.session.header.utilities' | 'conversation.composer.bar' | 'conversation.view' | 'details' | 'shell.bottom') =>
    runtime.slots.entries(key)[0]!
  /** Resolve store instance + call the inject the way the outlet would. */
  const conversationApi = (id: SessionId) => {
    const entry = entryOf('conversation.session')
    const instance = runtime.storeOf('conversation.session', id) as ChatInstance
    const injected = (entry.inject as unknown as (sessionId: SessionId, actions: ChatActions) => ConversationSessionInjected)(
      id, instance.actions)
    return { instance, injected }
  }
  const conversationHeaderApi = (id: SessionId) => {
    const entry = entryOf('conversation.session.header')
    const instance = runtime.storeOf('conversation.session.header', id) as ChatInstance
    const injected = (entry.inject as unknown as (sessionId: SessionId, actions: ChatActions) => ConversationSessionHeaderInjected)(
      id, instance.actions)
    return { instance, injected }
  }
  const residentApi = (id: SessionId | undefined) => {
    const entry = entryOf('conversation')
    return (entry.inject as unknown as (sessionId: SessionId | undefined) => ConversationInjected)(id)
  }
  const composerApi = (id: SessionId | undefined) => {
    const entry = entryOf('conversation.composer.bar')
    return (entry.inject as unknown as (sessionId: SessionId | undefined) => ComposerBarInjected)(id)
  }
  const workspaceUtilityApi = (id: SessionId) => {
    const entry = entryOf('conversation.session.header.utilities')
    const instance = runtime.storeOf('conversation.session.header.utilities', id) as ChatInstance
    return (entry.inject as unknown as (
      sessionId: SessionId,
      actions: ChatActions,
    ) => { openWorkspace(): void; openTerminal(): void })(id, instance.actions)
  }
  const workspacePickerApi = () => {
    const entry = runtime.slots.entries('conversation.hero.workspace')[0]!
    return (entry.inject as unknown as () => {
      bindWorkspace(selection: WorkspaceSelection): Promise<WorkspaceBindingState>
      createFolder(): void
      hooks: { workspaceBinding: SnapshotStore<WorkspaceBindingState | null> }
    })()
  }
  /** Same resolution for the chat entry riding the view ring. */
  const chatViewApi = (id: SessionId) => {
    const entry = entryOf('conversation.view')
    const instance = runtime.storeOf('conversation.view', id) as ChatInstance
    const injected = (entry.inject as unknown as (sessionId: SessionId, actions: ChatActions) => ChatViewInjected)(
      id, instance.actions)
    return { instance, injected }
  }
  /** Materialize the input provide contribution the way the runtime does. */
  const inputApi = (id: SessionId) => {
    const info = runtime.sessions.provideInfo(id)!
    const state = info.hooks['input'] as {
      getSnapshot: () => InputState
      subscribe: (fn: () => void) => () => void
    }
    const actions = info.props['inputActions'] as {
      setDraft: (text: string) => void
      submit: () => void
    }
    return { state, actions }
  }
  return {
    runtime, feature, slots: runtime.slots, entryOf,
    conversationApi, conversationHeaderApi, residentApi, composerApi, workspaceUtilityApi, workspacePickerApi,
    chatViewApi, inputApi,
    sessionFake, layoutFake,
  }
}

describe('conversation slot inject API', () => {
  it('shares authenticated paste preferences across composers and disposes their listener', async () => {
    const b = await bench(true)
    const preferences = b.composerApi(ROOT).hooks.pastePreferences
    const send = (data: object, origin = window.location.origin, source: MessageEventSource = window) => {
      window.dispatchEvent(new MessageEvent('message', {
        origin, source, data: { type: 'wangh:dsh:preferences', ...data },
      }))
    }
    try {
      expect(b.composerApi(undefined).hooks.pastePreferences).toBe(preferences)
      expect(preferences.getSnapshot()).toEqual({ enabled: true, characterLimit: 1000 })
      send({ largeTextAsFile: false, pastedTextCharacterLimit: 2048 })
      expect(preferences.getSnapshot()).toEqual({ enabled: false, characterLimit: 2048 })
      const snapshot = preferences.getSnapshot()
      send({ largeTextAsFile: false, pastedTextCharacterLimit: 2048 })
      expect(preferences.getSnapshot()).toBe(snapshot)
      send({ largeTextAsFile: true, pastedTextCharacterLimit: 10 }, 'https://untrusted.example')
      send({ largeTextAsFile: true, pastedTextCharacterLimit: 10 }, window.location.origin, {} as Window)
      expect(preferences.getSnapshot()).toBe(snapshot)
      send({ largeTextAsFile: true, pastedTextCharacterLimit: 2048.9 })
      expect(preferences.getSnapshot()).toEqual({ enabled: true, characterLimit: 2048 })
      send({ largeTextAsFile: true, pastedTextCharacterLimit: 0 })
      expect(preferences.getSnapshot().characterLimit).toBe(1)
      send({ largeTextAsFile: true, pastedTextCharacterLimit: 2_000_000 })
      expect(preferences.getSnapshot().characterLimit).toBe(1_000_000)
      send({ largeTextAsFile: false, pastedTextCharacterLimit: Number.NaN })
      expect(preferences.getSnapshot()).toEqual({ enabled: false, characterLimit: 1000 })
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
    send({ largeTextAsFile: true, pastedTextCharacterLimit: 2000 })
    expect(preferences.getSnapshot()).toEqual({ enabled: false, characterLimit: 1000 })
  })

  it('loads complete turn usage through the existing billing request and rejects invalid counters', async () => {
    const b = await bench(true)
    const receipt = {
      state: 'settled', turn: 1, turnCost: '0.06', turnCosts: { '1': '0.06' },
      conversationCost: '0.07', currency: 'CNY',
      conversationUsage: {
        uncachedInputTokens: 82277, cacheReadTokens: 15488, cacheWriteTokens: 0,
        outputTokens: 8224, totalTokens: 105989,
      },
      turnUsages: { '1': {
        uncachedInputTokens: 82030, cacheReadTokens: 15488, cacheWriteTokens: 0,
        outputTokens: 8214, totalTokens: 105732,
      } },
    }
    const fetchMock = vi.fn().mockResolvedValue(Response.json(receipt))
    vi.stubGlobal('fetch', fetchMock)
    try {
      const entry = b.runtime.slots.entries('conversation.composer.dock').find(item => item.options.id === 'stats')!
      const { loadBilling } = (entry.inject as unknown as () => Pick<StatsLineProps, 'loadBilling'>)()
      const signal = new AbortController().signal
      await expect(loadBilling!(signal)).resolves.toEqual(receipt)
      expect(fetchMock).toHaveBeenCalledExactlyOnceWith('/candidate/chats/source/_wangh/billing', {
        credentials: 'same-origin', headers: { Accept: 'application/json' }, signal,
      })
      fetchMock.mockResolvedValueOnce(Response.json({ ...receipt, turnUsages: {
        '1': { ...receipt.turnUsages['1'], cacheReadTokens: -1 },
      } }))
      await expect(loadBilling!(signal)).rejects.toThrow('Invalid billing response')
      fetchMock.mockResolvedValueOnce(Response.json({ ...receipt,
        conversationUsage: { ...receipt.conversationUsage, totalTokens: 1 },
      }))
      await expect(loadBilling!(signal)).rejects.toThrow('Invalid billing response')
      fetchMock.mockResolvedValueOnce(Response.json({ ...receipt, turnUsages: undefined }))
      await expect(loadBilling!(signal)).resolves.toEqual({ ...receipt, turnUsages: undefined })
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('opens the host folder dialog for an unlocked draft without calling a workspace mutation', async () => {
    const b = await bench(true)
    const parent = { postMessage: vi.fn() }
    const fetchMock = vi.fn()
    vi.stubGlobal('__DSH_EMBED_HOST__', parent)
    vi.stubGlobal('fetch', fetchMock)
    try {
      const picker = b.workspacePickerApi()
      picker.createFolder()
      expect(parent.postMessage).not.toHaveBeenCalled()
      const current = picker.hooks.workspaceBinding.getSnapshot()!
      window.dispatchEvent(new CustomEvent('wangh:workspace-bound', {
        detail: { ...current, locked: false, chatPath: '/' },
      }))
      picker.createFolder()
      expect(parent.postMessage).toHaveBeenCalledExactlyOnceWith({
        type: 'wangh:dsh:create-folder', chatId: 'source', sessionId: ROOT,
      }, window.location.origin)
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('syncs native folder names without reconnecting or changing the active workspace', async () => {
    const b = await bench(true)
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    try {
      const picker = b.workspacePickerApi()
      const initial = { ...picker.hooks.workspaceBinding.getSnapshot()!, folderId: 'folder-a', label: 'Old name' }
      window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: initial }))
      const reconnect = vi.fn()
      b.runtime.ctx.on('runtime/rebind-embedded-target', reconnect)
      const folders = [{ id: 'folder-a', name: 'Renamed', parentId: null, projectId: null }]
      const data = { type: 'wangh:dsh:folder-catalog', chatId: 'source', sessionId: ROOT, folders }
      const send = (value: unknown, origin = window.location.origin, source: MessageEventSource = window.parent) => {
        window.dispatchEvent(new MessageEvent('message', { data: value, origin, source }))
      }
      send(data)
      expect(picker.hooks.workspaceBinding.getSnapshot()).toEqual({ ...initial, folders, label: 'Renamed' })
      const accepted = picker.hooks.workspaceBinding.getSnapshot()
      send({ ...data, folders: [] }, 'https://unrelated.example')
      send({ ...data, folders: [] }, window.location.origin, {} as Window)
      send({ ...data, chatId: 'another-chat', folders: [] })
      send({ ...data, sessionId: 'old-session', folders: [] })
      send({ ...data, folders: [{ id: 'invalid' }] })
      expect(picker.hooks.workspaceBinding.getSnapshot()).toBe(accepted)
      expect(fetchMock).not.toHaveBeenCalled()
      expect(reconnect).not.toHaveBeenCalled()
      expect(b.layoutFake.closeDetails).not.toHaveBeenCalled()
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('clears queued panels and ignores a late folder selection after deletion', async () => {
    const b = await bench(true)
    const response = Promise.withResolvers<Response>()
    const fetchMock = vi.fn(() => response.promise)
    vi.stubGlobal('fetch', fetchMock)
    try {
      const picker = b.workspacePickerApi()
      const selection = picker.bindWorkspace({ folderId: 'deleted-folder', projectId: null })
      const rejected = expect(selection).rejects.toMatchObject({ name: 'AbortError' })
      const send = (data: unknown) => window.dispatchEvent(new MessageEvent('message', {
        data, origin: window.location.origin, source: window.parent,
      }))
      send({ type: 'wangh:dsh:open-panel', panel: 'workspace' })
      send({ type: 'wangh:dsh:reset-workspace', chatId: 'unrelated', sessionId: ROOT })
      expect(b.layoutFake.closeDetails).not.toHaveBeenCalled()
      send({ type: 'wangh:dsh:reset-workspace', chatId: 'source', sessionId: ROOT })
      expect(b.layoutFake.closeDetails).toHaveBeenCalledOnce()
      expect(b.layoutFake.closeTerminal).toHaveBeenCalledOnce()

      const nextId = 'new-draft-session' as SessionId
      const next: WorkspaceBindingState = {
        projectId: null, root: '/workspace/new-draft', locked: false, chatId: 'new-draft',
        chatPath: '/', sessionId: nextId, folderId: null, folders: [],
      }
      vi.stubGlobal('__DSH_SESSION_ID__', nextId)
      vi.stubGlobal('__WANGH_WORKSPACE__', next)
      window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: next }))
      await b.runtime.sessions.add({ id: nextId })
      b.workspaceUtilityApi(nextId)
      await b.runtime.sessions.setCurrent(nextId)
      const reconnect = vi.fn()
      b.runtime.ctx.on('runtime/rebind-embedded-target', reconnect)
      response.resolve(Response.json({
        ...next, chatId: 'source', sessionId: 'old-folder-session', folderId: 'deleted-folder',
        root: '/workspace/deleted-folder', label: 'Deleted folder',
      }))
      await rejected
      expect(picker.hooks.workspaceBinding.getSnapshot()).toEqual(next)
      expect(b.layoutFake.openDetails).not.toHaveBeenCalled()
      expect(reconnect).not.toHaveBeenCalled()
    } finally {
      response.resolve(Response.json({}))
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('shows a rejected permission command in the composer notice', async () => {
    const b = await bench()
    try {
      b.sessionFake.command.mockResolvedValueOnce({
        ok: false,
        error: {
          code: 'terminal-permission-active',
          message: 'Close the workspace terminals before changing permissions',
          details: {},
        },
      })
      const composer = b.composerApi(ROOT)
      expect(composer.command).toBeDefined()
      expect(await composer.command!('/permission read-only')).toBe(false)
      expect(composer.hooks.notices.getSnapshot()).toMatchObject({
        level: 'error', text: 'Close the workspace terminals before changing permissions',
      })
    } finally {
      await b.runtime.dispose()
    }
  })

  it('opens Files after the new utility mounts before workspace activation settles', async () => {
    const postMessage = vi.fn()
    const parent = { postMessage } as unknown as Window
    const initial = {
      projectId: null, root: '/proj', locked: false, chatPath: '/',
      sessionId: ROOT, folders: [],
    }
    const nextId = 'next-workspace-session' as SessionId
    vi.stubGlobal('parent', parent)
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    vi.stubGlobal('__DSH_BASE_PATH__', '/candidate/draft')
    vi.stubGlobal('__DSH_SESSION_ID__', ROOT)
    vi.stubGlobal('__DSH_WORKSPACE_ROOT__', initial.root)
    vi.stubGlobal('__WANGH_WORKSPACE__', initial)
    const fetchMock = vi.fn(async () => Response.json({ ...initial, sessionId: nextId, root: '/proj/src' }))
    vi.stubGlobal('fetch', fetchMock)
    const b = await bench()
    postMessage.mockClear()
    const mounted = Promise.withResolvers<undefined>()
    const activation = Promise.withResolvers<undefined>()
    const returnActivation = Promise.withResolvers<undefined>()
    try {
      b.workspaceUtilityApi(ROOT)
      const rootView = b.conversationApi(ROOT)
      b.runtime.ctx.on('runtime/rebind-embedded-target', async (sessionId) => {
        if (sessionId === ROOT) {
          await returnActivation.promise
          await b.runtime.sessions.setCurrent(ROOT)
          return
        }
        await b.runtime.sessions.add({ id: nextId })
        b.workspaceUtilityApi(nextId)
        b.conversationApi(nextId)
        mounted.resolve(undefined)
        await activation.promise
      })
      const binding = b.workspacePickerApi().bindWorkspace({ directory: '/proj/src' })
      await mounted.promise
      expect(postMessage).not.toHaveBeenCalled()
      activation.resolve(undefined)
      await binding
      window.dispatchEvent(new MessageEvent('message', {
        data: { type: 'wangh:dsh:open-panel', panel: 'workspace' },
        origin: window.location.origin,
        source: parent,
      }))
      expect(b.layoutFake.openDetails).toHaveBeenCalledWith(true)
      expect(b.conversationApi(nextId).instance.store.getSnapshot().detailsMode).toBe('workspace')
      fetchMock.mockResolvedValueOnce(Response.json(initial))
      const returning = b.workspacePickerApi().bindWorkspace({ directory: '/proj' })
      await vi.waitFor(() => { expect(dshInjectedSessionId()).toBe(ROOT) })
      window.dispatchEvent(new MessageEvent('message', {
        data: { type: 'wangh:dsh:open-panel', panel: 'workspace' },
        origin: window.location.origin,
        source: parent,
      }))
      expect(b.layoutFake.openDetails).toHaveBeenCalledTimes(1)
      returnActivation.resolve(undefined)
      await returning
      expect(b.layoutFake.openDetails).toHaveBeenCalledTimes(2)
      b.composerApi(ROOT).openFile?.('/proj/retained.txt')
      expect(rootView.instance.store.getSnapshot().file?.path).toBe('/proj/retained.txt')
    } finally {
      activation.resolve(undefined)
      returnActivation.resolve(undefined)
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('stages composer files, previews their cache entry, and removes only that entry', async () => {
    vi.stubGlobal('__DSH_EMBEDDED__', true)
    vi.stubGlobal('__DSH_BASE_PATH__', '/candidate/draft')
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(Response.json({ id: 'upload-a', name: 'report.pdf' })))
    vi.stubGlobal('fetch', fetchMock)
    const b = await bench()
    try {
      const { instance } = b.conversationApi(ROOT)
      const composer = b.composerApi(ROOT)
      const upload = new File(['original file bytes'], 'report.pdf', { type: 'application/pdf' })
      const controller = new AbortController()
      const path = 'attachment:upload-a/report.pdf'
      await expect(composer.uploadFiles?.([upload], controller.signal)).resolves.toEqual([path])
      expect(fetchMock).toHaveBeenCalledWith('/api/v1/wanglab/dsh/attachments', expect.objectContaining({
        method: 'POST', credentials: 'same-origin', signal: controller.signal,
      }))
      expect((fetchMock.mock.calls[0]?.[1]?.body as FormData).get('file')).toBe(upload)
      expect(b.inputApi(ROOT).state.getSnapshot()).toMatchObject({
        draft: '', occurrences: [], files: [{ path, attachmentId: 'upload-a', reference: { ref: '@report.pdf' } }],
      })
      composer.openFile?.(path)
      expect(instance.store.getSnapshot()).toMatchObject({ file: { path: 'report.pdf', attachmentId: 'upload-a' }, detailsMode: 'details' })
      expect(b.layoutFake.openDetails).toHaveBeenCalledWith()
      composer.removeFile?.(path)
      expect(b.inputApi(ROOT).state.getSnapshot()).toMatchObject({ files: [] })
      expect(fetchMock).toHaveBeenCalledTimes(2)
      expect(fetchMock).toHaveBeenLastCalledWith('/api/v1/wanglab/dsh/attachments/upload-a', expect.objectContaining({ method: 'DELETE' }))

      const pending = Promise.withResolvers<Response>()
      fetchMock.mockImplementationOnce(() => pending.promise)
      const oldSessionUpload = composer.uploadFiles!([upload, upload], controller.signal)
      controller.abort()
      pending.resolve(Response.json({ id: 'stale', name: 'stale.pdf' }))
      await expect(oldSessionUpload).rejects.toMatchObject({ name: 'AbortError' })
      expect(fetchMock).toHaveBeenCalledTimes(3)
      expect(b.inputApi(ROOT).state.getSnapshot()).toMatchObject({ files: [] })
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('assembles the thin API side-effect-free', async () => {
    const b = await bench()
    const { injected } = b.conversationApi(ROOT)
    // Assembly has no session side effects: opening the event window belongs
    // to the runtime watch path, not the inject factory.
    expect(b.sessionFake.open).not.toHaveBeenCalled()
    expect(injected.views.list().map(v => v.id)).toEqual(['chat'])

    const chatView = b.chatViewApi(ROOT)
    expect(chatView.injected.editMessage).toBeUndefined()
    chatView.injected.loadOlder()
    expect(b.sessionFake.loadOlder).toHaveBeenCalledTimes(1)
    chatView.injected.forkAt?.(17)
    await vi.waitFor(() => {
      expect(b.runtime.sessions.calls).toContainEqual({ method: 'open', args: [ROOT] })
    })
    expect(b.runtime.sessions.calls).toContainEqual({
      method: 'fork', args: [{ sessionId: ROOT, atSeq: 17, increaseTitle: true }],
    })
    await b.runtime.dispose()
  })

  it('resends edited text and images in the same chat while carrying the unsent draft', async () => {
    const b = await bench(true)
    const created = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:edit-image')
    const revoked = vi.spyOn(URL, 'revokeObjectURL').mockReturnValue(undefined)
    const childId = 'session-edit-child' as SessionId
    await b.runtime.sessions.add({ id: childId, session: sessionFakeFor() })
    const fetchMock = vi.fn(async () => Response.json({
      result: { ok: true, value: { accepted: true } },
      workspace: {
        projectId: null, root: '/proj', locked: true, chatId: 'source', chatPath: '/c/source',
        sessionId: childId, folders: [],
      },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const rebound = vi.fn()
    b.runtime.ctx.on('runtime/rebind-embedded-target', rebound)
    const attachment = {
      attachmentId: AttachmentId('image-edit'), mediaType: 'image/png', name: 'invoice.png',
      bytes: 1, width: 1, height: 1,
    } as const
    vi.spyOn(b.runtime.sessions.binding(ROOT)!.session as ISession, 'readAttachment')
      .mockResolvedValue({ ok: true, value: { attachment, data: Uint8Array.of(1) } })
    b.inputApi(ROOT).actions.setDraft('unsent source draft')
    const draftFile: DraftFileAttachment = {
      path: '/proj/draft.pdf',
      reference: { source: 'reference', ref: '@/proj/draft.pdf', label: 'draft.pdf', clipboardText: '@/proj/draft.pdf' },
    }
    b.conversationApi(ROOT).injected.restoreFiles([draftFile])
    try {
      await b.chatViewApi(ROOT).injected.editMessage!({
        kind: 'user', seq: 4, time: 1, source: { kind: 'user' },
        content: [
          { type: 'text', text: '@"/proj/invoice 1.pdf"\nRead again' },
          { type: 'image', attachment },
        ],
      })
      expect(fetchMock).toHaveBeenCalledOnce()
      const [path, options] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
      expect(path).toBe('/candidate/chats/source/_wangh/edit')
      expect(JSON.parse(options.body as string)).toMatchObject({
        sessionId: ROOT, beforeSeq: 4,
        content: [
          { type: 'image', mediaType: 'image/png', data: 'AQ==' },
          { type: 'text', text: '@"/proj/invoice 1.pdf"\nRead again' },
        ],
      })
      expect(rebound).toHaveBeenCalledWith(childId, '/proj', false)
      expect(dshInjectedSessionId()).toBe(childId)
      expect(b.inputApi(childId).state.getSnapshot()).toMatchObject({ draft: 'unsent source draft', files: [draftFile] })
      expect(b.inputApi(ROOT).state.getSnapshot().draft).toBe('unsent source draft')
      expect(b.runtime.sessions.calls.some(call => call.method === 'fork')).toBe(false)
      expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    } finally {
      await b.runtime.dispose()
      created.mockRestore()
      revoked.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('keeps the original session and draft when an edit is rejected', async () => {
    const b = await bench(true)
    b.inputApi(ROOT).actions.setDraft('unsent')
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({
      result: { ok: false, error: { code: 'agent-busy', message: 'Busy' } },
    })))
    const rebound = vi.fn()
    b.runtime.ctx.on('runtime/rebind-embedded-target', rebound)
    try {
      await expect(b.chatViewApi(ROOT).injected.editMessage!({
        kind: 'user', seq: 1, time: 1, source: { kind: 'user' },
        content: [{ type: 'text', text: 'edited message' }],
      })).rejects.toThrow('请等待本次回复结束后再编辑')
      expect(rebound).not.toHaveBeenCalled()
      expect(dshInjectedSessionId()).toBe(ROOT)
      expect(b.inputApi(ROOT).state.getSnapshot().draft).toBe('unsent')
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('does not reopen an edited chat after the user navigates away', async () => {
    const b = await bench(true)
    const pending = Promise.withResolvers<Response>()
    const fetchMock = vi.fn(() => pending.promise)
    vi.stubGlobal('fetch', fetchMock)
    const rebound = vi.fn()
    b.runtime.ctx.on('runtime/rebind-embedded-target', rebound)
    try {
      const request = b.chatViewApi(ROOT).injected.editMessage!({
        kind: 'user', seq: 4, time: 1, source: { kind: 'user' },
        content: [{ type: 'text', text: 'edited message' }],
      })
      await vi.waitFor(() => { expect(fetchMock).toHaveBeenCalledOnce() })
      vi.stubGlobal('__DSH_SESSION_ID__', 'other-chat')
      pending.resolve(Response.json({ result: { ok: true }, workspace: {
        projectId: null, root: '/proj', locked: true, chatId: 'source', chatPath: '/c/source',
        sessionId: 'edited-session', folders: [],
      } }))
      await request
      expect(dshInjectedSessionId()).toBe('other-chat')
      expect(rebound).not.toHaveBeenCalled()
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
    }
  })

  it('the provide-channel input face submits through the machine sink: trim, transactional clear, failure retains the draft', async () => {
    const b = await bench()
    const { injected } = b.conversationApi(ROOT)
    const { state, actions } = b.inputApi(ROOT)
    // Whitespace-only: the machine treats it as empty — no prompt, draft kept.
    actions.setDraft('   ')
    actions.submit()
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    expect(state.getSnapshot().draft).toBe('   ')
    // Success: the draft clears only after the sink settles.
    actions.setDraft('hello')
    actions.submit()
    await vi.waitFor(() => {
      expect(state.getSnapshot().draft).toBe('')
    })
    expect(b.sessionFake.prompt).toHaveBeenCalledWith([{ type: 'text', text: 'hello' }], 'queue')
    // Failure: the draft is retained through the round-trip.
    b.sessionFake.prompt.mockResolvedValueOnce({ ok: false, error: { code: 'agent-busy', message: 'b', details: { reason: 'b' } } })
    actions.setDraft('retry me')
    actions.submit()
    await vi.waitFor(() => {
      expect(b.sessionFake.prompt).toHaveBeenCalledTimes(2)
    })
    await new Promise(r => setTimeout(r, 0))
    expect(state.getSnapshot().draft).toBe('retry me')
    // Failure landing after new typing: no clobber (the interleaved edit wins).
    b.sessionFake.prompt.mockResolvedValueOnce({ ok: false, error: { code: 'agent-busy', message: 'b', details: { reason: 'b' } } })
    actions.submit()
    actions.setDraft('typed during flight')
    await new Promise(r => setTimeout(r, 0))
    expect(state.getSnapshot().draft).toBe('typed during flight')
    // The provide contribution is idempotent per session: one shell identity.
    expect(b.inputApi(ROOT).state).toBe(state)
    // The draft mirror rides the conversation inject face.
    const mirrored: string[] = []
    const unbind = injected.bindDraftMirror(text => mirrored.push(text), () => {})
    actions.setDraft('mirrored text')
    expect(mirrored).toEqual(['mirrored text'])
    unbind()
    // Stop failure is swallowed (promptError owns the display).
    b.sessionFake.cancel.mockResolvedValueOnce({ ok: false, error: { code: 'internal', message: 'x', details: {} } })
    b.composerApi(ROOT).stop!()
    await new Promise(r => setTimeout(r, 0))
    expect(b.sessionFake.cancel).toHaveBeenCalledTimes(1)
    await b.runtime.dispose()
  })

  it('inject fails loud when the session resolves no binding or the scope lacks the service', async () => {
    const b = await bench()
    const entry = b.entryOf('conversation.composer.bar')
    const injectFn = entry.inject as unknown as (sessionId: SessionId | undefined) => ComposerBarInjected
    // Unknown session: the keyboard face's binding resolution answers nothing.
    expect(() => { injectFn('ghost' as SessionId).stop!() }).toThrow(/resolved no binding/)
    // No session (session-maybe absent side): machine faces absent, static
    // hooks compartment still present so the render side's hook order holds.
    const absent = injectFn(undefined)
    expect(absent.keyboard).toBeUndefined()
    expect(absent.toggleCommandMenu).toBeUndefined()
    expect(absent.stop).toBeUndefined()
    expect(absent.hooks.notices.getSnapshot()).toBeNull()
    expect(absent.hooks.lexicon.getSnapshot().size).toBe(0)
    expect(absent.hooks.menuLauncher.getSnapshot()).toBeNull()
    // A scope whose service tree lost 'conversation' (the feature fiber
    // unloaded while a retained inject closure re-runs): fails loud too.
    const stop = injectFn(ROOT).stop!
    await b.feature.dispose()
    expect(() => { stop() }).toThrow(/unavailable through the session scope/)
    await b.runtime.dispose()
  })

  it('openDetails (chat view face) writes the selection through the store actions and opens the panel', async () => {
    const b = await bench()
    const { instance, injected } = b.chatViewApi(ROOT)
    injected.openDetails({ turnSeq: 2, callId: 'c1' })
    expect(instance.store.getSnapshot().selection).toEqual({ turnSeq: 2, callId: 'c1' })
    expect(b.layoutFake.openDetails).toHaveBeenCalledTimes(1)
    // The chat view shares the conversation entry's store instance: selection
    // writes land where the skeleton and details read.
    const conv = b.conversationApi(ROOT)
    expect(conv.instance).toBe(instance)
    await b.runtime.dispose()
  })

  it('openFile (chat view face) resolves against session cwd and opens the native DSH details surface', async () => {
    const b = await bench()
    const { instance, injected } = b.chatViewApi(ROOT)
    await injected.openFile('src/a.ts')
    expect(instance.store.getSnapshot().file).toEqual({ path: '/proj/src/a.ts' })
    expect(instance.store.getSnapshot().selection).toBeNull()
    expect(b.layoutFake.openDetails).toHaveBeenCalledTimes(1)
    await b.runtime.dispose()
  })

  it('openFile keeps PDF and code paths on the same native details surface', async () => {
    const b = await bench()
    const { instance, injected } = b.chatViewApi(ROOT)
    await injected.openFile('reports/a.pdf')
    expect(instance.store.getSnapshot().file).toEqual({ path: '/proj/reports/a.pdf' })
    expect(b.runtime.workspaces.calls.some(call => call.method === 'openPath')).toBe(false)
    expect(b.layoutFake.openDetails).toHaveBeenCalledTimes(1)
    await b.runtime.dispose()
  })

  it('openFile routes produced-file folders into the right-side workspace drawer', async () => {
    const b = await bench()
    const { instance, injected } = b.chatViewApi(ROOT)
    instance.actions.setFile({ path: '/proj/old.ts' })
    instance.actions.select({ turnSeq: 2, callId: 'c1' })

    await injected.openFile('.')

    expect(instance.store.getSnapshot()).toMatchObject({
      file: null,
      selection: null,
      view: null,
      workspaceDirectory: '/proj',
    })
    expect(b.layoutFake.openDetails).toHaveBeenCalledTimes(1)
    expect(b.layoutFake.closeDetails).not.toHaveBeenCalled()
    await b.runtime.dispose()
  })

  it('routes workspace switching through the runtime owner, carrying the draft', async () => {
    const b = await bench()
    const resident = b.residentApi(ROOT)
    // Same-session connect (the picked workspace resolves to this session):
    // no draft movement, plain re-open.
    b.runtime.workspaces.stub('connectWorkspace', () => Promise.resolve(ROOT))
    const { state, actions } = b.inputApi(ROOT)
    actions.setDraft('carry me')
    void resident.selectWorkspace('workspace-1' as never)
    await vi.waitFor(() => {
      expect(b.runtime.sessions.calls.filter(c => c.method === 'open')).toHaveLength(1)
    })
    expect(b.runtime.workspaces.calls).toContainEqual({ method: 'connectWorkspace', args: ['workspace-1'] })
    expect(state.getSnapshot().draft).toBe('carry me')
    // Cross-session connect: the draft MOVES — the old machine empties, the
    // new session's machine receives the text, then navigation lands there.
    const OTHER = 'other-1' as SessionId
    await b.runtime.sessions.add({ id: OTHER }, { current: false })
    b.runtime.workspaces.stub('connectWorkspace', () => Promise.resolve(OTHER))
    void resident.selectWorkspace('workspace-2' as never)
    await vi.waitFor(() => {
      expect(b.runtime.sessions.calls).toContainEqual({ method: 'open', args: [OTHER] })
    })
    expect(state.getSnapshot().draft).toBe('')
    expect(b.inputApi(OTHER).state.getSnapshot().draft).toBe('carry me')
    await b.runtime.dispose()
  })

  it('selectWorkspace edge arms: no-session resident, empty-draft move, connect failure retryable', async () => {
    const b = await bench()
    // No-session resident (hero before any session): connect resolves and
    // navigation proceeds without any draft choreography.
    const noSession = b.residentApi(undefined)
    b.runtime.workspaces.stub('connectWorkspace', () => Promise.resolve(ROOT))
    void noSession.selectWorkspace('workspace-0' as never)
    await vi.waitFor(() => {
      expect(b.runtime.sessions.calls).toContainEqual({ method: 'open', args: [ROOT] })
    })

    // Cross-session connect with an EMPTY draft: no move, no clearing.
    const OTHER = 'b9-other' as SessionId
    await b.runtime.sessions.add({ id: OTHER }, { current: false })
    const resident = b.residentApi(ROOT)
    const { state } = b.inputApi(ROOT)
    expect(state.getSnapshot().draft).toBe('')
    b.runtime.workspaces.stub('connectWorkspace', () => Promise.resolve(OTHER))
    void resident.selectWorkspace('workspace-3' as never)
    await vi.waitFor(() => {
      expect(b.runtime.sessions.calls).toContainEqual({ method: 'open', args: [OTHER] })
    })
    expect(b.inputApi(OTHER).state.getSnapshot().draft).toBe('')

    // Connect failure: the rejection propagates to the caller (the view owns
    // the rollback) and no further navigation happens.
    const opens = b.runtime.sessions.calls.filter(c => c.method === 'open').length
    b.runtime.workspaces.stub('connectWorkspace', () => Promise.reject(new Error('offline')))
    await expect(resident.selectWorkspace('workspace-4' as never)).rejects.toThrow('offline')
    expect(b.runtime.sessions.calls.filter(c => c.method === 'open')).toHaveLength(opens)
    await b.runtime.dispose()
  })

  it('scopedConversation fails loud when the session resolves no scope', async () => {
    const b = await bench()
    // The chat-view inject resolves the scoped conversation service at inject
    // time: an unlisted session hits the scope() === undefined throw directly.
    const entry = b.entryOf('conversation.view')
    const injectFn = entry.inject as unknown as (sessionId: SessionId, actions: unknown) => unknown
    expect(() => injectFn('never-listed' as SessionId, {})).toThrow(/resolved no scope/)
    await b.runtime.dispose()
  })

  it('views read face projects the ring ledger (subscribe/version through ctx.slots)', async () => {
    const b = await bench()
    const { injected } = b.conversationApi(ROOT)
    const before = injected.views.version()
    const listener = vi.fn()
    const unsub = injected.views.subscribe(listener)
    // A second ring rider (what ui-trajectory does in production).
    const off = b.slots.register(
      { name: 'conversation.view', id: 'chat2', order: 5, label: 'X' } as never, (() => null) as never)
    await Promise.resolve() // ledger notifications batch per microtask
    expect(listener).toHaveBeenCalled()
    expect(injected.views.version()).toBeGreaterThan(before)
    expect(injected.views.list().map(v => v.id)).toEqual(['chat', 'chat2'])
    // Label falls back to the id when a rider declares none.
    const off2 = b.slots.register(
      { name: 'conversation.view', id: 'bare', order: 6 } as never, (() => null) as never)
    expect(injected.views.list().map(v => v.label)).toEqual(['对话', 'X', 'bare'])
    off()
    off2()
    unsub()
    await b.runtime.dispose()
  })
})

describe('details inject API', () => {
  it('records manual comparisons only after successful saves and isolates user and session persistence', async () => {
    localStorage.clear()
    vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'editor-a')
    const b = await bench(true)
    const entry = b.entryOf('details')
    const details = () => (entry.inject as unknown as (sessionId: SessionId) => DetailsInjected)(ROOT)
    const injected = details()
    let resolveWrite!: (value: Response) => void
    const request = vi.fn(() => new Promise<Response>(resolve => { resolveWrite = resolve }))
    vi.stubGlobal('fetch', request)
    try {
      const write = injected.saveFile!('/proj/main.ts', 'after', 'before')
      expect(injected.hooks.manualFileChanges.getSnapshot()).toEqual([])
      resolveWrite(new Response('{}', { status: 200 }))
      await write
      expect(injected.hooks.manualFileChanges.getSnapshot()).toEqual([
        expect.objectContaining({ path: '/proj/main.ts', diff: { oldText: 'before', newText: 'after' } }),
      ])
      expect(details().hooks.manualFileChanges.getSnapshot()).toHaveLength(1)
      request.mockImplementation(async () => new Response('{"detail":"Write failed"}', { status: 502 }))
      await expect(injected.saveFile!('/proj/main.ts', 'failed', 'after')).rejects.toThrow('Write failed')
      expect(injected.hooks.manualFileChanges.getSnapshot()).toHaveLength(1)
      const other = (entry.inject as unknown as (sessionId: SessionId) => DetailsInjected)('other-session' as SessionId)
      expect(other.hooks.manualFileChanges.getSnapshot()).toEqual([])
      await expect(other.saveFile!('/proj/main.ts', 'wrong scope', 'after')).rejects.toThrow()
      expect(request).toHaveBeenCalledTimes(2)
      vi.stubGlobal('__DSH_STORAGE_NAMESPACE__', 'editor-b')
      expect(details().hooks.manualFileChanges.getSnapshot()).toEqual([])
    } finally {
      await b.runtime.dispose()
      vi.unstubAllGlobals()
      localStorage.clear()
    }
  })

  it('details injects the one layout callback; selection rides the shared store instead', async () => {
    const b = await bench()
    const entry = b.entryOf('details')
    const injected = (entry.inject as unknown as (sessionId: SessionId) => DetailsInjected)(ROOT)
    expect(Object.keys(injected)).toEqual([
      'closeDetails',
      'workspaces',
      'listFileChanges',
      'quoteFile',
      'hooks',
    ])
    expect(injected.workspaces).toBe(b.runtime.workspaces)
    injected.closeDetails()
    expect(b.layoutFake.closeDetails).toHaveBeenCalledTimes(1)
    // The shared handle: details resolves the SAME instance conversation writes.
    const conv = b.runtime.storeOf('conversation.session', ROOT)
    const details = b.runtime.storeOf('details', ROOT)
    expect(details).toBe(conv)
    await b.runtime.dispose()
  })

  it('places file quotes and directory references at the composer selection', async () => {
    const b = await bench()
    const details = (b.entryOf('details').inject as unknown as (id: SessionId) => DetailsInjected)(ROOT)
    const input = b.inputApi(ROOT)
    const keyboard = b.composerApi(ROOT).keyboard!
    input.actions.setDraft('Before after')
    let selection: TokenSpan = { start: 7, end: 7, draftRev: input.state.getSnapshot().draftRev }
    const unbind = keyboard.bindSelection(() => selection, (span) => { selection = span })
    try {
      expect(details.quoteFile?.('/proj/notes.txt', 'line one\nline two')).toBe(true)
      const quoted = 'Before @notes.txt \n> line one\n> line two\n\n'
      expect(input.state.getSnapshot().draft).toBe(`${quoted}after`)
      expect(selection).toMatchObject({ start: quoted.length, end: quoted.length })
      expect(input.state.getSnapshot().occurrences).toEqual([
        expect.objectContaining({ ref: '@notes.txt', offset: 7 }),
      ])

      input.actions.setDraft('Use tail')
      selection = { start: 3, end: 3, draftRev: input.state.getSnapshot().draftRev }
      expect(details.quoteFile?.('/proj/reports', '', true)).toBe(true)
      expect(input.state.getSnapshot().draft).toBe('Use @reports/ tail')
      expect(selection).toMatchObject({ start: 'Use @reports/'.length, end: 'Use @reports/'.length })
    } finally {
      unbind()
      await b.runtime.dispose()
    }
  })

  it('opens embedded Workspace and Terminal without materializing a draft chat', async () => {
    const originalFetch = globalThis.fetch
    const originalParent = Object.getOwnPropertyDescriptor(window, 'parent')
    const originalBasePath = Object.getOwnPropertyDescriptor(window, '__DSH_BASE_PATH__')
    const originalEmbedded = Object.getOwnPropertyDescriptor(window, '__DSH_EMBEDDED__')
    const originalSessionId = Object.getOwnPropertyDescriptor(window, '__DSH_SESSION_ID__')
    const originalWorkspaceRoot = Object.getOwnPropertyDescriptor(window, '__DSH_WORKSPACE_ROOT__')
    const parent = { postMessage: vi.fn() }
    const requestUrl = (input: URL | RequestInfo): string => typeof input === 'string'
      ? input
      : input instanceof URL ? input.href : input.url
    const fetchMock = vi.fn(async (input: URL | RequestInfo, init?: RequestInit) => ({
      ok: true,
      json: async () => requestUrl(input).includes('/_wangh/workspace/upload?')
        ? { path: 'reports/notes.txt' }
        : init?.method === 'POST'
          ? {
            lease: 'lease-a',
            wsPath: '/terminal/ws?lease=lease-a',
            closePath: '/terminal?lease=lease-a',
          }
          : init?.method === 'PUT'
            ? {
              projectId: 2,
              root: '/workspace/project-2',
              label: 'Delivery',
              locked: false,
              chatId: 'draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
              sessionId: 'session-2',
              chatPath: '/',
              folderId: 'folder-2',
              folders: [{ id: 'folder-2', name: 'Delivery', parentId: null, projectId: 2 }],
            }
            : { projectId: null, root: '/workspace', locked: false, folders: [] },
    } as Response))
    Object.defineProperty(window, 'parent', { configurable: true, value: parent })
    Object.defineProperty(window, '__DSH_BASE_PATH__', {
      configurable: true,
      value: '/api/v1/wanglab/dsh/chats/draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    })
    Object.defineProperty(window, '__DSH_EMBEDDED__', { configurable: true, value: true })
    globalThis.fetch = fetchMock

    let b: Awaited<ReturnType<typeof bench>> | undefined
    let finishRebind!: () => void
    const activation = new Promise<void>((resolve) => { finishRebind = resolve })
    try {
      b = await bench()
      parent.postMessage.mockClear()
      const rebound = vi.fn(() => activation)
      b.runtime.ctx.on('runtime/rebind-embedded-target', rebound)
      window.dispatchEvent(new MessageEvent('message', {
        data: { type: 'wangh:dsh:open-panel', panel: 'workspace' },
        origin: window.location.origin,
        source: parent as unknown as Window,
      }))
      expect(b.layoutFake.openDetails).not.toHaveBeenCalled()
      const utility = b.workspaceUtilityApi(ROOT)
      const { openDetails } = b.layoutFake
      await vi.waitFor(() => {
        expect(openDetails).toHaveBeenCalledTimes(1)
      })
      expect(fetchMock).not.toHaveBeenCalled()
      const bound = vi.fn()
      const binding = b.workspacePickerApi().bindWorkspace({
        projectId: 2,
        folderId: 'folder-2',
      }).then((value) => {
        bound(value)
        return value
      })
      await vi.waitFor(() => { expect(rebound).toHaveBeenCalledOnce() })
      expect(bound).not.toHaveBeenCalled()
      expect(parent.postMessage).not.toHaveBeenCalled()
      await b.runtime.sessions.updateSummary(ROOT, { cwd: '/workspace/project-2' })
      finishRebind()
      await expect(binding).resolves.toMatchObject({
        projectId: 2,
        root: '/workspace/project-2',
        chatId: 'draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        sessionId: 'session-2',
      })
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/v1/wanglab/dsh/chats/draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/_wangh/workspace',
        expect.objectContaining({ method: 'PUT', credentials: 'same-origin' }),
      )
      expect(b.runtime.sessions.calls.some(call => call.method === 'create')).toBe(false)
      expect(b.runtime.sessions.calls).not.toContainEqual({ method: 'open', args: ['session-2'] })
      expect(rebound).toHaveBeenCalledWith('session-2', '/workspace/project-2', true)
      expect((window as Window & { __DSH_SESSION_ID__?: unknown }).__DSH_SESSION_ID__).toBe('session-2')
      // The binding identity update lets the existing Host surface validate
      // file previews. It is not a prompt admission and cannot create a chat.
      expect(parent.postMessage).toHaveBeenCalledOnce()
      expect(parent.postMessage).toHaveBeenCalledWith({
        type: 'wangh:dsh:workspace-bound',
        sessionId: 'session-2',
        workspaceRoot: '/workspace/project-2',
        folderId: 'folder-2',
      }, window.location.origin)

      // Selecting the same directory preserves the native Session and cwd.
      const rebindCount = rebound.mock.calls.length
      await expect(b.workspacePickerApi().bindWorkspace({
        projectId: 2,
        folderId: 'folder-2',
      })).resolves.toMatchObject({
        sessionId: 'session-2',
        root: '/workspace/project-2',
      })
      expect(rebound).toHaveBeenCalledTimes(rebindCount)

      const nextSession = 'session-2' as SessionId
      await b.runtime.sessions.add({ id: nextSession })
      await b.runtime.sessions.updateSummary(nextSession, { cwd: '/workspace/project-2' })
      const details = (b.entryOf('details').inject as unknown as (sessionId: SessionId) => DetailsInjected)(nextSession)
      const upload = new File(['notes'], 'notes.txt', { type: 'text/plain' })
      await expect(details.uploadFile?.('/workspace/project-2/reports', upload)).resolves.toBe('reports/notes.txt')
      const uploadCall = fetchMock.mock.calls.find(([input]) =>
        requestUrl(input).includes('/_wangh/workspace/upload?'))
      expect(uploadCall?.[0]).toBe(
        '/api/v1/wanglab/dsh/chats/draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/_wangh/workspace/upload?directory=%2Fworkspace%2Fproject-2%2Freports',
      )
      expect(uploadCall?.[1]).toMatchObject({ method: 'POST', credentials: 'same-origin' })
      expect((uploadCall?.[1]?.body as FormData).get('file')).toBe(upload)
      expect(b.inputApi(ROOT).state.getSnapshot()).toMatchObject({
        draft: '',
        occurrences: [],
        files: [],
      })

      await expect(details.saveFile?.('/workspace/project-2/reports/notes.txt', 'updated'))
        .resolves.toBeUndefined()
      expect(details.quoteFile?.('/workspace/project-2/reports/my notes.txt', '')).toBe(true)
      expect(b.inputApi(nextSession).state.getSnapshot().draft).toBe('@my notes.txt ')
      expect(b.inputApi(nextSession).state.getSnapshot().occurrences).toEqual(expect.arrayContaining([
        expect.objectContaining({ ref: '@"reports/my notes.txt"' }),
      ]))
      expect(details.quoteFile?.('/workspace/project-2/reports/budget.csv', '')).toBe(true)
      expect(b.inputApi(nextSession).state.getSnapshot().draft).toBe('@my notes.txt @budget.csv ')
      expect(b.inputApi(nextSession).state.getSnapshot().occurrences.map(item => item.ref)).toEqual([
        '@"reports/my notes.txt"', '@reports/budget.csv',
      ])
      const saveCall = fetchMock.mock.calls.find(([input]) =>
        requestUrl(input).endsWith('/_wangh/workspace/write'))
      expect(saveCall).toEqual([
        '/api/v1/wanglab/dsh/chats/draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/_wangh/workspace/write',
        expect.objectContaining({
          method: 'POST',
          credentials: 'same-origin',
          body: JSON.stringify({
            path: '/workspace/project-2/reports/notes.txt',
            content: 'updated',
          }),
        }),
      ])

      utility.openTerminal()
      expect(b.layoutFake.openTerminal).toHaveBeenCalledTimes(1)
      const terminal = (b.entryOf('shell.bottom').inject as unknown as () => TerminalDockInjected)()
      expect(terminal.hooks.workspaceBinding.getSnapshot()).toMatchObject({
        root: '/workspace/project-2',
        sessionId: 'session-2',
      })
      await expect(terminal.createTerminal('draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 0)).resolves.toEqual({
        lease: 'lease-a',
        wsPath: '/terminal/ws?lease=lease-a',
        closePath: '/terminal?lease=lease-a',
      })
      expect(fetchMock).toHaveBeenLastCalledWith(
        '/api/v1/wanglab/dsh/chats/draft-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/_wangh/terminal',
        expect.objectContaining({
          method: 'POST',
          credentials: 'same-origin',
          body: JSON.stringify({ slot: 0 }),
        }),
      )
      terminal.closeTerminal('/terminal?lease=lease-a')
      expect(fetchMock).toHaveBeenLastCalledWith(
        '/terminal?lease=lease-a',
        expect.objectContaining({
          method: 'DELETE', credentials: 'same-origin', keepalive: true,
        }),
      )
      const callsAfterClose = fetchMock.mock.calls.length
      terminal.closeTerminal('/terminal?lease=lease-a')
      expect(fetchMock).toHaveBeenCalledTimes(callsAfterClose)
      terminal.closeDock()
      expect(b.layoutFake.closeTerminal).toHaveBeenCalledTimes(1)
      // Re-selecting the same workspace is a no-op for the resident frame.
      expect(parent.postMessage).toHaveBeenCalledTimes(1)

      window.dispatchEvent(new MessageEvent('message', {
        data: { type: 'wangh:dsh:open-panel', panel: 'workspace' },
        origin: window.location.origin,
        source: parent as unknown as Window,
      }))
      expect(openDetails).toHaveBeenCalledTimes(1)
      const nextState = b.conversationApi(nextSession).instance
      nextState.actions.setDetailsMode('details')
      b.workspaceUtilityApi(nextSession)
      await vi.waitFor(() => { expect(openDetails).toHaveBeenCalledTimes(2) })
      expect(nextState.store.getSnapshot().detailsMode).toBe('workspace')

      const child = 'session-2-child' as SessionId
      await b.runtime.sessions.add({ id: child })
      b.workspaceUtilityApi(child)
      window.dispatchEvent(new MessageEvent('message', {
        data: { type: 'wangh:dsh:open-panel', panel: 'workspace' },
        origin: window.location.origin,
        source: parent as unknown as Window,
      }))
      expect(openDetails).toHaveBeenCalledTimes(3)
    } finally {
      finishRebind()
      await b?.runtime.dispose()
      globalThis.fetch = originalFetch
      if (originalParent === undefined) delete (window as unknown as { parent?: Window }).parent
      else Object.defineProperty(window, 'parent', originalParent)
      if (originalBasePath === undefined) {
        delete (window as Window & { __DSH_BASE_PATH__?: unknown }).__DSH_BASE_PATH__
      } else {
        Object.defineProperty(window, '__DSH_BASE_PATH__', originalBasePath)
      }
      if (originalEmbedded === undefined) {
        delete (window as Window & { __DSH_EMBEDDED__?: unknown }).__DSH_EMBEDDED__
      } else {
        Object.defineProperty(window, '__DSH_EMBEDDED__', originalEmbedded)
      }
      if (originalSessionId === undefined) {
        delete (window as Window & { __DSH_SESSION_ID__?: unknown }).__DSH_SESSION_ID__
      } else {
        Object.defineProperty(window, '__DSH_SESSION_ID__', originalSessionId)
      }
      if (originalWorkspaceRoot === undefined) {
        delete (window as Window & { __DSH_WORKSPACE_ROOT__?: unknown }).__DSH_WORKSPACE_ROOT__
      } else {
        Object.defineProperty(window, '__DSH_WORKSPACE_ROOT__', originalWorkspaceRoot)
      }
    }
  })
})
