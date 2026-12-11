// @vitest-environment jsdom
import { createEmbeddedPreferences } from '../../ui-settings/src/client/embedded-preferences.ts'
import * as messageQuotes from '@deepseek-ai/dsh-message-quotes/client'
import { syncedConfig } from '@deepseek-ai/dsh-client-test-runtime'
import { apply as applyMenus, inject as injectMenus } from '@deepseek-ai/dsh-client-ui-context-menu/client'
import { render, cleanup } from '@testing-library/react'
import { Context, Service } from '@deepseek-ai/cordis'
import { $getRoot, $isTextNode, PASTE_COMMAND } from 'lexical'
import { createUserTextFixture } from './user-text-component-fixture.client.tsx'
import { registerComposerKeymap } from '../src/client/input/editor/keymap.ts'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import type { CommandContribution, CommandUiContract } from '@deepseek-ai/dsh-client-ui-commands/client'
import type { SessionRequestId } from '@deepseek-ai/dsh-api-session-controller/types'
import type { ISession, SessionReference } from '@deepseek-ai/dsh-api-session-controller/client'
import { LocaleRuntime } from '@deepseek-ai/dsh-client-locale/client'
import type { ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import {
  SlotTestRuntime, stubConfigForm, usePinnedBrowserLanguages,
} from '@deepseek-ai/dsh-client-test-runtime'
import type { SessionBehaviorOverrides } from '@deepseek-ai/dsh-client-test-runtime'
import {
  apply, inject, type ComposerBarInjected, type ConversationInjected, type ConversationShellInjected,
  type ConversationSessionHeaderInjected, type ConversationSessionInjected, type ViewTab,
} from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { WorkspaceId } from '@deepseek-ai/dsh-workspace/types'
import { createConversationStore } from '../src/client/stores.ts'

declare module '@deepseek-ai/dsh-client-ui-slots/client' {
  interface SlotMap {
    'quote-probe': { kind: 'single'; scope: 'session' }
  }
}
import type { SessionInputShell } from '../src/client/input/facade.ts'
import { RemoteError } from '@deepseek-ai/dsh-client-test-runtime'
import { SessionSeq } from '@deepseek-ai/dsh-session/types'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { InboxWireState } from '@deepseek-ai/dsh-agent/types'
import { continuationTurn } from './continuation-fixture.ts'

usePinnedBrowserLanguages('zh-CN')

const ROOT = 'root-1' as SessionId

type ConversationInstance = ReturnType<ReturnType<typeof createConversationStore>['create']>
type ConversationActions = ConversationInstance['actions']

function sessionFakeFor() {
  return {
    loadOlder: vi.fn<ISession['loadOlder']>(() => Promise.resolve()),
    prompt: vi.fn<ISession['prompt']>(() => Promise.resolve({ ok: true, value: { accepted: true } })),
    cancel: vi.fn<ISession['cancel']>(() => Promise.resolve({ ok: true, value: { accepted: true } })),
  } satisfies SessionBehaviorOverrides
}

async function bench(configure?: (runtime: SlotTestRuntime) => void | Promise<void>, renderQuote = false) {
  const runtime = await SlotTestRuntime.create()
  await configure?.(runtime)
  if (runtime.ctx.get('remote.session') === undefined) runtime.remote.provideNamespaces({ session: {} })
  const rootUpload = vi.fn(() => Promise.resolve({
    ok: true as const,
    value: {
      receiptId: 'root-receipt' as never,
      file: { attachmentId: 'root-file' as never, name: 'draft.pdf', bytes: 1 },
    },
  }))
  const uploads = new Map<SessionId, (...args: unknown[]) => Promise<unknown>>([[ROOT, rootUpload]])
  runtime.fileUpload.upload = (sessionId: SessionId, ...args: unknown[]) => {
    const upload = uploads.get(sessionId)
    if (upload === undefined) throw new Error('test file upload has no Session fixture')
    return upload(...args)
  }
  const developerTools = createSnapshotStore(true)
  runtime.ctx.provide('configForms', { embeddedPreferences: createEmbeddedPreferences(),
    developerTools: {
      enabled: developerTools,
      setEnabled: async (enabled: boolean) => { developerTools.set(enabled) },
    },
    get: () => stubConfigForm().scope,
  } as never)
  const connectWorkspace = vi.fn(async () => ROOT)
  const references = new Map<SessionId, SessionReference>()
  const opened = vi.fn<(id: SessionId) => void>()
  let mainReference: SessionReference | undefined
  const replaceMain = (id: SessionId, beforeOpen?: (id: SessionId) => void): void => {
    const next = runtime.sessions.retain(id, { source: 'mainView', facets: { conversation: true } })
    try {
      beforeOpen?.(id)
    } catch (error: unknown) {
      next.release()
      throw error
    }
    mainReference?.release()
    mainReference = next
    opened(id)
  }
  const openSession = vi.fn((id: SessionId) => { replaceMain(id) })
  runtime.ctx.provide('uiWorkspace', {
    mainRendered: vi.fn(),
    openWorkspace: async (_workspaceId: WorkspaceId, beforeOpen: (id: SessionId) => void) => {
      const id = await connectWorkspace()
      replaceMain(id, beforeOpen)
    },
    openSession,
  } as never)
  const sessionFake = sessionFakeFor()
  await runtime.sessions.add({
    id: ROOT,
    summary: { title: 'R', displayTitle: 'R', cwd: '/proj' },
    session: sessionFake,
  })
  const rootReference = runtime.sessions.retain(ROOT)
  references.set(ROOT, rootReference)
  const locale = new LocaleRuntime(runtime.ctx)
  runtime.ctx.provide('locale', locale)
  runtime.slots.installLocale(locale)
  runtime.ctx.provide('shortcuts', { catalog: createSnapshotStore([]) })
  await runtime.mount({ inject: [...injectMenus], apply: applyMenus }, syncedConfig({ resolutionTimeoutMs: 1000 }))
  await runtime.root.declare({
    'main': { kind: 'keyed', scope: 'root' },
    'quote-probe': { kind: 'single', scope: 'session' },
  }, ({ renderFactorySlot, SessionProvider }) => renderQuote ? (
    <SessionProvider session={rootReference}>
      {renderFactorySlot('conversation.user.text', { text: '> @literal /review', facts: {} })}
    </SessionProvider>
  ) : null)

  const feature = await runtime.mount({ inject: [...inject], apply }, syncedConfig({ busyEnter: 'queue', maxConcurrentFileUploads: 2 }))
  await runtime.mount(messageQuotes)
  runtime.renderRoot()
  const entryOf = (key: 'main.conversation' | 'conversation.session' | 'conversation.session.header' | 'conversation.composer.bar') =>
    runtime.slots.entries(key)[0]!
  const conversationApi = (id: SessionId) => {
    const entry = entryOf('conversation.session')
    const instance = runtime.storeOf('conversation.session', references.get(id)) as ConversationInstance
    const injected = (entry.inject as unknown as (
      sessionId: SessionId,
      actions: ConversationActions,
    ) => ConversationSessionInjected)(id, instance.actions)
    return { instance, injected }
  }
  const residentApi = (id: SessionId | undefined) => {
    const definition = runtime.factoryOf('conversation.content')
    return (definition.inject as unknown as (
      sessionId: SessionId | undefined,
    ) => ConversationInjected)(id)
  }
  /** Pick a Workspace as the main occurrence does: the shell opens it and adopts the draft of the Session shown. */
  const selectWorkspace = (id: SessionId | undefined, workspaceId: WorkspaceId): Promise<void> => {
    const shell = runtime.slots.spec('main.conversation') as { inject: ConversationShellInjected }
    return shell.inject.openWorkspace(workspaceId, residentApi(id).moveDraft)
  }
  const headerApi = (id: SessionId) => {
    const entry = entryOf('conversation.session.header')
    const instance = runtime.storeOf('conversation.session.header', references.get(id)) as ConversationInstance
    const injected = (entry.inject as unknown as (
      sessionId: SessionId,
      actions: ConversationActions,
    ) => ConversationSessionHeaderInjected)(id, instance.actions)
    return { instance, injected }
  }
  const composerApi = (id: SessionId | undefined) => {
    const entry = entryOf('conversation.composer.bar')
    return (entry.inject as unknown as (sessionId: SessionId | undefined) => ComposerBarInjected)(id)
  }
  const inputApi = (id: SessionId) => {
    const input = runtime.ctx.conversation.input.for(runtime.sessions.scope(id)!)
    return { state: input.state, actions: input }
  }
  const viewSource = (id: SessionId): ObservableSnapshot<readonly ViewTab[]> =>
    conversationApi(id).injected.hooks.conversationViews
  return {
    runtime, feature, slots: runtime.slots, entryOf, conversationApi, headerApi, residentApi, composerApi, selectWorkspace,
    inputApi, viewSource, sessionFake, connectWorkspace, rootUpload, uploads, rootReference, references, opened,
  }
}

type MarketResult<T> = { ok: true; value: T } | { ok: false; error: RemoteError }
type MarketSkill = { name: string; enabled: boolean }
type MarketCatalog = { skills: MarketSkill[] }

async function provideMarketNamespaces(runtime: SlotTestRuntime, namespaces: Record<string, object>) {
  await runtime.ctx.plugin({ apply(ctx: Context) {
    for (const [name, face] of Object.entries(namespaces)) ctx.provide(`remote.${name}`, face)
  } }).await()
}

async function marketBench(options: { missing?: 'skills'; enabled?: boolean } = {}) {
  vi.stubGlobal('__DSH_EMBEDDED__', true)
  onTestFinished(() => { vi.unstubAllGlobals() })
  const calls: string[] = []
  const catalog: MarketCatalog = { skills: [
    { name: 'already-enabled', enabled: true },
    { name: 'video-production', enabled: options.enabled ?? true },
    { name: 'leave-disabled', enabled: false },
  ] }
  const listSkills = vi.fn(async (_request: { sessionId: SessionId }, _signal: AbortSignal): Promise<MarketResult<MarketCatalog>> => {
    calls.push('list')
    return { ok: true, value: catalog }
  })
  const selectSkills = vi.fn(async (request: { sessionId: SessionId; skills: string[] }): Promise<MarketResult<{ skills: string[] }>> => {
    calls.push('skills')
    return { ok: true, value: { skills: request.skills } }
  })
  const namespaces = { skills: { list: listSkills } }
  const toolCatalog = vi.fn(async () => ({ ok: true, value: { tools: [
    { name: 'web_research', enabled: false }, { name: 'web_search', enabled: false },
    { name: 'terminal', enabled: true, group: undefined as string | undefined },
    { name: 'subagent', enabled: false, group: 'subagents' }, { name: 'workflow', enabled: false, group: 'workflow' },
  ] } }))
  const selectTools = vi.fn(async ({ tools }: { tools: string[] }) => ({ ok: true, value: { tools } }))
  const b = await bench(async (runtime) => {
    class TracedRemote extends Service {
      readonly $host = runtime.remote.$host

      constructor(ctx: Context) {
        super(ctx, 'remote')
      }

      $on(event: string, listener: (...args: never[]) => void): () => void {
        return runtime.remote.$on(event, listener)
      }
    }
    // Keep the runtime's event driver, but exercise Cordis Service tracing for
    // namespace reads; the plain TestRemote object does not trace dotted keys.
    const remoteOwner = new Context()
    runtime.ctx.set('remote', new TracedRemote(remoteOwner) as never)
    onTestFinished(() => remoteOwner.fiber.dispose())
    await provideMarketNamespaces(runtime, { session: { selectSkills, toolCatalog, selectTools },
      ...(options.missing === 'skills' ? {} : { skills: namespaces.skills }),
    })
  })
  onTestFinished(() => b.runtime.dispose())
  b.runtime.ctx.uiWorkspace.openSession(ROOT)
  await b.runtime.flush()
  expect(b.runtime.ctx.uiSession.adapter.current.getSnapshot().key).toBe(ROOT)
  const postMessage = vi.spyOn(window.parent, 'postMessage').mockImplementation(() => {})
  onTestFinished(() => { postMessage.mockRestore() })
  const request = { type: 'wangh:dsh:market-use', sessionId: ROOT, requestId: 'market-1',
    skillId: 'video-production', prompt: 'Make a short video.' }
  const receive = (data: object = request, origin = window.location.origin, source: MessageEventSource | null = window.parent) => {
    window.dispatchEvent(new MessageEvent('message', { data, origin, source }))
  }
  const expectReply = async (ok: boolean, requestId = request.requestId, sessionId = ROOT) => {
    await vi.waitFor(() => {
      expect(postMessage).toHaveBeenCalledWith(expect.objectContaining({
        type: 'wangh:dsh:market-use-result', sessionId, requestId, ok,
      }), window.location.origin)
    })
  }
  const draft = () => b.inputApi(ROOT).state.getSnapshot().draft
  const editorText = () => b.composerApi(ROOT).keyboard!.editor.getEditorState().read(() => $getRoot().getTextContent())
  return { ...b, catalog, calls, listSkills, selectSkills, toolCatalog, selectTools, namespaces,
    request, receive, postMessage, expectReply, draft, editorText }
}

describe('embedded market draft bridge', () => {
  it('enables available subagents together with professional search for a financial report example', async () => {
    const b = await marketBench()
    b.catalog.skills.push({ name: 'investment-assistant', enabled: true })
    b.receive({ ...b.request, skillId: 'investment-assistant', enableSubagents: true, prompt: 'Read this annual report' })
    await b.expectReply(true)
    expect(b.selectTools).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT,
      tools: ['web_research', 'terminal', 'subagent'], subagentsEnabled: true })
    expect(b.draft()).toContain('Read this annual report')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it.each([true, false])('enables investment research once and prepares an unsent draft (already on: %s)', async (enabled) => {
    const b = await marketBench()
    const skillId = 'investment-assistant'
    b.catalog.skills.push({ name: skillId, enabled: false })
    if (enabled) b.toolCatalog.mockResolvedValueOnce({ ok: true, value: { tools: [{ name: 'web_research', enabled }] } })
    b.receive({ ...b.request, skillId, prompt: 'Compare two companies' })
    await b.expectReply(true)
    expect(b.selectSkills).toHaveBeenCalledOnce()
    if (enabled) expect(b.selectTools).not.toHaveBeenCalled()
    else expect(b.selectTools).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT,
      tools: ['web_research', 'terminal'], subagentsEnabled: false })
    expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({ openExtensions: true }), window.location.origin)
    expect(b.draft()).toBe('/investment-assistant Compare two companies\n\n')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('keeps the investment draft usable for uploaded reports without a professional dataset service', async () => {
    const b = await marketBench()
    const skillId = 'investment-assistant'
    b.catalog.skills.push({ name: skillId, enabled: true })
    b.toolCatalog.mockResolvedValueOnce({ ok: true, value: { tools: [] } })
    b.receive({ ...b.request, skillId, prompt: 'Read this filing' })
    await b.expectReply(true)
    expect(b.selectTools).not.toHaveBeenCalled()
    expect(b.draft()).toContain('Read this filing')
    expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({ openExtensions: false }), window.location.origin)
  })

  it.each([true, false])('inserts the requested skill with enabled=%s without changing the mode', async (enabled) => {
    const b = await marketBench({ enabled })
    b.receive({ ...b.request, newWorkDraft: true })
    await b.expectReply(true)
    expect(b.listSkills).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT }, expect.any(AbortSignal))
    if (enabled) {
      expect(b.selectSkills).not.toHaveBeenCalled()
      expect(b.calls).toEqual(['list'])
    } else {
      expect(b.selectSkills).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT,
        skills: ['already-enabled', 'video-production'] })
      expect(b.calls).toEqual(['list', 'skills'])
    }
    expect(b.draft()).toBe('/video-production Make a short video.\n\n')
    expect(b.editorText()).toBe(b.draft())
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('inserts only the command when the example has no prompt', async () => {
    const b = await marketBench()
    b.receive({ ...b.request, prompt: '' })
    await b.expectReply(true)
    expect(b.selectSkills).not.toHaveBeenCalled()
    expect(b.draft()).toBe('/video-production ')
    expect(b.editorText()).toBe(b.draft())
  })

  it.each(['list', 'skills'] as const)('retains the draft and rejects the request when %s fails', async (stage) => {
    const b = await marketBench({ enabled: false })
    const failure = { ok: false as const, error: new RemoteError('gateway/internal', `${stage} unavailable`, {}) }
    if (stage === 'list') b.listSkills.mockResolvedValueOnce(failure)
    if (stage === 'skills') b.selectSkills.mockResolvedValueOnce(failure)
    b.inputApi(ROOT).actions.setDraft('Keep my draft')
    b.receive()
    await b.expectReply(false)
    expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({ error: `${stage} unavailable` }), window.location.origin)
    expect(b.draft()).toBe('Keep my draft')
    expect(b.editorText()).toBe('Keep my draft')
    if (stage !== 'skills') expect(b.selectSkills).not.toHaveBeenCalled()
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it.each(['origin', 'source'] as const)('ignores a market request from another %s', async (mismatch) => {
    const b = await marketBench()
    b.receive(b.request,
      mismatch === 'origin' ? 'https://other.invalid' : window.location.origin,
      mismatch === 'source' ? null : window.parent)
    await b.runtime.flush()
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
    expect(b.draft()).toBe('')
  })

  it('rejects a request for another Session at once without touching the draft', async () => {
    const b = await marketBench()
    b.receive({ ...b.request, sessionId: 'another-session' })
    await b.expectReply(false, b.request.requestId, 'another-session' as SessionId)
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.draft()).toBe('')
  })

  it('reads the catalog once when the market opens, without touching the draft', async () => {
    const b = await marketBench()
    b.receive({ type: 'wangh:dsh:market-prewarm', sessionId: ROOT })
    await vi.waitFor(() => { expect(b.listSkills).toHaveBeenCalledOnce() })
    expect(b.postMessage).not.toHaveBeenCalled()
    expect(b.draft()).toBe('')
  })

  it('ignores a warm-up for another Session', async () => {
    const b = await marketBench()
    b.receive({ type: 'wangh:dsh:market-prewarm', sessionId: 'another-session' })
    await b.runtime.flush()
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
  })

  it('aborts an outstanding catalog read and removes the listener on disposal', async () => {
    const b = await marketBench()
    const pending = Promise.withResolvers<MarketResult<MarketCatalog>>()
    b.listSkills.mockReturnValueOnce(pending.promise)
    b.inputApi(ROOT).actions.setDraft('Keep my draft')
    const state = b.inputApi(ROOT).state
    b.receive()
    await vi.waitFor(() => { expect(b.listSkills).toHaveBeenCalledOnce() })
    const signal = b.listSkills.mock.calls[0]![1]
    await b.feature.dispose()
    expect(signal.aborted).toBe(true)
    pending.resolve({ ok: true, value: b.catalog })
    await b.runtime.flush()
    b.receive({ ...b.request, requestId: 'after-disposal' })
    await b.runtime.flush()
    expect(state.getSnapshot().draft).toBe('Keep my draft')
    expect(b.listSkills).toHaveBeenCalledOnce()
    expect(b.selectSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
  })

  it('does not insert or reply to the previous Session after navigation', async () => {
    const b = await marketBench()
    const pending = Promise.withResolvers<MarketResult<MarketCatalog>>()
    b.listSkills.mockReturnValueOnce(pending.promise)
    b.inputApi(ROOT).actions.setDraft('Root draft')
    b.receive()
    await vi.waitFor(() => { expect(b.listSkills).toHaveBeenCalledOnce() })
    const other = 'market-other' as SessionId
    await b.runtime.sessions.add({ id: other, session: {} })
    b.runtime.ctx.uiWorkspace.openSession(other)
    await b.runtime.flush()
    expect(b.runtime.ctx.uiSession.adapter.current.getSnapshot().key).toBe(other)
    b.inputApi(other).actions.setDraft('Other draft')
    pending.resolve({ ok: true, value: b.catalog })
    await b.runtime.flush()
    expect(b.draft()).toBe('Root draft')
    expect(b.inputApi(other).state.getSnapshot().draft).toBe('Other draft')
    expect(b.postMessage).not.toHaveBeenCalled()
    expect(b.selectSkills).not.toHaveBeenCalled()
    b.receive({ ...b.request, sessionId: other, requestId: 'market-other', prompt: '' })
    await b.expectReply(true, 'market-other', other)
    expect(b.inputApi(other).state.getSnapshot().draft).toBe('/video-production Other draft')
    expect(b.draft()).toBe('Root draft')
  })

  it.each(['skills'] as const)('mounts Conversation before remote.%s arrives and enables the bridge when it is provided', async (missing) => {
    const b = await marketBench({ missing })
    expect(b.entryOf('conversation.session')).toBeDefined()
    b.inputApi(ROOT).actions.setDraft('Keep my draft')
    b.receive()
    await b.runtime.flush()
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
    await provideMarketNamespaces(b.runtime, { [missing]: b.namespaces[missing] })
    await b.runtime.flush()
    b.receive()
    await b.expectReply(true)
    expect(b.draft()).toBe('/video-production Make a short video.\n\nKeep my draft')
    expect(b.editorText()).toBe(b.draft())
  })
})

describe('embedded host draft bridge', () => {
  it('adds a cropped figure and its compact reference together, once, without sending', async () => {
    const b = await marketBench({ missing: 'skills' })
    const input = b.inputApi(ROOT)
    input.actions.setDraft('Explain this result')
    const insertion = { type: 'wangh:dsh:insert-draft', sessionId: ROOT, requestId: 'material-1', text: '',
      passage: { paperId: 'paper-a', filename: 'paper.pdf', page: 5, endPage: 5, label: 'Figure 1 · p. 5',
        text: 'Detailed evidence', translated: false, regionId: 'page-5/fig-1', documentId: 'doc-a' },
      image: { name: 'figure.png', dataUrl: 'data:image/png;base64,iVBORw0KGgo=' } }
    b.receive(insertion)
    b.receive(insertion)
    await vi.waitFor(() => expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({
      requestId: 'material-1', ok: true }), window.location.origin))
    expect(b.draft()).toBe('Explain this result @Figure 1 · p. 5 ')
    expect(input.state.getSnapshot().attachmentIds).toHaveLength(1)
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('appends host context once per request id, before the skill market is available', async () => {
    const b = await marketBench({ missing: 'skills' })
    const insertion = { type: 'wangh:dsh:insert-draft', sessionId: ROOT, requestId: 'paper-1', text: 'Paper A, page 4' }
    b.receive(insertion)
    b.receive(insertion)
    await vi.waitFor(() => {
      expect(b.postMessage.mock.calls.filter(([message]) =>
        (message as { type?: string }).type === 'wangh:dsh:insert-draft-result')).toHaveLength(2)
    })
    expect(b.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:insert-draft-result', sessionId: ROOT,
      requestId: 'paper-1', ok: true }, window.location.origin)
    expect(b.draft()).toBe('Paper A, page 4\n\n')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('refuses context addressed to another Session', async () => {
    const b = await marketBench()
    b.receive({ type: 'wangh:dsh:insert-draft', sessionId: 'other', requestId: 'paper-2', text: 'Paper B' })
    await vi.waitFor(() => {
      expect(b.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:insert-draft-result', sessionId: 'other',
        requestId: 'paper-2', ok: false }, window.location.origin)
    })
    expect(b.draft()).toBe('')
  })

  it('inserts a single compact passage reference and expands its evidence only on send', async () => {
    const b = await marketBench({ missing: 'skills' })
    const input = b.inputApi(ROOT)
    const { injected } = b.conversationApi(ROOT)
    const persist = vi.fn()
    const unbind = injected.bindDraftPersistence(persist)
    input.actions.setDraft('What does this show?')
    const insertion = { type: 'wangh:dsh:insert-draft', sessionId: ROOT, requestId: 'paper-passage', text: '',
      passage: { paperId: 'paper-42', filename: 'Paper [A].pdf', page: 4, endPage: 5,
        label: 'Translation · pp. 4–5', text: 'Selected evidence\nSecond line', translated: true } }
    b.receive(insertion)
    b.receive(insertion)
    await vi.waitFor(() => {
      expect(b.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:insert-draft-result', sessionId: ROOT,
        requestId: insertion.requestId, ok: true }, window.location.origin)
    })
    expect(b.draft()).toBe('What does this show? @Translation · pp. 4–5 ')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    const stored = persist.mock.lastCall?.[0]
    expect(stored?.references).toHaveLength(1)
    unbind()
    input.actions.setDraft('')
    input.actions.setDraft(JSON.parse(JSON.stringify(stored)))
    expect(b.draft()).toBe('What does this show? @Translation · pp. 4–5 ')
    input.actions.submit()
    await vi.waitFor(() => {
      expect(b.sessionFake.prompt).toHaveBeenCalledWith([{
        type: 'text', text: 'What does this show? \n\nTranslated passage from [Paper \\[A\\].pdf (pp. 4-5)](/library/papers/paper-42?page=4)\n\n> Selected evidence\n> Second line',
      }], 'queue', expect.any(AbortSignal), expect.any(String))
    })
  })
})

describe('Conversation inject API', () => {
  it.each(['zh', 'en'])('submits empty continuation input in the %s locale', async (locale) => {
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    await b.runtime.sessions.replaceEvents(ROOT, continuationTurn({ kind: 'error', error: { code: 'SERVER', message: 'busy' } }))
    await b.runtime.sessions.setProjection(ROOT, 'conversationContinuation', SessionSeq(5))
    const composer = b.composerApi(ROOT)
    b.runtime.ctx.locale.setLocale(locale)
    const pending = Promise.withResolvers<Awaited<ReturnType<ISession['prompt']>>>()
    onTestFinished(() => { pending.resolve({ ok: true, value: { accepted: true } }) })
    b.sessionFake.prompt.mockImplementationOnce(() => pending.promise)
    composer.retry!(SessionSeq(5))
    composer.retry!(SessionSeq(5))
    expect(composer.keyboard!.snapshot.phase).toBe('sending')
    await vi.waitFor(() => { expect(b.sessionFake.prompt).toHaveBeenCalledOnce() })
    expect(b.sessionFake.prompt.mock.calls[0]?.[0]).toEqual([])
    expect(b.sessionFake.prompt.mock.calls[0]?.[1]).toBe('queue')
    pending.resolve({ ok: true, value: { accepted: true } })
    await vi.waitFor(() => { expect(composer.keyboard!.snapshot.phase).toBe('plain') })
    expect(composer.keyboard!.snapshot.draft).toBe('')
  })

  it('rechecks the addressed failure, draft, and live activity before continuing', async () => {
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    await b.runtime.sessions.replaceEvents(ROOT, continuationTurn({ kind: 'error', error: { code: 'TIMEOUT', message: 'timeout' } }))
    await b.runtime.sessions.setProjection(ROOT, 'conversationContinuation', SessionSeq(5))
    const composer = b.composerApi(ROOT)
    const input = b.inputApi(ROOT)
    composer.retry!(SessionSeq(1))
    input.actions.setDraft('Keep my new instruction')
    composer.retry!(SessionSeq(5))
    expect(input.state.getSnapshot().draft).toBe('Keep my new instruction')
    input.actions.setDraft('')
    await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.running = true })
    composer.retry!(SessionSeq(5))
    await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.running = false })
    await b.runtime.sessions.appendEvent(ROOT, {
      type: 'event', event: { type: 'turn/start', seq: SessionSeq(6), time: 1, data: { turn: 2 } },
    })
    await b.runtime.sessions.setProjection(ROOT, 'conversationContinuation', null)
    composer.retry!(SessionSeq(5))
    expect(input.state.getSnapshot().draft).toBe('')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('keeps continuation available with injected mode context but excludes pending human steering', async () => {
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    await b.runtime.sessions.setProjection(ROOT, 'conversationContinuation', SessionSeq(5))
    const composer = b.composerApi(ROOT)
    const context = { id: 'context', role: 'user', content: [{ type: 'text', text: 'approval policy context' }], source: { kind: 'user-approval' } }
    const inbox: InboxWireState = { 'next-turn': [], 'next-step': [context] }
    await b.runtime.sessions.setProjection(ROOT, 'inbox', inbox)
    const user = createUserMessage({ content: [{ type: 'text', text: 'new instruction' }], source: { kind: 'user' } })
    await b.runtime.sessions.setProjection(ROOT, 'inbox', { ...inbox, 'next-step': [context, user] })
    composer.retry!(SessionSeq(5))
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    await b.runtime.sessions.setProjection(ROOT, 'inbox', inbox)
    composer.retry!(SessionSeq(5))
    await vi.waitFor(() => { expect(b.sessionFake.prompt).toHaveBeenCalledOnce() })
    expect(b.sessionFake.prompt.mock.calls[0]?.[0]).toEqual([])
  })

  it.each(['next-turn', 'pending', 'block', 'attachment', 'subagent', 'removed', 'closed'] as const)(
    'rejects a stale continuation click after %s changes', async (condition) => {
      const b = await bench()
      onTestFinished(() => b.runtime.dispose())
      await b.runtime.sessions.setProjection(ROOT, 'conversationContinuation', SessionSeq(5))
      const composer = b.composerApi(ROOT)
      switch (condition) {
        case 'pending':
          await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.pendingSubmissions = [{ requestId: 'pending' as SessionRequestId, placement: 'transcript', time: 0, text: 'newer message', attachments: [] }] })
          break
        case 'next-turn':
          await b.runtime.sessions.setProjection(ROOT, 'inbox', { 'next-turn': [createUserMessage({ content: [{ type: 'text', text: 'queued' }], source: { kind: 'user' } })], 'next-step': [] })
          break
        case 'block':
          b.runtime.ctx.conversation.blocks.set(ROOT, { reason: 'Choose a model' })
          break
        case 'attachment':
          expect(composer.addFiles?.([new File([Uint8Array.of(1)], 'draft.pdf', { type: 'application/pdf' })])).toBeNull()
          break
        case 'subagent':
          await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.subagent = { address: { parentSessionId: ROOT, childSessionId: ROOT, mode: 'continuable' } } })
          break
        case 'removed':
          await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.removed = true })
          break
        case 'closed':
          await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.openState = 'error' })
          break
      }
      const before = b.inputApi(ROOT).state.getSnapshot().draft
      composer.retry!(SessionSeq(5))
      expect(b.inputApi(ROOT).state.getSnapshot().draft).toBe(before)
      expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    },
  )

  it.each(['refused', 'failed'] as const)('keeps continuation input empty and exposes submission failure when %s', async (outcome) => {
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    await b.runtime.sessions.setProjection(ROOT, 'conversationContinuation', SessionSeq(5))
    const composer = b.composerApi(ROOT)
    if (outcome === 'refused') b.sessionFake.prompt.mockImplementationOnce(async () => {
      const error = new RemoteError('gateway/internal', 'request refused', {})
      await b.runtime.sessions.updateSessionSnapshot(ROOT, (state) => { state.promptError = { op: 'send', error } })
      return { ok: false, error }
    })
    else b.sessionFake.prompt.mockRejectedValueOnce(new Error('connection lost'))
    composer.retry!(SessionSeq(5))
    await vi.waitFor(() => { expect(b.sessionFake.prompt).toHaveBeenCalledOnce(); expect(composer.keyboard!.snapshot.phase).toBe('plain') })
    expect(composer.keyboard!.snapshot.draft).toBe('')
    if (outcome === 'refused') expect(b.runtime.sessions.binding(ROOT)!.session.getSnapshot().promptError?.error.message).toBe('request refused')
    else expect(composer.hooks.notices.getSnapshot()).toMatchObject({ level: 'error', text: 'connection lost' })
    composer.retry!(SessionSeq(5))
    await vi.waitFor(() => { expect(b.sessionFake.prompt).toHaveBeenCalledTimes(2) })
  })

  it('renders literal quote text through the actual Factory and keyed node registration', async () => {
    const b = await bench(undefined, true)
    onTestFinished(() => b.runtime.dispose())
    const errors = vi.fn()
    const unsubscribe = b.slots.onEntryError(errors)
    onTestFinished(unsubscribe)
    await vi.waitFor(() => { expect(document.querySelector('[data-quote-preview-text]')?.textContent).toBe('@literal /review') })
    expect(document.querySelector('[data-slot-error]')).toBeNull()
    expect(errors).not.toHaveBeenCalled()
  })

  it.each([true, false])('enables investment research once and prepares an unsent draft (already on: %s)', async (enabled) => {
    const b = await marketBench()
    const skillId = 'investment-assistant'
    b.catalog.skills.push({ name: skillId, enabled: false })
    if (enabled) b.toolCatalog.mockResolvedValueOnce({ ok: true, value: { tools: [{ name: 'web_research', enabled }] } })
    b.receive({ ...b.request, skillId, prompt: 'Compare two companies' })
    await b.expectReply(true)
    expect(b.selectSkills).toHaveBeenCalledOnce()
    if (enabled) expect(b.selectTools).not.toHaveBeenCalled()
    else expect(b.selectTools).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT,
      tools: ['web_research', 'terminal'], subagentsEnabled: false })
    expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({ openExtensions: true }), window.location.origin)
    expect(b.draft()).toBe('/investment-assistant Compare two companies\n\n')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('keeps the investment draft usable for uploaded reports without a professional dataset service', async () => {
    const b = await marketBench()
    const skillId = 'investment-assistant'
    b.catalog.skills.push({ name: skillId, enabled: true })
    b.toolCatalog.mockResolvedValueOnce({ ok: true, value: { tools: [] } })
    b.receive({ ...b.request, skillId, prompt: 'Read this filing' })
    await b.expectReply(true)
    expect(b.selectTools).not.toHaveBeenCalled()
    expect(b.draft()).toContain('Read this filing')
    expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({ openExtensions: false }), window.location.origin)
  })

  it.each([true, false])('inserts the requested skill with enabled=%s without changing the mode', async (enabled) => {
    const b = await marketBench({ enabled })
    b.receive({ ...b.request, newWorkDraft: true })
    await b.expectReply(true)
    expect(b.listSkills).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT }, expect.any(AbortSignal))
    if (enabled) {
      expect(b.selectSkills).not.toHaveBeenCalled()
      expect(b.calls).toEqual(['list'])
    } else {
      expect(b.selectSkills).toHaveBeenCalledExactlyOnceWith({ sessionId: ROOT,
        skills: ['already-enabled', 'video-production'] })
      expect(b.calls).toEqual(['list', 'skills'])
    }
    expect(b.draft()).toBe('/video-production Make a short video.\n\n')
    expect(b.editorText()).toBe(b.draft())
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('inserts only the command when the example has no prompt', async () => {
    const b = await marketBench()
    b.receive({ ...b.request, prompt: '' })
    await b.expectReply(true)
    expect(b.selectSkills).not.toHaveBeenCalled()
    expect(b.draft()).toBe('/video-production ')
    expect(b.editorText()).toBe(b.draft())
  })

  it.each(['list', 'skills'] as const)('retains the draft and rejects the request when %s fails', async (stage) => {
    const b = await marketBench({ enabled: false })
    const failure = { ok: false as const, error: new RemoteError('gateway/internal', `${stage} unavailable`, {}) }
    if (stage === 'list') b.listSkills.mockResolvedValueOnce(failure)
    if (stage === 'skills') b.selectSkills.mockResolvedValueOnce(failure)
    b.inputApi(ROOT).actions.setDraft('Keep my draft')
    b.receive()
    await b.expectReply(false)
    expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({ error: `${stage} unavailable` }), window.location.origin)
    expect(b.draft()).toBe('Keep my draft')
    expect(b.editorText()).toBe('Keep my draft')
    if (stage !== 'skills') expect(b.selectSkills).not.toHaveBeenCalled()
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it.each(['origin', 'source'] as const)('ignores a market request from another %s', async (mismatch) => {
    const b = await marketBench()
    b.receive(b.request,
      mismatch === 'origin' ? 'https://other.invalid' : window.location.origin,
      mismatch === 'source' ? null : window.parent)
    await b.runtime.flush()
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
    expect(b.draft()).toBe('')
  })

  it('rejects a request for another Session at once without touching the draft', async () => {
    const b = await marketBench()
    b.receive({ ...b.request, sessionId: 'another-session' })
    await b.expectReply(false, b.request.requestId, 'another-session' as SessionId)
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.draft()).toBe('')
  })

  it('reads the catalog once when the market opens, without touching the draft', async () => {
    const b = await marketBench()
    b.receive({ type: 'wangh:dsh:market-prewarm', sessionId: ROOT })
    await vi.waitFor(() => { expect(b.listSkills).toHaveBeenCalledOnce() })
    expect(b.postMessage).not.toHaveBeenCalled()
    expect(b.draft()).toBe('')
  })

  it('ignores a warm-up for another Session', async () => {
    const b = await marketBench()
    b.receive({ type: 'wangh:dsh:market-prewarm', sessionId: 'another-session' })
    await b.runtime.flush()
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
  })

  it('aborts an outstanding catalog read and removes the listener on disposal', async () => {
    const b = await marketBench()
    const pending = Promise.withResolvers<MarketResult<MarketCatalog>>()
    b.listSkills.mockReturnValueOnce(pending.promise)
    b.inputApi(ROOT).actions.setDraft('Keep my draft')
    const state = b.inputApi(ROOT).state
    b.receive()
    await vi.waitFor(() => { expect(b.listSkills).toHaveBeenCalledOnce() })
    const signal = b.listSkills.mock.calls[0]![1]
    await b.feature.dispose()
    expect(signal.aborted).toBe(true)
    pending.resolve({ ok: true, value: b.catalog })
    await b.runtime.flush()
    b.receive({ ...b.request, requestId: 'after-disposal' })
    await b.runtime.flush()
    expect(state.getSnapshot().draft).toBe('Keep my draft')
    expect(b.listSkills).toHaveBeenCalledOnce()
    expect(b.selectSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
  })

  it('does not insert or reply to the previous Session after navigation', async () => {
    const b = await marketBench()
    const pending = Promise.withResolvers<MarketResult<MarketCatalog>>()
    b.listSkills.mockReturnValueOnce(pending.promise)
    b.inputApi(ROOT).actions.setDraft('Root draft')
    b.receive()
    await vi.waitFor(() => { expect(b.listSkills).toHaveBeenCalledOnce() })
    const other = 'market-other' as SessionId
    await b.runtime.sessions.add({ id: other, session: {} })
    b.runtime.ctx.uiWorkspace.openSession(other)
    await b.runtime.flush()
    expect(b.runtime.ctx.uiSession.adapter.current.getSnapshot().key).toBe(other)
    b.inputApi(other).actions.setDraft('Other draft')
    pending.resolve({ ok: true, value: b.catalog })
    await b.runtime.flush()
    expect(b.draft()).toBe('Root draft')
    expect(b.inputApi(other).state.getSnapshot().draft).toBe('Other draft')
    expect(b.postMessage).not.toHaveBeenCalled()
    expect(b.selectSkills).not.toHaveBeenCalled()
    b.receive({ ...b.request, sessionId: other, requestId: 'market-other', prompt: '' })
    await b.expectReply(true, 'market-other', other)
    expect(b.inputApi(other).state.getSnapshot().draft).toBe('/video-production Other draft')
    expect(b.draft()).toBe('Root draft')
  })

  it.each(['skills'] as const)('mounts Conversation before remote.%s arrives and enables the bridge when it is provided', async (missing) => {
    const b = await marketBench({ missing })
    expect(b.entryOf('conversation.session')).toBeDefined()
    b.inputApi(ROOT).actions.setDraft('Keep my draft')
    b.receive()
    await b.runtime.flush()
    expect(b.listSkills).not.toHaveBeenCalled()
    expect(b.postMessage).not.toHaveBeenCalled()
    await provideMarketNamespaces(b.runtime, { [missing]: b.namespaces[missing] })
    await b.runtime.flush()
    b.receive()
    await b.expectReply(true)
    expect(b.draft()).toBe('/video-production Make a short video.\n\nKeep my draft')
    expect(b.editorText()).toBe(b.draft())
  })
})

describe('embedded host draft bridge', () => {
  it('adds a cropped figure and its compact reference together, once, without sending', async () => {
    const b = await marketBench({ missing: 'skills' })
    const input = b.inputApi(ROOT)
    input.actions.setDraft('Explain this result')
    const insertion = { type: 'wangh:dsh:insert-draft', sessionId: ROOT, requestId: 'material-1', text: '',
      passage: { paperId: 'paper-a', filename: 'paper.pdf', page: 5, endPage: 5, label: 'Figure 1 · p. 5',
        text: 'Detailed evidence', translated: false, regionId: 'page-5/fig-1', documentId: 'doc-a' },
      image: { name: 'figure.png', dataUrl: 'data:image/png;base64,iVBORw0KGgo=' } }
    b.receive(insertion)
    b.receive(insertion)
    await vi.waitFor(() => expect(b.postMessage).toHaveBeenCalledWith(expect.objectContaining({
      requestId: 'material-1', ok: true }), window.location.origin))
    expect(b.draft()).toBe('Explain this result @Figure 1 · p. 5 ')
    expect(input.state.getSnapshot().attachmentIds).toHaveLength(1)
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('appends host context once per request id, before the skill market is available', async () => {
    const b = await marketBench({ missing: 'skills' })
    const insertion = { type: 'wangh:dsh:insert-draft', sessionId: ROOT, requestId: 'paper-1', text: 'Paper A, page 4' }
    b.receive(insertion)
    b.receive(insertion)
    await vi.waitFor(() => {
      expect(b.postMessage.mock.calls.filter(([message]) =>
        (message as { type?: string }).type === 'wangh:dsh:insert-draft-result')).toHaveLength(2)
    })
    expect(b.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:insert-draft-result', sessionId: ROOT,
      requestId: 'paper-1', ok: true }, window.location.origin)
    expect(b.draft()).toBe('Paper A, page 4\n\n')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
  })

  it('refuses context addressed to another Session', async () => {
    const b = await marketBench()
    b.receive({ type: 'wangh:dsh:insert-draft', sessionId: 'other', requestId: 'paper-2', text: 'Paper B' })
    await vi.waitFor(() => {
      expect(b.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:insert-draft-result', sessionId: 'other',
        requestId: 'paper-2', ok: false }, window.location.origin)
    })
    expect(b.draft()).toBe('')
  })

  it('inserts a single compact passage reference and expands its evidence only on send', async () => {
    const b = await marketBench({ missing: 'skills' })
    const input = b.inputApi(ROOT)
    const { injected } = b.conversationApi(ROOT)
    const persist = vi.fn()
    const unbind = injected.bindDraftPersistence(persist)
    input.actions.setDraft('What does this show?')
    const insertion = { type: 'wangh:dsh:insert-draft', sessionId: ROOT, requestId: 'paper-passage', text: '',
      passage: { paperId: 'paper-42', filename: 'Paper [A].pdf', page: 4, endPage: 5,
        label: 'Translation · pp. 4–5', text: 'Selected evidence\nSecond line', translated: true } }
    b.receive(insertion)
    b.receive(insertion)
    await vi.waitFor(() => {
      expect(b.postMessage).toHaveBeenCalledWith({ type: 'wangh:dsh:insert-draft-result', sessionId: ROOT,
        requestId: insertion.requestId, ok: true }, window.location.origin)
    })
    expect(b.draft()).toBe('What does this show? @Translation · pp. 4–5 ')
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    const stored = persist.mock.lastCall?.[0]
    expect(stored?.references).toHaveLength(1)
    unbind()
    input.actions.setDraft('')
    input.actions.setDraft(JSON.parse(JSON.stringify(stored)))
    expect(b.draft()).toBe('What does this show? @Translation · pp. 4–5 ')
    input.actions.submit()
    await vi.waitFor(() => {
      expect(b.sessionFake.prompt).toHaveBeenCalledWith([{
        type: 'text', text: 'What does this show? \n\nTranslated passage from [Paper \\[A\\].pdf (pp. 4-5)](/library/papers/paper-42?page=4)\n\n> Selected evidence\n> Second line',
      }], 'queue', expect.any(AbortSignal), expect.any(String))
    })
  })
})

describe('Conversation inject API', () => {
  it('owns the File action, reads its mounted composer availability, and unregisters on disposal', async () => {
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    const contributions = new Map<string, CommandContribution>()
    const registry = {
      register: (contribution: CommandContribution) => {
        contributions.set(contribution.name, contribution)
        return () => { contributions.delete(contribution.name) }
      },
    } satisfies Pick<CommandUiContract, 'register'>
    b.runtime.ctx.provide('commandUi', registry)
    await vi.waitFor(() => { expect(contributions.has('file')).toBe(true) })
    const file = contributions.get('file')!
    const target = { sessionId: ROOT }
    expect(file.label!()).toBe('文件')
    expect(file.available(target)).toBe(false)
    expect(file.available({ sessionId: 'missing' as SessionId })).toBe(false)
    if (file.ui.kind !== 'action') throw new Error('File must be an action')
    file.ui.run({ sessionId: 'missing' as SessionId })
    const keyboard = b.composerApi(ROOT).keyboard!
    const open = vi.fn()
    let available = true
    const unbind = keyboard.bindFilePicker({ open, available: () => available })
    expect(file.available(target)).toBe(true)
    file.ui.run(target)
    expect(open).toHaveBeenCalledOnce()
    available = false
    expect(file.available(target)).toBe(false)
    file.ui.run(target)
    expect(open).toHaveBeenCalledOnce()
    const replacement = vi.fn()
    const removeReplacement = keyboard.bindFilePicker({ open: replacement, available: () => true })
    unbind()
    expect(file.available(target)).toBe(true)
    file.ui.run(target)
    expect(replacement).toHaveBeenCalledOnce()
    removeReplacement()
    expect(file.available(target)).toBe(false)
    file.ui.run(target)
    expect(replacement).toHaveBeenCalledOnce()
    await b.feature.dispose()
    expect(contributions.size).toBe(0)
  })

  it('assembles the target-neutral read face without Session side effects', async () => {
    const b = await bench()
    const { injected } = b.conversationApi(ROOT)
    expect(b.sessionFake.loadOlder).not.toHaveBeenCalled()
    expect(Object.keys(injected)).toEqual(['hooks', 'bindDraftPersistence', 'openView'])
    expect(b.viewSource(ROOT).getSnapshot()).toEqual([])
    await b.runtime.dispose()
  })

  it('offers Inspect only while a registered tool-call inspector is visible', async () => {
    const b = await bench()
    const body = b.conversationApi(ROOT)
    const source = body.injected.hooks.inspectCall
    const changed = vi.fn()
    const unsubscribe = source.subscribe(changed)
    expect(source.getSnapshot()).toBeUndefined()
    const removeDefinition = b.runtime.ctx.uiConversation.views.register({
      target: 'trajectory',
      accepts: ['tool-call'],
      create: () => ({ empty: null, replace: () => null, apply: () => null }),
    })
    expect(source.getSnapshot()).toBeUndefined()
    const removeView = b.slots.register(
      { name: 'conversation.view', id: 'trajectory' }, (() => null) as never,
    )
    await b.runtime.flush()
    const inspect = source.getSnapshot()!
    expect(inspect).toBeTypeOf('function')
    expect(source.getSnapshot()).toBe(inspect)
    inspect('call-1')
    expect(body.instance.store.getSnapshot().viewRequest).toEqual({ view: 'trajectory', focus: { kind: 'tool-call', callId: 'call-1' } })
    await b.runtime.ctx.configForms.developerTools.setEnabled(false)
    expect(source.getSnapshot()).toBeUndefined()
    await b.runtime.ctx.configForms.developerTools.setEnabled(true)
    expect(source.getSnapshot()).toBe(inspect)
    // Trajectory still owns inspection while both Views are visible; hiding
    // it must leave a third-party View's inspection capability reachable.
    const removePipelineDefinition = b.runtime.ctx.uiConversation.views.register({
      target: 'pipeline',
      accepts: ['tool-call'],
      create: () => ({ empty: null, replace: () => null, apply: () => null }),
    })
    const removePipelineView = b.slots.register(
      { name: 'conversation.view', id: 'pipeline' }, (() => null) as never,
    )
    await b.runtime.flush()
    expect(source.getSnapshot()).toBe(inspect)
    await b.runtime.ctx.configForms.developerTools.setEnabled(false)
    const pipelineInspect = source.getSnapshot()!
    expect(pipelineInspect).toBeTypeOf('function')
    pipelineInspect('call-2')
    expect(body.instance.store.getSnapshot().viewRequest).toEqual({ view: 'pipeline', focus: { kind: 'tool-call', callId: 'call-2' } })
    await b.runtime.ctx.configForms.developerTools.setEnabled(true)
    removePipelineView()
    removePipelineDefinition()
    await b.runtime.flush()
    expect(source.getSnapshot()).toBe(inspect)
    removeView()
    await b.runtime.flush()
    expect(source.getSnapshot()).toBeUndefined()
    inspect('stale-call')
    expect(body.instance.store.getSnapshot().viewRequest?.focus).not.toEqual({ kind: 'tool-call', callId: 'stale-call' })
    expect(changed).toHaveBeenCalled()
    unsubscribe()
    changed.mockClear()
    removeDefinition()
    expect(changed).not.toHaveBeenCalled()
    await b.runtime.dispose()
  })

  it('offers request inspection independently of tool-call inspection', async () => {
    const b = await bench()
    const body = b.conversationApi(ROOT)
    const source = body.injected.hooks.inspectRequest
    expect(source.getSnapshot()).toBeUndefined()
    const removeDefinition = b.runtime.ctx.uiConversation.views.register({
      target: 'trajectory',
      accepts: ['request'],
      create: () => ({ empty: null, replace: () => null, apply: () => null }),
    })
    expect(source.getSnapshot()).toBeUndefined()
    const removeView = b.slots.register(
      { name: 'conversation.view', id: 'trajectory' }, (() => null) as never,
    )
    await b.runtime.flush()
    const inspect = source.getSnapshot()
    expect(inspect).toBeTypeOf('function')
    inspect?.(3, 2)
    expect(body.instance.store.getSnapshot().viewRequest).toEqual({ view: 'trajectory', focus: { kind: 'request', turn: 3, step: 2 } })
    // A tool-call-only target does not answer request inspection.
    expect(body.injected.hooks.inspectCall.getSnapshot()).toBeUndefined()
    removeView()
    removeDefinition()
    await b.runtime.dispose()
  })

  it('activates a target before committing an explicit View selection', async () => {
    const b = await bench()
    const binding = b.runtime.ctx.uiConversation.binding(ROOT)
    const activate = vi.spyOn(binding, 'activate')
    const removeChat = b.slots.register(
      { name: 'conversation.view', id: 'chat', order: 0 },
      (() => null) as never,
    )
    const removeTrajectory = b.slots.register(
      { name: 'conversation.view', id: 'trajectory', order: 10 },
      (() => null) as never,
    )
    const removeDefinition = b.runtime.ctx.uiConversation.views.register({
      target: 'trajectory',
      accepts: ['tool-call'],
      create: () => ({ empty: null, replace: () => null, apply: () => null }),
    })
    await b.runtime.flush()
    activate.mockClear()

    const body = b.conversationApi(ROOT)
    // A focus kind the target does not accept neither selects it nor queues a request.
    const before = body.instance.store.getSnapshot()
    body.injected.openView('trajectory', { kind: 'request', turn: 1, step: 1 })
    expect(body.instance.store.getSnapshot()).toBe(before)
    expect(before.viewRequest).toBeNull()
    body.injected.openView('trajectory', { kind: 'tool-call', callId: 'call-1' })
    expect(activate).toHaveBeenLastCalledWith('trajectory')
    expect(body.instance.store.getSnapshot()).toMatchObject({
      view: 'trajectory',
      viewRequest: { view: 'trajectory', focus: { kind: 'tool-call', callId: 'call-1' } },
    })

    const header = b.headerApi(ROOT)
    header.injected.selectView('chat')
    expect(activate).toHaveBeenLastCalledWith('chat')
    expect(header.instance.store.getSnapshot().view).toBe('chat')

    removeTrajectory()
    await b.runtime.flush()
    activate.mockClear()
    body.injected.openView('trajectory', { kind: 'tool-call', callId: 'hidden-call' })
    expect(activate).not.toHaveBeenCalled()
    expect(body.instance.store.getSnapshot().view).toBe('chat')
    removeDefinition()
    removeChat()
    await b.runtime.dispose()
  })

  it('restores the selected View when a cached Session becomes Provider-bound', async () => {
    const b = await bench()
    const binding = b.runtime.ctx.uiConversation.binding(ROOT)
    const activate = vi.spyOn(binding, 'activate')
    const removeChat = b.slots.register(
      { name: 'conversation.view', id: 'chat', order: 0 },
      (() => null) as never,
    )
    let removeCustom: (() => void) | undefined
    try {
      await b.runtime.flush()
      localStorage.setItem(`dsh.conversation.${ROOT}`, JSON.stringify({
        draft: '', view: 'custom', viewRequest: null,
      }))

      b.runtime.ctx.uiSession.adapter.bindingSource(b.rootReference).getSnapshot()
      expect(activate).toHaveBeenLastCalledWith('chat')
      activate.mockClear()

      removeCustom = b.slots.register(
        { name: 'conversation.view', id: 'custom', order: 10 },
        (() => null) as never,
      )
      await b.runtime.flush()
      expect(activate).toHaveBeenLastCalledWith('custom')
      activate.mockClear()

      using mainReference = b.runtime.sessions.retain(ROOT, { source: 'mainView', facets: { conversation: true } })
      await b.runtime.flush()
      expect(mainReference.sessionId).toBe(ROOT)
      expect(activate).not.toHaveBeenCalled()
    } finally {
      removeCustom?.()
      removeChat()
      await b.runtime.dispose()
    }
  })

  it('submits through the provided input machine and mirrors accepted draft edits', async () => {
    const b = await bench()
    const { injected } = b.conversationApi(ROOT)
    const { state, actions } = b.inputApi(ROOT)
    actions.setDraft('   ')
    actions.submit()
    expect(b.sessionFake.prompt).not.toHaveBeenCalled()
    expect(state.getSnapshot().draft).toBe('   ')

    actions.setDraft('hello')
    actions.submit()
    // The Host owns acceptance: draft survives the asynchronous preparation.
    expect(state.getSnapshot().draft).toBe('hello')
    await vi.waitFor(() => {
      expect(b.sessionFake.prompt).toHaveBeenCalledWith(
        [{ type: 'text', text: 'hello' }], 'queue', expect.any(AbortSignal), expect.any(String),
      )
    })

    await vi.waitFor(() => { expect(state.getSnapshot().draft).toBe('') })

    b.sessionFake.prompt.mockResolvedValueOnce({
      ok: false, error: new RemoteError('session/agent-busy', 'busy', { reason: 'busy' }),
    })
    actions.setDraft('retry me')
    actions.submit()
    await vi.waitFor(() => { expect(b.sessionFake.prompt).toHaveBeenCalledTimes(2) })
    await Promise.resolve()
    expect(state.getSnapshot().draft).toBe('retry me')

    const mirrored: string[] = []
    const unbind = injected.bindDraftPersistence(draft => mirrored.push(draft.text))
    actions.setDraft('mirrored text')
    expect(mirrored).toEqual(['mirrored text'])
    unbind()
    expect(b.inputApi(ROOT).state).toBe(state)

    b.sessionFake.cancel.mockResolvedValueOnce({
      ok: false, error: new RemoteError('gateway/internal', 'stop failed', {}),
    })
    b.composerApi(ROOT).stop!()
    await vi.waitFor(() => { expect(b.sessionFake.cancel).toHaveBeenCalledOnce() })
    await b.runtime.dispose()
  })

  it('releases a draft attachment only after the input shell accepts its removal', async () => {
    const b = await bench()
    const composer = b.composerApi(ROOT)
    expect(composer.addFiles?.([
      new File([Uint8Array.of(1)], 'draft.pdf', { type: 'application/pdf' }),
    ])).toBeNull()
    const controller = b.runtime.ctx.get('conversation') as unknown as {
      releaseDraftAttachment(id: string): void
    }
    const release = vi.spyOn(controller, 'releaseDraftAttachment')
    const input = b.inputApi(ROOT).actions
    const remove = vi.spyOn(input, 'removeAttachment').mockReturnValue(false)
    const draft = composer.resolveDraftAttachments?.(
      b.inputApi(ROOT).state.getSnapshot().attachmentIds,
    )[0]
    if (draft === undefined) throw new Error('missing draft attachment')

    composer.removeAttachment?.(draft.id)
    expect(release).not.toHaveBeenCalled()
    remove.mockReturnValueOnce(true)
    composer.removeAttachment?.(draft.id)
    expect(release).toHaveBeenCalledWith(draft.id)
    await b.runtime.dispose()
  })

  it('cites shell-named files and folders as @ references and refuses folders without the shell bridge', async () => {
    const browser = await bench()
    const folder = new File([], 'project')
    expect(browser.composerApi(ROOT).addFiles?.([folder], new Set([folder])))
      .toBe('只有桌面端支持添加文件夹，浏览器里请添加单个文件')
    expect(browser.inputApi(ROOT).state.getSnapshot().attachmentIds).toEqual([])
    await browser.runtime.dispose()

    const paths = new Map([['project', '/Users/me/my project'], ['notes.md', '/Users/me/notes.md'], ['shot.png', '/Users/me/shot.png']])
    vi.stubGlobal('__DSH_HOST_PATHS__', { pathFor: (file: File) => paths.get(file.name) ?? '' })
    try {
      const desktop = await bench()
      const composer = desktop.composerApi(ROOT)
      const { state } = desktop.inputApi(ROOT)
      const note = new File([Uint8Array.of(1)], 'notes.md', { type: 'text/markdown' })
      const shot = new File([Uint8Array.of(2)], 'shot.png', { type: 'image/png' })
      const pasted = new File([Uint8Array.of(3)], 'pasted.bin', { type: 'application/octet-stream' })
      expect(composer.addFiles?.([folder, note, shot, pasted], new Set([folder]))).toBeNull()
      // The folder and the file became references in the draft; the image and the pathless bytes stayed drafts.
      expect(state.getSnapshot().draft).toBe('@"/Users/me/my project/" @/Users/me/notes.md ')
      const drafts = composer.resolveDraftAttachments?.(state.getSnapshot().attachmentIds) ?? []
      expect(drafts.map(draft => draft.kind)).toEqual(['image', 'file'])
      await vi.waitFor(() => { expect(desktop.rootUpload).toHaveBeenCalledOnce() })
      // A directory the shell cannot name is refused even with the bridge present.
      const nameless = new File([], 'nameless')
      expect(composer.addFiles?.([nameless], new Set([nameless])))
        .toBe('无法获取文件夹路径，请重新拖入')
      await desktop.runtime.dispose()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('preserves selected text and file order and restores pasted directory chips from the draft', async () => {
    vi.stubGlobal('__DSH_HOST_PATHS__', { pathFor: (file: File) => `/proj/${file.name}` })
    onTestFinished(() => { vi.unstubAllGlobals(); cleanup() })
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    const composer = b.composerApi(ROOT)
    const editor = composer.keyboard!.editor
    const { state, actions } = b.inputApi(ROOT)
    actions.setDraft('读取')
    editor.update(() => {
      const text = $getRoot().getAllTextNodes()[0]
      if (text === undefined || !$isTextNode(text)) throw new Error('expected text selection')
      text.select(0, 2)
    }, { discrete: true })
    const off = registerComposerKeymap(editor, {
      arbitrate: () => 'pass', space: () => false, dismissPopup: () => {}, recallHistory: () => false,
      canSubmit: () => true, submit: () => {}, pasteText: (text) => { composer.keyboard!.paste(text) },
      intakeFiles: (files, directories) => { expect(composer.addFiles?.(files, directories)).toBeNull() },
    })
    onTestFinished(off)
    const folder = new File([], 'my project')
    const files = [new File([], 'a.txt'), folder, new File([], 'b.txt')]
    const event = new KeyboardEvent('paste', { cancelable: true })
    Object.defineProperty(event, 'clipboardData', { value: {
      items: files.map(file => ({
        kind: 'file', getAsFile: () => file, webkitGetAsEntry: () => ({ isDirectory: file === folder }),
      })), getData: () => '',
    } })
    editor.update(() => { editor.dispatchCommand(PASTE_COMMAND, event) }, { discrete: true })
    // The Session works in `/proj`; each path still stays absolute, so it names the same file after the Session moves.
    expect(state.getSnapshot().draft).toBe('读取 @/proj/a.txt @"/proj/my project/" @/proj/b.txt ')
    const renderText = createUserTextFixture()
    const view = render(<div>{renderText({ text: state.getSnapshot().draft, facts: {} })}</div>)
    expect(view.container.querySelector('[data-ref-chip="folder"]')?.textContent).toBe('my project')
    expect(view.container.querySelector('[data-ref-chip="folder"]')?.getAttribute('title')).toBe('@"/proj/my project/"')
  })

  it('rejects the whole file batch before changing the draft when a later path is unrepresentable', async () => {
    vi.stubGlobal('__DSH_HOST_PATHS__', { pathFor: (file: File) => `/proj/${file.name}` })
    onTestFinished(() => { vi.unstubAllGlobals() })
    const b = await bench()
    onTestFinished(() => b.runtime.dispose())
    const { state, actions } = b.inputApi(ROOT)
    actions.setDraft('keep this text')
    for (const name of ['bad"name', 'bad\nname']) {
      const files = [new File([], 'good.txt'), new File([], name)]
      expect(b.composerApi(ROOT).addFiles?.(files)).toBe('路径含有无法引用的字符，请改名后再试')
      expect(state.getSnapshot().draft).toBe('keep this text')
      expect(state.getSnapshot().attachmentIds).toEqual([])
      expect(b.rootUpload).not.toHaveBeenCalled()
    }
  })

  it('fails loud for an unknown binding or an unloaded scoped service', async () => {
    const b = await bench()
    const entry = b.entryOf('conversation.composer.bar')
    const injectBar = entry.inject as unknown as (
      sessionId: SessionId | undefined,
    ) => ComposerBarInjected
    expect(() => { injectBar('ghost' as SessionId).stop!() }).toThrow(/resolved no binding/)

    const absent = injectBar(undefined)
    expect(absent.keyboard).toBeUndefined()
    expect(absent.toggleCommandMenu).toBeUndefined()
    expect(absent.stop).toBeUndefined()
    expect(absent.hooks.notices.getSnapshot()).toBeNull()
    expect(absent.hooks.lexicon.getSnapshot().size).toBe(0)
    expect(absent.hooks.menuLauncher.getSnapshot()).toBeNull()

    const stop = injectBar(ROOT).stop!
    await b.feature.dispose()
    expect(() => { stop() }).toThrow(/unavailable through the session scope/)
    await b.runtime.dispose()
  })

  it('moves a draft only when Workspace navigation changes Session', async () => {
    const b = await bench()
    const { state, actions } = b.inputApi(ROOT)
    actions.setDraft('carry me')
    expect(b.composerApi(ROOT).addFiles?.([
      new File([Uint8Array.of(1)], 'draft.pdf', { type: 'application/pdf' }),
    ])).toBeNull()
    await vi.waitFor(() => { expect(b.rootUpload).toHaveBeenCalledOnce() })

    b.connectWorkspace.mockResolvedValueOnce(ROOT)
    await b.selectWorkspace(ROOT, 'workspace-1' as WorkspaceId)
    expect(b.opened).toHaveBeenCalledWith(ROOT)
    expect(state.getSnapshot().draft).toBe('carry me')

    const other = 'other-1' as SessionId
    const targetUpload = vi.fn(() => Promise.resolve({
      ok: true,
      value: {
        receiptId: 'target-receipt' as never,
        file: { attachmentId: 'target-file' as never, name: 'draft.pdf', bytes: 1 },
      },
    }))
    b.uploads.set(other, targetUpload)
    await b.runtime.sessions.add({ id: other, session: {} })
    b.connectWorkspace.mockResolvedValueOnce(other)
    await b.selectWorkspace(ROOT, 'workspace-2' as WorkspaceId)
    expect(b.opened).toHaveBeenCalledWith(other)
    expect(state.getSnapshot().draft).toBe('')
    expect(b.inputApi(other).state.getSnapshot().draft).toBe('carry me')
    await vi.waitFor(() => { expect(targetUpload).toHaveBeenCalledOnce() })
    expect(b.inputApi(other).state.getSnapshot().attachmentIds).toHaveLength(1)
    await b.runtime.dispose()
  })

  it('leaves a draft whose message is still being sent with its Session', async () => {
    const b = await bench()
    const pending = Promise.withResolvers<Awaited<ReturnType<ISession['prompt']>>>()
    b.sessionFake.prompt.mockReturnValueOnce(pending.promise)
    const { state, actions } = b.inputApi(ROOT)
    actions.setDraft('in flight')
    actions.submit()
    await vi.waitFor(() => { expect(b.sessionFake.prompt).toHaveBeenCalledOnce() })
    expect(state.getSnapshot().phase).toBe('sending')
    const other = 'sending-target' as SessionId
    await b.runtime.sessions.add({ id: other, session: {} })
    b.connectWorkspace.mockResolvedValueOnce(other)
    await b.selectWorkspace(ROOT, 'workspace-sending' as WorkspaceId)
    expect(b.opened).toHaveBeenCalledWith(other)
    expect(b.inputApi(other).state.getSnapshot().draft).toBe('')
    expect(state.getSnapshot().draft).toBe('in flight')
    pending.resolve({ ok: true, value: { accepted: true } })
    await vi.waitFor(() => { expect(state.getSnapshot()).toMatchObject({ phase: 'plain', draft: '' }) })
    await b.runtime.dispose()
  })

  it('carries structured references through Workspace selection without flattening them', async () => {
    const b = await bench()
    const draft = {
      text: 'carry @one.ts',
      references: [{ source: 'reference', ref: '@one.ts', label: 'one.ts', appearance: 'file' as const,
        clipboardText: '@one.ts', offset: 6, length: 7 }],
    }
    const shell = b.inputApi(ROOT).actions as SessionInputShell
    shell.setDraft(draft)
    const other = 'structured-target' as SessionId
    await b.runtime.sessions.add({ id: other, session: {} })
    b.connectWorkspace.mockResolvedValueOnce(other)
    await b.selectWorkspace(ROOT, 'workspace-structured' as WorkspaceId)
    expect(b.inputApi(other).state.getSnapshot().draft).toBe(draft.text)
    expect(b.inputApi(other).state.getSnapshot().occurrences).toMatchObject(draft.references)
    expect(b.inputApi(ROOT).state.getSnapshot().draft).toBe('')
    expect(b.inputApi(ROOT).state.getSnapshot().occurrences).toEqual([])
    await b.runtime.dispose()
  })

  it('supports no-Session navigation and propagates Workspace connection failure', async () => {
    const b = await bench()
    b.connectWorkspace.mockResolvedValueOnce(ROOT)
    await b.selectWorkspace(undefined, 'workspace-0' as WorkspaceId)
    expect(b.opened).toHaveBeenCalledWith(ROOT)

    const opens = b.opened.mock.calls.length
    b.connectWorkspace.mockRejectedValueOnce(new Error('offline'))
    await expect(b.selectWorkspace(ROOT, 'workspace-4' as WorkspaceId))
      .rejects.toThrow('offline')
    expect(b.opened).toHaveBeenCalledTimes(opens)
    await b.runtime.dispose()
  })

  it('projects the dynamic View registration ledger', async () => {
    const b = await bench()
    const source = b.viewSource(ROOT)
    const before = source.getSnapshot()
    const listener = vi.fn()
    const unsubscribe = source.subscribe(listener)
    const removeNamed = b.slots.register(
      { name: 'conversation.view', id: 'trajectory', order: 5, label: 'Trajectory' },
      (() => null) as never,
    )
    await vi.waitFor(() => {
      expect(source.getSnapshot()).toEqual([{ id: 'trajectory', label: 'Trajectory' }])
    })
    expect(listener).toHaveBeenCalledOnce()
    expect(source.getSnapshot()).not.toBe(before)

    const removeBare = b.slots.register(
      { name: 'conversation.view', id: 'bare', order: 6 },
      (() => null) as never,
    )
    await vi.waitFor(() => {
      expect(source.getSnapshot().map(view => view.label)).toEqual(['Trajectory', 'bare'])
    })
    removeNamed()
    removeBare()
    unsubscribe()
    await b.runtime.dispose()
  })
})
