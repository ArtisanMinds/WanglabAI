/** Registers the conversation components, shared store, and service callbacks. */
import type { Context } from '@deepseek-ai/cordis'
import type { ConnectionHandle } from '@deepseek-ai/dsh-api-remotes/client'
import { resolveSlotLabel, type BoundActions } from '@deepseek-ai/dsh-client-ui-slots'
import {
  createSnapshotStore, DSH_EMBEDDED_CHAT_TITLE_EVENT, dshEmbedded, dshEmbeddedChatTitle,
  dshInjectedSessionId, dshReadOnly, resolveWorkspacePath, type ISessions, type SessionId, type WorkspaceFileView,
} from '@deepseek-ai/dsh-client-runtime/client'
// Type-only: the ctx.settingsScope Context merge. Cross-plugin collaboration
// goes through the service, never a value import (client bundle purity gate).
import type {} from '@deepseek-ai/dsh-client-ui-settings/client'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
// Type-only: pulls the locale plugin's Context merge (ctx.locale).
import type {} from '@deepseek-ai/dsh-client-locale/client'
import type { ViewTab } from './contract/views.ts'
import type { DraftFileAttachment } from './contract/attachments.ts'
import { parseFileComparison } from './contract/file-comparison.ts'
import { MAX_UPLOAD_BYTES, uploadRequest } from './upload-request.ts'
import { copyAssistantSelection } from './message-copy.ts'
import { requestFullAccessConfirmation } from './host-permission-confirmation.ts'
import type { ChatNode } from './contract/chat-nodes.ts'
import type {
  ApprovalWait, ChatNodeTurnDataInjected, ChatScrollPosition, ChatViewInjected, ComposerBarInjected,
  ComposerChainProps, ConversationInjected, ConversationSessionHeaderInjected, ConversationSessionInjected,
  DetailsInjected, TerminalDockInjected, TerminalLease, TerminalSlot,
  WorkspaceBindingState, WorkspaceFolder, WorkspaceManualFileChange, WorkspaceSelection,
} from './contract/slots.ts'
import type { InputNotice } from './input/contract.ts'
import { createBillingStore, createChatStore } from './stores.ts'
import { ConversationController, UnsupportedImageMediaTypeError } from './service.ts'
import type { IConversation } from './service.ts'
import { ComposerBlockRegistry } from './input/blocks.ts'
import type { ComposerBlock } from './input/blocks.ts'
import { InputHub } from './input/hub.ts'
import { ComposerSubmissionPolicy } from './input/submission-policy.ts'
import { InputBar } from './skeleton/InputBar.tsx'
import { EnterBehaviorRow } from './settings/EnterBehaviorRow.tsx'
import type { EnterBehaviorRowInjected } from './settings/EnterBehaviorRow.tsx'
import { ChatView } from './chat/ChatView.tsx'
import { StatsLine } from './chat/StatsLine.tsx'
import { TurnUsageMetric } from './chat/TurnUsageMetric.tsx'
import type { BilledTurnUsage, BillingSummary, TurnGenerationOptions } from './contract/billing.ts'
import { ApprovalPanel } from './skeleton/ApprovalPanel.tsx'
import { todoDockEntry } from './skeleton/TodoPanel.tsx'
import { queueDockEntry } from './queue/QueueDock.tsx'
import { ConversationRoot } from './skeleton/ConversationRoot.tsx'
import { ConversationSession, ConversationSessionHeader } from './skeleton/ConversationSession.tsx'
import { DetailsPanel } from './skeleton/DetailsPanel.tsx'
import { collectFileChanges, rememberManualFileChange } from './skeleton/file-changes.ts'
import { TerminalDock } from './skeleton/TerminalDock.tsx'
import { embeddedUtilityPanel, WorkspaceUtility } from './skeleton/WorkspaceUtility.tsx'
import { ProjectWorkspacePicker } from './skeleton/ProjectWorkspacePicker.tsx'
import { ExtensionControl } from './skeleton/ExtensionControl.tsx'
import { en, NS, zh, type ConversationKey } from './locales.ts'
import { registerConversationNodes } from './conversation-nodes/register.ts'
import { registerChatNodeRenderers } from './chat/register-node-renderers.ts'
import { CONVERSATION_SETTINGS_NAMESPACE, type ConversationSettings } from '../submission-settings.ts'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap {
    /** The conversation skeleton, chat flow, commands, details, and docks copy. */
    conversation: ConversationKey
  }
}

/** Services required by the conversation plugin. */
export const inject = [
  'slots', 'layout', 'sessions', 'workspaces', 'locale', 'connection', 'remote', 'settingsScope',
  'conversationEvents', 'conversationViews',
]

// Static no-session sources for the composer-bar hooks compartment: module
// constants so the render side's per-source hook cache (observableHook) keeps
// one identity across every no-session render.
const ABSENT_NOTICES = {
  getSnapshot: (): InputNotice | null => null,
  subscribe: () => () => {},
}
/** No session, therefore nothing to block; same one-identity rule as above. */
const ABSENT_BLOCK = {
  getSnapshot: (): ComposerBlock | undefined => undefined,
  subscribe: () => () => {},
}
const EMPTY_LEXICON: ReadonlyMap<'/' | '@', readonly string[]> = new Map()
const ABSENT_LEXICON = {
  getSnapshot: () => EMPTY_LEXICON,
  subscribe: () => () => {},
}
const ABSENT_MENU_LAUNCHER = {
  getSnapshot: (): string | null => null,
  subscribe: () => () => {},
}
const DEFAULT_PASTED_TEXT_CHARACTER_LIMIT = 1024

/** Resolve the session-scoped conversation face (scope-addressed send/cancel), failing loud. */
function scopedConversation(sessions: ISessions, id: SessionId): IConversation {
  const scoped = sessions.scope(id)
  if (scoped === undefined) throw new Error(`ui-conversation: session "${id}" resolved no scope`)
  const conversation = scoped.get('conversation')
  if (conversation === undefined) throw new Error('ui-conversation: conversation service unavailable through the session scope')
  return conversation
}

/** Resolve package-internal attachment operations from the public service registration. */
function concreteConversation(ctx: Context): ConversationController {
  const conversation = ctx.get('conversation') as ConversationController | undefined
  if (conversation === undefined) throw new Error('ui-conversation: conversation service unavailable')
  return conversation
}

/** Chain routing: claim the composer while an approval wait is pending (pure — owner props only). */
function selectApproval({ interactions }: ComposerChainProps): ApprovalWait | null {
  return interactions.find((i): i is ApprovalWait => i.kind === 'approval') ?? null
}

interface WanghHostWindow extends Window {
  __DSH_BASE_PATH__?: unknown
  __DSH_EMBEDDED__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_WORKSPACE_ROOT__?: unknown
  __WANGH_WORKSPACE__?: unknown
  __DSH_EMBED_HOST__?: Window
}

function hostWindow(): WanghHostWindow | null {
  return typeof window === 'undefined' ? null : window
}

function publishWorkspaceBinding(host: WanghHostWindow | null, binding: WorkspaceBindingState): void {
  const sessionId = binding.sessionId
  if (host === null || host.__DSH_EMBEDDED__ !== true || sessionId === undefined) return
  host.__DSH_SESSION_ID__ = sessionId
  host.__DSH_WORKSPACE_ROOT__ = binding.root
  if (host.parent === host) return
  const origin = host.location.origin
  host.parent.postMessage({
    type: 'wangh:dsh:workspace-bound',
    sessionId,
    workspaceRoot: binding.root,
    ...(binding.folderId === undefined ? {} : { folderId: binding.folderId }),
  }, origin === 'null' ? '*' : origin)
}

/** Return whether a host binding changes the active workspace projection. */
function workspaceBindingChanged(
  previous: WorkspaceBindingState | null,
  next: WorkspaceBindingState,
): boolean {
  if (previous === null) return true
  return previous.projectId !== next.projectId
    || (previous.folderId ?? null) !== (next.folderId ?? null)
    || previous.root !== next.root
    || previous.sessionId !== next.sessionId
    || previous.chatPath !== next.chatPath
    || previous.label !== next.label
}

function workspaceBindingFromHost(host: WanghHostWindow | null): WorkspaceBindingState | null {
  return workspaceBindingFromValue(host?.__WANGH_WORKSPACE__)
}

/** Parse the host binding returned by both the bootstrap document and a live rebind. */
function workspaceBindingFromValue(value: unknown): WorkspaceBindingState | null {
  if (typeof value !== 'object' || value === null) return null
  const candidate = value as Partial<WorkspaceBindingState>
  if (typeof candidate.root !== 'string' || !Array.isArray(candidate.folders)) return null
  if (candidate.folderId !== undefined
    && candidate.folderId !== null
    && (typeof candidate.folderId !== 'string' || candidate.folderId.trim() === '')) return null
  const folders = candidate.folders.filter((item): item is WorkspaceFolder => (
    typeof item === 'object' && item !== null
    && typeof (item as WorkspaceFolder).id === 'string'
    && typeof (item as WorkspaceFolder).name === 'string'
    && ((item as WorkspaceFolder).parentId === null
      || typeof (item as WorkspaceFolder).parentId === 'string')
    && ((item as WorkspaceFolder).projectId === null
      || typeof (item as WorkspaceFolder).projectId === 'number')
  ))
  if (folders.length !== candidate.folders.length) return null
  return {
    projectId: typeof candidate.projectId === 'number' ? candidate.projectId : null,
    ...(candidate.folderId === undefined ? {} : { folderId: candidate.folderId }),
    root: candidate.root,
    ...(typeof candidate.label === 'string' && candidate.label.trim() !== ''
      ? { label: candidate.label }
      : {}),
    locked: candidate.locked === true,
    folders,
    ...(typeof candidate.chatId === 'string' && candidate.chatId.trim() !== ''
      ? { chatId: candidate.chatId }
      : {}),
    ...(typeof candidate.sessionId === 'string' && candidate.sessionId.trim() !== ''
      ? { sessionId: candidate.sessionId }
      : {}),
    ...(typeof candidate.chatPath === 'string' && candidate.chatPath.trim() !== ''
      ? { chatPath: candidate.chatPath }
      : {}),
  }
}

function hostBasePath(host: WanghHostWindow | null): string {
  const value = host?.__DSH_BASE_PATH__
  if (typeof value !== 'string' || value === '') {
    throw new Error('WangH host route is unavailable')
  }
  return value.replace(/\/$/, '')
}

async function responseError(response: Response, label: string): Promise<Error> {
  const fallback = `${label} (${String(response.status)})`
  try {
    const payload = await response.json() as { detail?: unknown }
    return new Error(typeof payload.detail === 'string' && payload.detail !== '' ? payload.detail : fallback)
  } catch {
    return new Error(fallback)
  }
}

function terminalLease(value: unknown): TerminalLease | null {
  if (typeof value !== 'object' || value === null) return null
  const candidate = value as Partial<TerminalLease>
  return typeof candidate.lease === 'string' && candidate.lease !== ''
    && typeof candidate.wsPath === 'string' && candidate.wsPath !== ''
    && typeof candidate.closePath === 'string' && candidate.closePath !== ''
    ? { lease: candidate.lease, wsPath: candidate.wsPath, closePath: candidate.closePath }
    : null
}

function billedUsage(value: unknown): BilledTurnUsage {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error('Invalid billing response')
  const usage = value as BilledTurnUsage
  const counts = [usage.uncachedInputTokens, usage.cacheReadTokens, usage.cacheWriteTokens, usage.outputTokens]
  if (!counts.every(count => Number.isSafeInteger(count) && count >= 0)
    || !Number.isSafeInteger(usage.totalTokens)
    || usage.totalTokens !== counts.reduce((total, count) => total + count, 0)) {
    throw new Error('Invalid billing response')
  }
  return {
    uncachedInputTokens: usage.uncachedInputTokens,
    cacheReadTokens: usage.cacheReadTokens,
    cacheWriteTokens: usage.cacheWriteTokens,
    outputTokens: usage.outputTokens,
    totalTokens: usage.totalTokens,
  }
}

function billingSummary(value: unknown): BillingSummary {
  if (typeof value !== 'object' || value === null) throw new Error('Invalid billing response')
  const candidate = value as Record<string, unknown>
  if (candidate.state === 'empty') return { state: 'empty' }
  if (typeof candidate.turnCosts !== 'object' || candidate.turnCosts === null
    || Array.isArray(candidate.turnCosts)
    || !Object.entries(candidate.turnCosts).every(([turn, cost]) => (
      /^(0|[1-9]\d*)$/u.test(turn) && typeof cost === 'string'
    ))) throw new Error('Invalid billing response')
  const turnCosts = candidate.turnCosts as Record<string, string>
  const turnUsages: Record<string, BilledTurnUsage> = {}
  if (candidate.turnUsages !== undefined) {
    if (typeof candidate.turnUsages !== 'object' || candidate.turnUsages === null
      || Array.isArray(candidate.turnUsages)) throw new Error('Invalid billing response')
    for (const [turn, value] of Object.entries(candidate.turnUsages)) {
      if (!/^(0|[1-9]\d*)$/u.test(turn)) throw new Error('Invalid billing response')
      turnUsages[turn] = billedUsage(value)
    }
  }
  const turnOptions: Record<string, TurnGenerationOptions> = {}
  if (candidate.turnOptions !== undefined) {
    if (typeof candidate.turnOptions !== 'object' || candidate.turnOptions === null || Array.isArray(candidate.turnOptions)) throw new Error('Invalid generation options')
    for (const [turn, raw] of Object.entries(candidate.turnOptions)) {
      if (!/^(0|[1-9]\d*)$/u.test(turn) || typeof raw !== 'object' || raw === null) throw new Error('Invalid generation options')
      const options = raw as TurnGenerationOptions
      const image = options.imageGeneration
      if (typeof options.model !== 'string' || image !== undefined && (image === null || !['1K', '2K'].includes(image.resolution)
        || !['auto', '1:1', '3:2', '2:3', '4:3', '3:4', '16:9', '9:16'].includes(image.aspectRatio))) throw new Error('Invalid generation options')
      turnOptions[turn] = { model: options.model, ...image === undefined ? {} : { imageGeneration: { resolution: image.resolution, aspectRatio: image.aspectRatio } } }
    }
  }
  const usageFields = {
    ...candidate.turnUsages === undefined ? {} : { turnUsages },
    ...candidate.turnOptions === undefined ? {} : { turnOptions },
    ...candidate.conversationUsage === undefined ? {} : { conversationUsage: billedUsage(candidate.conversationUsage) },
  }
  if (candidate.state === 'pending') {
    if (!Number.isSafeInteger(candidate.turn) || Number(candidate.turn) < 0
      || typeof candidate.active !== 'boolean'
      || typeof candidate.turnCost !== 'string'
      || typeof candidate.conversationCost !== 'string'
      || candidate.currency !== 'CNY') {
      throw new Error('Invalid billing response')
    }
    return {
      state: 'pending',
      turn: Number(candidate.turn),
      active: candidate.active,
      turnCost: candidate.turnCost,
      turnCosts,
      ...usageFields,
      conversationCost: candidate.conversationCost,
      currency: 'CNY',
    }
  }
  if (candidate.state !== 'settled'
    || !Number.isSafeInteger(candidate.turn) || Number(candidate.turn) < 0
    || typeof candidate.turnCost !== 'string'
    || typeof candidate.conversationCost !== 'string'
    || candidate.currency !== 'CNY') {
    throw new Error('Invalid billing response')
  }
  return {
    state: 'settled',
    turn: Number(candidate.turn),
    turnCost: candidate.turnCost,
    turnCosts,
    ...usageFields,
    conversationCost: candidate.conversationCost,
    currency: 'CNY',
  }
}

function fileReference(path: string) {
  const mention = /\s/u.test(path) ? `@"${path}"` : `@${path}`
  return {
    source: 'reference',
    ref: mention,
    label: path.split('/').at(-1) ?? path,
    appearance: 'file' as const,
    clipboardText: mention,
  }
}

/** Mounts the conversation plugin.
 * @param ctx - Client root context.
 */
export function apply(ctx: Context): void {
  ctx.effect(() => {
    document.addEventListener('copy', copyAssistantSelection, true)
    return () => { document.removeEventListener('copy', copyAssistantSelection, true) }
  }, 'ui-conversation: copy assistant Markdown')
  const sessions = ctx.sessions
  const workspaces = ctx.workspaces
  const layout = ctx.layout
  const slots = ctx.slots
  const api = (ctx.get('connection') as ConnectionHandle).api
  const host = hostWindow()
  const ctrlEnterToSend = createSnapshotStore(false)
  const pastePreferences = createSnapshotStore({
    enabled: true,
    characterLimit: DEFAULT_PASTED_TEXT_CHARACTER_LIMIT,
  })
  const transcriptView = createSnapshotStore<'normal' | 'compact'>('normal')
  const submissionPolicy = new ComposerSubmissionPolicy(
    ctx.settingsScope.bind<ConversationSettings>({ namespace: CONVERSATION_SETTINGS_NAMESPACE }),
  )
  const displayPreferences = createSnapshotStore({
    wrapCodeBlocks: false, collapseCodeBlocks: false, renderCodeBlocks: false, expandDetails: false,
  })
  const chatNodeInject: ChatNodeTurnDataInjected = {
    saveAssistantText: dshReadOnly() ? undefined : async (sessionId, messageSeq, blockIndex, beforeText, text) => {
      const { result } = await api.sessions.editAssistantText({ sessionId, messageSeq, blockIndex, beforeText, text })
      if (!result.ok) {
        throw new Error(result.error.code === 'agent-busy' ? t('message.editBusy')
          : result.error.code === 'message-conflict' ? t('message.editStale')
            : t('message.editFailed'))
      }
    },
    setCodeWrap: (wrap) => {
      displayPreferences.set({ ...displayPreferences.getSnapshot(), wrapCodeBlocks: wrap })
      if (host?.__DSH_EMBEDDED__ === true) {
        const parent = host.__DSH_EMBED_HOST__ ?? host.parent
        parent.postMessage({ type: 'wangh:dsh:code-wrap', wrapCodeBlocks: wrap }, host.location.origin)
      }
    },
    hooks: {
      displayPreferences,
      turnData: ({ useSession }, nodeKey) => function useTurnData(key) {
        return useSession((snapshot) => {
          const location = snapshot.chat.nodes.get(nodeKey)?.location
          return location?.kind === 'turn' || location?.kind === 'step'
            ? location.turn.data.get(key)
            : undefined
        })
      },
    },
  }
  const workspaceBinding = workspaceBindingFromHost(host)
  const workspaceBindingStore = createSnapshotStore<WorkspaceBindingState | null>(workspaceBinding)
  let workspaceRequest: AbortController | null = null
  let pendingUtilityPanel: 'workspace' | 'terminal' | null = null
  const resetWorkspacePanels = (): void => {
    pendingUtilityPanel = null
    layout.closeDetails()
    layout.closeTerminal()
  }
  const embeddedChatTitleStore = createSnapshotStore<string | undefined>(
    dshEmbedded() ? dshEmbeddedChatTitle() : undefined,
  )
  const billingStore = createBillingStore()
  if (host !== null) {
    ctx.effect(() => {
      const updateWorkspaceBinding = (event: Event): void => {
        const next = workspaceBindingFromValue((event as CustomEvent<unknown>).detail)
        if (next === null) return
        const previous = workspaceBindingStore.getSnapshot()
        const targetChanged = previous?.chatId !== next.chatId
          || previous?.sessionId !== next.sessionId
        if (targetChanged) workspaceRequest?.abort()
        if (next.chatPath === '/' && next.folderId == null
          && (previous?.chatId !== next.chatId || previous?.folderId != null)) resetWorkspacePanels()
        workspaceBindingStore.set(next)
      }
      host.addEventListener('wangh:workspace-bound', updateWorkspaceBinding)
      return () => {
        host.removeEventListener('wangh:workspace-bound', updateWorkspaceBinding)
        workspaceRequest?.abort()
      }
    }, 'ui-conversation: embedded workspace binding')
    ctx.effect(() => {
      const updateEmbeddedChatTitle = (): void => {
        const next = dshEmbeddedChatTitle()
        if (embeddedChatTitleStore.getSnapshot() !== next) embeddedChatTitleStore.set(next)
      }
      host.addEventListener(DSH_EMBEDDED_CHAT_TITLE_EVENT, updateEmbeddedChatTitle)
      return () => {
        host.removeEventListener(DSH_EMBEDDED_CHAT_TITLE_EVENT, updateEmbeddedChatTitle)
      }
    }, 'ui-conversation: embedded chat title')
  }
  const workspacePickerDraft = { query: '' }
  const activeTerminalClosePaths = new Set<string>()
  const requestTerminalClose = (path: string): void => {
    void fetch(path, { method: 'DELETE', credentials: 'same-origin', keepalive: true })
  }
  const closeTerminal = (path: string): void => {
    if (!activeTerminalClosePaths.delete(path)) return
    requestTerminalClose(path)
  }
  const closeActiveTerminals = (): void => {
    for (const path of activeTerminalClosePaths) closeTerminal(path)
  }
  const createTerminal = async (chatId: string, slot: TerminalSlot): Promise<TerminalLease> => {
    const response = await fetch(`/api/v1/wanglab/dsh/chats/${encodeURIComponent(chatId)}/_wangh/terminal`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot }),
    })
    if (!response.ok) throw await responseError(response, 'Terminal request failed')
    const value = await response.json() as unknown
    const lease = terminalLease(value)
    if (lease === null) {
      const closePath = typeof value === 'object' && value !== null
        ? (value as { closePath?: unknown }).closePath
        : undefined
      if (typeof closePath === 'string' && closePath !== '') requestTerminalClose(closePath)
      throw new Error('Invalid terminal response')
    }
    activeTerminalClosePaths.add(lease.closePath)
    return lease
  }
  const connectTerminal = (path: string): WebSocket => {
    if (host === null) throw new Error('WangH host route is unavailable')
    const url = new URL(path, host.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    return new WebSocket(url.href)
  }
  const applyWorkspaceBinding = async (
    next: WorkspaceBindingState,
    signal?: AbortSignal,
  ): Promise<WorkspaceBindingState> => {
    signal?.throwIfAborted()
    const previous = workspaceBindingStore.getSnapshot()
    const nextSessionId = next.sessionId as SessionId | undefined
    if (host !== null) {
      host.__WANGH_WORKSPACE__ = next
      host.__DSH_SESSION_ID__ = nextSessionId
      host.__DSH_WORKSPACE_ROOT__ = next.root
    }
    const bindingChanged = workspaceBindingChanged(previous, next)
    const targetChanged = previous?.sessionId !== nextSessionId || previous?.root !== next.root
    const draftStateChanged = previous?.chatPath !== next.chatPath
    if ((targetChanged || draftStateChanged) && nextSessionId !== undefined) {
      await ctx.serial(
        'runtime/rebind-embedded-target',
        nextSessionId,
        next.root,
        next.chatPath === '/',
      )
    }
    signal?.throwIfAborted()
    if (signal !== undefined && workspaceRequest?.signal === signal) workspaceRequest = null
    if (host !== null) {
      host.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: next }))
    } else {
      workspaceBindingStore.set(next)
    }
    if (bindingChanged) publishWorkspaceBinding(host, next)
    return next
  }
  const bindWorkspace = async (
    selection: WorkspaceSelection,
  ): Promise<WorkspaceBindingState> => {
    workspaceRequest?.abort()
    const controller = new AbortController()
    workspaceRequest = controller
    try {
      const response = await fetch(`${hostBasePath(host)}/_wangh/workspace`, {
        method: 'PUT',
        credentials: 'same-origin',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify(selection),
        signal: controller.signal,
      })
      if (!response.ok) throw await responseError(response, 'Workspace request failed')
      const next = workspaceBindingFromValue(await response.json() as unknown)
      controller.signal.throwIfAborted()
      if (next === null) throw new Error('Invalid workspace response')
      return await applyWorkspaceBinding(next, controller.signal)
    } finally {
      if (workspaceRequest === controller) workspaceRequest = null
    }
  }
  const uploadWorkspaceFile = host?.__DSH_EMBEDDED__ === true && !dshReadOnly()
    ? async (directory: string, file: File, signal?: AbortSignal, progress?: (loaded: number, total: number) => void): Promise<string> => {
      if (file.size > MAX_UPLOAD_BYTES) throw new Error(t('file.tooLarge'))
      const query = new URLSearchParams({ directory })
      const response = await uploadRequest(`${hostBasePath(host)}/_wangh/workspace/upload?${query}`, file, signal, progress)
      if (!response.ok) throw await uploadResponseError(response)
      const result = await response.json() as { path?: unknown }
      if (typeof result.path !== 'string' || result.path === '') {
        throw new Error('Invalid workspace upload response')
      }
      return result.path
    }
    : undefined
  const saveWorkspaceFile = host?.__DSH_EMBEDDED__ === true && !dshReadOnly()
    ? async (path: string, content: string): Promise<void> => {
      const response = await fetch(`${hostBasePath(host)}/_wangh/workspace/write`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify({ path, content }),
      })
      if (!response.ok) throw await responseError(response, 'Workspace save failed')
    }
    : undefined
  const loadBilling = async (signal: AbortSignal): Promise<BillingSummary> => {
    const response = await fetch(`${hostBasePath(host)}/_wangh/billing`, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      signal,
    })
    if (!response.ok) throw await responseError(response, 'Billing request failed')
    return billingSummary(await response.json() as unknown)
  }
  ctx.effect(() => () => { closeActiveTerminals() }, 'ui-conversation: terminal lease cleanup')

  registerConversationNodes(ctx)
  registerChatNodeRenderers(ctx)
  slots.inject('conversation.chat.turnUsage', () => slots.register({
    name: 'conversation.chat.turnUsage',
    locale: NS,
    store: billingStore,
  }, TurnUsageMetric))

  ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'ui-conversation: dictionaries')

  // Registration-time text (the view tab label) reads through the bound
  // translate as a thunk, so it follows the active locale without
  // re-registration; components read the standard `t` seat instead.
  const t = ctx.locale.bind(NS)
  const uploadResponseError = async (response: Response): Promise<Error> => {
    if (response.status === 507) return new Error(t('file.insufficientSpace'))
    const error = await responseError(response, t('file.uploadFailed'))
    if (error.message.includes('512 MiB')) return new Error(t('file.tooLarge'))
    if (error.message.includes('quota exceeded')) return new Error(t('file.insufficientSpace'))
    return error
  }

  // Apply-time construction keeps store identity bound to this fiber.
  const chatStore = createChatStore()
  const composerFilePreviews = new Map<SessionId, (path: string) => void>()
  const sessionUtilities = new Map<SessionId, {
    // Child views share the host binding; retargeting the host replaces it.
    bindingSessionId: string | undefined
    openWorkspace: () => void
    openTerminal: () => void
  }>()
  const openUtilityPanel = (panel: 'workspace' | 'terminal'): void => {
    const current = sessions.list.getSnapshot().current
    const utility = current === undefined ? undefined : sessionUtilities.get(current)
    const targetSession = dshInjectedSessionId()
    if (utility === undefined
      || (targetSession !== undefined && targetSession !== utility.bindingSessionId)) {
      pendingUtilityPanel = panel
      return
    }
    pendingUtilityPanel = null
    if (panel === 'workspace') utility.openWorkspace()
    else utility.openTerminal()
  }
  if (host !== null && dshEmbedded()) {
    ctx.effect(() => {
      const parent = host.__DSH_EMBED_HOST__ ?? host.parent
      const receiveFolders = (event: MessageEvent): void => {
        if (event.origin !== host.location.origin || event.source !== parent
          || typeof event.data !== 'object' || event.data === null) return
        const data = event.data as Record<string, unknown>
        const current = workspaceBindingStore.getSnapshot()
        if (current === null || data.chatId !== current.chatId || data.sessionId !== current.sessionId) return
        if (data.type === 'wangh:dsh:reset-workspace') {
          workspaceRequest?.abort()
          resetWorkspacePanels()
          return
        }
        if (data.type !== 'wangh:dsh:folder-catalog') return
        const next = workspaceBindingFromValue({ ...current, folders: data.folders })
        if (next === null) return
        const selected = next.folders.find(folder => folder.id === next.folderId)
        if (selected !== undefined) next.label = selected.label ?? selected.name
        host.__WANGH_WORKSPACE__ = next
        host.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: next }))
      }
      host.addEventListener('message', receiveFolders)
      return () => { host.removeEventListener('message', receiveFolders) }
    }, 'ui-conversation: native folder catalog and reset')
    ctx.effect(() => {
      const parent = host.__DSH_EMBED_HOST__ ?? host.parent
      const receivePreferences = (event: MessageEvent): void => {
        if (event.origin !== host.location.origin || event.source !== parent
          || typeof event.data !== 'object' || event.data === null) return
        const data = event.data as Record<string, unknown>
        if (data.type !== 'wangh:dsh:preferences') return
        if (typeof data.ctrlEnterToSend === 'boolean') ctrlEnterToSend.set(data.ctrlEnterToSend)
        if (typeof data.largeTextAsFile === 'boolean') {
          const characterLimit = typeof data.pastedTextCharacterLimit === 'number' && Number.isFinite(data.pastedTextCharacterLimit)
            ? Math.min(1_000_000, Math.max(1, Math.trunc(data.pastedTextCharacterLimit)))
            : DEFAULT_PASTED_TEXT_CHARACTER_LIMIT
          const current = pastePreferences.getSnapshot()
          if (current.enabled !== data.largeTextAsFile || current.characterLimit !== characterLimit) {
            pastePreferences.set({ enabled: data.largeTextAsFile, characterLimit })
          }
        }
        if (data.transcriptView === 'normal' || data.transcriptView === 'compact') transcriptView.set(data.transcriptView)
        if (data.busyEnterBehavior === 'queue' || data.busyEnterBehavior === 'steer') {
          submissionPolicy.setEmbeddedBehavior(data.busyEnterBehavior)
        }
        if (typeof data.wrapCodeBlocks !== 'boolean' || typeof data.collapseCodeBlocks !== 'boolean'
          || typeof data.expandDetails !== 'boolean') return
        const next = {
          wrapCodeBlocks: data.wrapCodeBlocks,
          collapseCodeBlocks: data.collapseCodeBlocks,
          renderCodeBlocks: data.renderCodeBlocks === true,
          expandDetails: data.expandDetails,
        }
        const current = displayPreferences.getSnapshot()
        if (current.wrapCodeBlocks !== next.wrapCodeBlocks || current.collapseCodeBlocks !== next.collapseCodeBlocks
          || current.renderCodeBlocks !== next.renderCodeBlocks || current.expandDetails !== next.expandDetails) displayPreferences.set(next)
      }
      host.addEventListener('message', receivePreferences)
      parent.postMessage({ type: 'wangh:dsh:preferences-request' }, host.location.origin)
      return () => { host.removeEventListener('message', receivePreferences) }
    }, 'ui-conversation: embedded display and send preferences')
    ctx.effect(() => sessions.list.subscribe(() => {
      if (pendingUtilityPanel !== null) openUtilityPanel(pendingUtilityPanel)
    }), 'ui-conversation: pending utility follows session selection')
    ctx.effect(() => {
      const receiveUtilityPanel = (event: MessageEvent): void => {
        const parent = host.__DSH_EMBED_HOST__ ?? host.parent
        const panel = embeddedUtilityPanel(event, parent, host.location.origin)
        if (panel !== null) openUtilityPanel(panel)
      }
      host.addEventListener('message', receiveUtilityPanel)
      return () => { host.removeEventListener('message', receiveUtilityPanel) }
    }, 'ui-conversation: embedded utility bridge')
  }
  ctx.slots.inject('settings.general.item', () => ctx.slots.register({
    name: 'settings.general.item',
    id: 'composer-enter',
    order: 20,
    locale: NS,
    inject: (): EnterBehaviorRowInjected => ({
      hooks: { busyEnter: submissionPolicy.busyEnter },
      setBusyEnter: (behavior) => { submissionPolicy.setBusyEnter(behavior) },
    }),
  }, EnterBehaviorRow))

  // Chat semantic reader positions by session, surviving view switches and
  // width reflow when the tab ring remounts the view. Deliberately not
  // persisted: a fresh page load keeps the open-jump-to-bottom default.
  const chatScrollPositions = new Map<SessionId, ChatScrollPosition>()

  const viewTabs = (): ViewTab[] => {
    const tabs: ViewTab[] = []
    for (const entry of slots.entries('conversation.view')) {
      /* v8 ignore next -- unreachable: list registration validates id at load. */
      if (entry.options.id === undefined) continue
      tabs.push({ id: entry.options.id, label: resolveSlotLabel(entry.options.label) ?? entry.options.id })
    }
    return tabs
  }
  const views = {
    list: viewTabs,
    subscribe: (fn: () => void) => slots.subscribe('conversation.view', fn),
    version: () => slots.getVersion('conversation.view'),
  }

  // The per-session input machine registry (SessionInputResolver face; published as
  // ctx.conversation.input by the service below sharing this one instance).
  const attachmentBasePath = '/api/v1/wanglab/dsh/attachments'
  const inputHub = new InputHub(ctx, t, host?.__DSH_EMBEDDED__ === true
    ? async (sessionId, files, signal) => {
      if (!files.some(file => file.attachmentId !== undefined)) return files
      const basePath = hostBasePath(host)
      if (dshInjectedSessionId() !== sessionId) throw new Error(t('file.uploadUnavailable'))
      const prepared: DraftFileAttachment[] = []
      for (const file of files) {
        signal.throwIfAborted()
        if (file.attachmentId === undefined) {
          prepared.push(file)
          continue
        }
        const response = await fetch(`${basePath}/_wangh/attachments/${encodeURIComponent(file.attachmentId)}/commit`, {
          method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' }, signal,
        })
        if (!response.ok) throw await responseError(response, t('file.uploadFailed'))
        const result = await response.json() as { path: string }
        prepared.push({ path: result.path, reference: fileReference(result.path) })
      }
      return prepared
    }
    : undefined)
  const insertCommand = (sessionId: SessionId, name: string, prompt = ''): boolean => {
    const input = inputHub.shell(sessionId)
    const { phase, draftRev } = input.snapshot
    if (phase === 'adjudicating' || phase === 'submitting') return false
    const text = prompt === '' ? `/${name} ` : `/${name} ${prompt}\n\n`
    return input.insertText(text, { start: 0, end: 0, draftRev })
  }
  if (host !== null && dshEmbedded()) {
    ctx.effect(() => {
      const controller = new AbortController()
      const parent = host.__DSH_EMBED_HOST__ ?? host.parent
      const currentTarget = (): SessionId | undefined => dshInjectedSessionId() ?? sessions.list.getSnapshot().current
      const receiveMarket = (event: MessageEvent): void => {
        if (event.source !== parent || event.origin !== host.location.origin) return
        const target = currentTarget()
        const data = event.data as {
          type?: string
          sessionId?: string
          skillId?: string
          requestId?: string
          prompt?: unknown
          newWorkDraft?: boolean
        } | null
        if (target === undefined || data?.sessionId !== target) return
        const reply = (type: string, value: Record<string, unknown>): void => {
          if (controller.signal.aborted || currentTarget() !== target) return
          parent.postMessage({ type, sessionId: target, ...value }, host.location.origin)
        }
        if (data.type !== 'wangh:dsh:market-use' || typeof data.skillId !== 'string' || typeof data.requestId !== 'string'
          || (data.prompt !== undefined && typeof data.prompt !== 'string')) return
        const name = data.skillId
        const requestId = data.requestId
        void (async () => {
          if (data.newWorkDraft === true) {
            const selection = await api.agentPresets.select({ sessionId: target, agentPreset: 'standard' }, controller.signal)
            if (!selection.result.ok) throw new Error(selection.result.error.message)
            if (currentTarget() !== target) return
            sessions.noteAgentPreset(target, selection.result.value.agentPreset)
          }
          const { result } = await api.skills.list({ sessionId: target }, controller.signal)
          if (!result.ok) throw new Error(result.error.message)
          const skill = result.value.skills.find(item => item.name === name && item.userInvocable)
          if (skill === undefined) throw new Error(t('capabilities.empty'))
          if (currentTarget() !== target) return
          if (!skill.enabled) {
            const selection = await api.skills.select({
              sessionId: target,
              skills: result.value.skills.filter(item => item.enabled || item.name === name).map(item => item.name),
            }, controller.signal)
            if (!selection.result.ok) throw new Error(selection.result.error.message)
          }
          if (currentTarget() !== target) return
          if (!insertCommand(target, name, data.prompt as string | undefined)) throw new Error(t('capabilities.skill.notReady'))
          reply('wangh:dsh:market-use-result', { requestId, ok: true })
        })().catch((error: unknown) => {
          reply('wangh:dsh:market-use-result', {
            requestId,
            ok: false,
            error: error instanceof Error ? error.message : String(error),
          })
        })
      }
      host.addEventListener('message', receiveMarket)
      return () => {
        controller.abort()
        host.removeEventListener('message', receiveMarket)
      }
    }, 'ui-conversation: Skill Market bridge')
  }
  const stageReferencedFile = async (
    sessionId: SessionId, file: File, signal: AbortSignal,
    progress?: (loaded: number, total: number) => void, pastedText?: string,
  ): Promise<string> => {
    if (file.size > MAX_UPLOAD_BYTES) throw new Error(t('file.tooLarge'))
    const shell = inputHub.shell(sessionId)
    const response = await uploadRequest(attachmentBasePath, file, signal, progress)
    if (!response.ok) throw await uploadResponseError(response)
    const result = await response.json() as { id: string; name: string }
    signal.throwIfAborted()
    const path = `attachment:${result.id}/${result.name}`
    shell.addFiles([{ path, attachmentId: result.id, reference: fileReference(result.name),
      ...(pastedText === undefined ? {} : { pastedText: { lines: pastedText.split('\n').length, preview: pastedText.slice(0, 180) } }),
    }])
    return path
  }

  // The composer-block registry: a plugin that knows a session cannot send —
  // ui-model-selection, when no adapter serves the session's route — raises a block
  // here, and the bar reads its own session's store. It cannot flow the other
  // way: this package must not import the plugins that would know.
  const composerBlocks = new ComposerBlockRegistry()

  // The input machine feeds every session-scope slot
  // component through the standard provide channel — the 'input' hook plus
  // the two public actions. Materialization is the shell creation trigger
  // (per-session lazy; scope disposer tears down).
  ctx.effect(() => sessions.provide({
    hooks: ['input'],
    props: ['inputActions'],
    resolve: (binding) => {
      const shell = inputHub.shellFor(binding)
      return {
        hooks: { input: shell.state },
        props: { inputActions: shell.actions },
      }
    },
  }), 'ui-conversation: input standard-kit provider')

  // Resident current-session-optional shell. It owns the stable Hero/composer
  // frame while strict session slots fill only their session-bound regions.
  slots.register({
    name: 'conversation',
    locale: NS,
    children: {
      'conversation.session': { kind: 'single', scope: 'session' },
      'conversation.session.header': { kind: 'single', scope: 'session' },
      'conversation.composer': { kind: 'chain', scope: 'session' },
      'conversation.composer.bar': { kind: 'single', scope: 'session-maybe' },
      'conversation.input.overlay': { kind: 'list', scope: 'session' },
      'conversation.input.dock': { kind: 'list', scope: 'session' },
      'conversation.composer.dock': { kind: 'list', scope: 'session' },
      'conversation.input.left': { kind: 'list', scope: 'session-maybe' },
      'conversation.input.right': { kind: 'list', scope: 'session' },
      'conversation.hero.brand.mark': { kind: 'single', scope: 'root' },
      'conversation.hero.workspace': { kind: 'single', scope: 'root' },
      'conversation.hero.agentPreset': { kind: 'single', scope: 'root' },
    },
    inject: (sessionId: SessionId | undefined): ConversationInjected => ({
      hooks: { composerBlock: sessionId === undefined ? ABSENT_BLOCK : composerBlocks.storeFor(sessionId) },
      selectWorkspace: async (workspaceId) => {
        const nextId = await workspaces.connectWorkspace(workspaceId)
        if (sessionId !== undefined && nextId !== sessionId) {
          const from = inputHub.shell(sessionId)
          const draft = from.snapshot.draft
          const imageIds = from.snapshot.imageIds
          const files = from.snapshot.files
          const next = inputHub.shell(nextId)
          if ((imageIds.length === 0 || next.addImages(imageIds)) && next.addFiles(files)) {
            if (draft !== '') {
              next.setDraft(draft)
              from.setDraft('')
            }
            if (imageIds.length > 0) {
              for (const id of imageIds) from.removeImage(id)
            }
            for (const file of files) from.removeFile(file.path)
          }
        }
        // The embedded host already rebinds the active DSH target. Opening the
        // returned id here navigates the iframe a second time and turns a
        // workspace pick into a conversation navigation. Standalone DSH still
        // needs the normal session selection.
        if (!dshEmbedded()) sessions.open(nextId)
      },
    }),
  }, ConversationRoot)

  // The strict session body fills the resident scrollport without owning it;
  // the Hero/composer path therefore stays fixed while the first blank
  // session appears after a Workspace pick.
  slots.register({
    name: 'conversation.session',
    children: {
      'conversation.view': { kind: 'list', scope: 'session' },
    },
    store: chatStore,
    inject: (sessionId: SessionId, actions: BoundActions<typeof chatStore>): ConversationSessionInjected => {
      const conversation = concreteConversation(ctx)
      composerFilePreviews.set(sessionId, (path) => {
        const attachment = inputHub.shell(sessionId).snapshot.files.find(file => file.path === path)
        if (attachment?.attachmentId !== undefined) {
          actions.setFile({ path: attachment.reference.label, attachmentId: attachment.attachmentId })
          actions.select(null)
          actions.setDetailsMode('details')
          layout.openDetails()
          return
        }
        const cwd = sessions.list.getSnapshot().byId[sessionId]?.cwd
        actions.setFile({ path: resolveWorkspacePath(cwd, path) })
        actions.select(null)
        actions.setDetailsMode('workspace')
        layout.openDetails()
      })
      return {
        views,
        releaseSessionImages: (id) => { conversation.releaseSessionImages(id) },
        bindDraftMirror: (write, writeFiles) => inputHub.shell(sessionId).bindMirror(write, writeFiles),
        restoreFiles: (files) => { inputHub.shell(sessionId).addFiles(files) },
      }
    },
  }, ConversationSession)

  // Header chrome sits above the resident scrollport but shares the same
  // per-session chat store (active view) as its body and view entries.
  slots.register({
    name: 'conversation.session.header',
    locale: NS,
    children: {
      'conversation.session.header.actions': { kind: 'list', scope: 'session' },
      'conversation.session.header.utilities': { kind: 'list', scope: 'session' },
    },
    store: chatStore,
    inject: (): ConversationSessionHeaderInjected => ({
      views,
      open: (id) => { sessions.open(id) },
      hooks: { embeddedChatTitle: embeddedChatTitleStore },
    }),
  }, ConversationSessionHeader)

  // Files and Terminal share one tool launcher while retaining independent
  // panel geometry and lifecycle.
  slots.register({
    name: 'conversation.session.header.utilities',
    id: 'workspace-drawer',
    order: 0,
    locale: NS,
    store: chatStore,
    inject: (sessionId: SessionId, actions: BoundActions<typeof chatStore>) => {
      const utility = {
        openWorkspace: () => {
          actions.setDetailsMode('workspace')
          actions.select(null)
          layout.openDetails(true)
        },
        openTerminal: () => { layout.openTerminal(true) },
      }
      if (dshEmbedded()) {
        sessionUtilities.set(sessionId, {
          bindingSessionId: dshInjectedSessionId(),
          ...utility,
        })
        if (pendingUtilityPanel !== null && sessions.list.getSnapshot().current === sessionId) {
          const pending = pendingUtilityPanel
          queueMicrotask(() => {
            if (pendingUtilityPanel === pending) openUtilityPanel(pending)
          })
        }
      }
      return utility
    },
  }, WorkspaceUtility)

  // The host writes __DSH_EMBEDDED__ in the bootstrap script before the
  // document bundle runs. Register one picker for that document only: a
  // single slot cannot contain an inert fallback, and registering the WangH
  // entry in standalone DSH would shadow its native picker even when this
  // component returns null.
  if (dshEmbedded()) {
    slots.register({
      name: 'conversation.hero.workspace',
      priority: -10,
      locale: NS,
      inject: () => ({
        hooks: { workspaceBinding: workspaceBindingStore },
        bindWorkspace,
        createFolder: () => {
          const binding = workspaceBindingStore.getSnapshot()
          if (host === null || binding === null || binding.locked) return
          const parent = host.__DSH_EMBED_HOST__ ?? host.parent
          parent.postMessage({
            type: 'wangh:dsh:create-folder',
            chatId: binding.chatId,
            sessionId: binding.sessionId,
          }, host.location.origin)
        },
        draft: workspacePickerDraft,
      }),
    }, ProjectWorkspacePicker)
  }

  // The Host owns mode defaults; Extensions contains explicit user actions.
  slots.register({
    name: 'conversation.input.left',
    id: 'extensions',
    order: -10,
    locale: NS,
    inject: (sessionId: SessionId | undefined) => {
      // A blank embedded Hero has no selected runtime scope yet, but the host
      // has already supplied the ephemeral DSH session id.  Resolve it lazily
      // for every RPC so workspace/model rebinds do not require remounting the
      // resident extension control.
      const targetSessionId = (): SessionId => {
        const target = sessionId ?? dshInjectedSessionId()
        if (target === undefined) throw new Error('DSH session is not ready')
        return target
      }
      return {
        ...(host !== null && dshEmbedded() ? {
          openMarket: () => {
            const parent = host.__DSH_EMBED_HOST__ ?? host.parent
            parent.postMessage({ type: 'wangh:dsh:market-open', sessionId: targetSessionId() }, host.location.origin)
          },
        } : {}),
        insertGoal: () => insertCommand(targetSessionId(), 'goal'),
        listTools: async (signal: AbortSignal) => {
          const { result } = await api.tools.list({ sessionId: targetSessionId() }, signal)
          if (!result.ok) throw new Error(`tool.list failed: ${result.error.code}: ${result.error.message}`)
          return result.value.tools
        },
        selectTools: async (selected: readonly string[], subagentsEnabled?: boolean) => {
          const { result } = await api.tools.select({ sessionId: targetSessionId(), tools: selected,
            ...(subagentsEnabled === undefined ? {} : { subagentsEnabled }) })
          if (!result.ok) throw new Error(`tool.select failed: ${result.error.code}: ${result.error.message}`)
          return result.value.tools
        },
      }
    },
  }, ExtensionControl)

  // The default composer body: its own single slot inside the composer
  // chain's fallback. Public machine surface arrives via the
  // provide channel above; the keyboard command face and the stop/retry
  // verbs ride this inject (package-internal — hub and bar are one plugin).
  // Session-maybe: with no current session the machine faces are absent and
  // the hooks compartment binds static empty sources (module constants, so
  // observableHook caching and hook order stay stable across transitions).
  slots.register({
    name: 'conversation.composer.bar',
    locale: NS,
    // The two named control seats in the bar's tool row (plan beside the
    // access control, model right); empty until their owning plugins
    // register.
    children: {
      'conversation.input.attachments': { kind: 'single', scope: 'session-maybe' },
      'conversation.input.plan': { kind: 'single', scope: 'session' },
      'conversation.input.model': { kind: 'single', scope: 'session' },
    },
    inject: (sessionId: SessionId | undefined): ComposerBarInjected => {
      if (sessionId === undefined) {
        return {
          keyboard: undefined,
          addImages: undefined,
          uploadFiles: undefined,
          openFile: undefined,
          removeFile: undefined,
          removeImage: undefined,
          draftImages: undefined,
          resolveSubmitMode: (running, gesture, steeringAvailable) =>
            submissionPolicy.resolve(running, gesture, steeringAvailable),
          toggleCommandMenu: undefined,
          stop: undefined,
          command: undefined,
          setPermission: undefined,
          hooks: {
            notices: ABSENT_NOTICES, lexicon: ABSENT_LEXICON, menuLauncher: ABSENT_MENU_LAUNCHER, ctrlEnterToSend, pastePreferences,
          },
        }
      }
      const conversation = concreteConversation(ctx)
      const shell = inputHub.shell(sessionId)
      const inputTriggers = inputHub.inputTriggers(sessionId)
      return {
        keyboard: shell,
        addImages: (files) => {
          try {
            const images = conversation.createDraftImages(files)
            if (!shell.addImages(images.map(image => image.id))) {
              conversation.releaseDraftImages(images)
            }
            return null
          } catch (error: unknown) {
            if (error instanceof UnsupportedImageMediaTypeError) {
              // Positive copy: the supported list is fixed in imageMediaType,
              // and naming it beats echoing the rejected MIME type back.
              return t('image.unsupportedType')
            }
            return error instanceof Error ? error.message : String(error)
          }
        },
        uploadFiles: uploadWorkspaceFile === undefined
          ? undefined
          : async (files, signal, progress) => {
            const paths: string[] = []
            for (const file of files) {
              signal.throwIfAborted()
              paths.push(await stageReferencedFile(sessionId, file, signal, progress))
            }
            return paths
          },
        ...(uploadWorkspaceFile === undefined ? {} : {
          uploadText: (text: string, signal: AbortSignal, progress: (loaded: number, total: number) => void) =>
            stageReferencedFile(sessionId, new File([text], `paste-${Date.now()}.txt`, { type: 'text/plain' }), signal, progress, text),
          readPastedText: async (path: string, signal: AbortSignal) => {
            const file = shell.snapshot.files.find(file => file.path === path)
            if (file?.attachmentId === undefined || file.pastedText === undefined) throw new Error(t('file.loadFailed'))
            const response = await fetch(`${attachmentBasePath}/${encodeURIComponent(file.attachmentId)}/content`, {
              credentials: 'same-origin', signal,
            })
            if (!response.ok) throw await responseError(response, t('file.loadFailed'))
            return await response.text()
          },
        }),
        openFile: (path) => {
          const preview = composerFilePreviews.get(sessionId)
          if (preview === undefined) throw new Error('Composer file preview has no matching session')
          preview(path)
        },
        removeFile: (path) => {
          const before = shell.snapshot
          if (before.phase === 'adjudicating' || before.phase === 'submitting') return
          const file = before.files.find(candidate => candidate.path === path)
          shell.removeFile(path)
          if (file?.attachmentId === undefined) return
          void fetch(`${attachmentBasePath}/${encodeURIComponent(file.attachmentId)}`, {
            method: 'DELETE', credentials: 'same-origin', headers: { Accept: 'application/json' },
          }).then(async (response) => {
            if (!response.ok && response.status !== 404) throw await responseError(response, t('file.removeAttachmentFailed'))
          }).catch((error: unknown) => { shell.notify('error', error instanceof Error ? error.message : String(error)) })
        },
        removeImage: (id) => {
          conversation.releaseDraftImage(id)
          shell.removeImage(id)
        },
        draftImages: ids => conversation.draftImages(ids),
        resolveSubmitMode: (running, gesture, steeringAvailable) =>
          submissionPolicy.resolve(running, gesture, steeringAvailable),
        toggleCommandMenu: inputTriggers === undefined
          ? undefined
          : (selection) => {
            shell.dismissPopup()
            const snapshot = shell.snapshot
            inputTriggers.toggleSource('command', {
              trigger: '/',
              query: '',
              quoted: false,
              position: snapshot.draft.slice(0, selection.start).trim() === '' ? 'leading' : 'inline',
              span: { ...selection, draftRev: snapshot.draftRev },
            })
          },
        stop: () => {
          scopedConversation(sessions, sessionId).cancel().catch(() => {
            // Stop failure surfaces via snapshot.promptError; nothing to restore.
          })
        },
        setPermission: async (preset, closeTerminals) => {
          const { result } = await api.sessions.setPermission({ sessionId, preset, closeTerminals })
          if (!result.ok) {
            throw new Error(t(result.error.code === 'agent-busy' ? 'access.stopFirst' : 'access.changeFailed'))
          }
          return result.value
        },
        ...(host !== null && dshEmbedded() ? {
          confirmFullAccess: (signal: AbortSignal) => requestFullAccessConfirmation(host, sessionId, signal),
        } : {}),
        command: async (line) => {
          const session = sessions.binding(sessionId)?.session
          if (session === undefined) return false
          const result = await session.command(line)
          if (!result.ok) {
            shell.notify('error', result.error.message)
            return false
          }
          return result.value.matched
        },
        hooks: {
          notices: shell.notices,
          lexicon: shell.lexicon,
          menuLauncher: inputTriggers?.launcher ?? ABSENT_MENU_LAUNCHER,
          ctrlEnterToSend,
          pastePreferences,
        },
      }
    },
  }, InputBar)

  // The approval takeover: a selector-routed entry of the chain this package
  // just declared (the ui-user-questions registration pattern; the entry lives here
  // because approval answering is core conversation UX, not an optional tool).
  // Zero business face — data and verbs both ride the matched carrier.
  // priority 1: question takeovers (default 0) win when both kinds are
  // pending — a question is a conversation the model is waiting on, while an
  // approval only blocks one tool call; answering the question first cannot
  // strand the approval (it re-elects the moment the question resolves).
  slots.register({ name: 'conversation.composer', select: selectApproval, priority: 1, locale: NS }, ApprovalPanel)

  // The chat view: first entry of the ring this package just declared.
  // ChatView owns only the stable ordered Node list. Business renderers are
  // independently keyed behind its one Node seat.
  slots.register({
    name: 'conversation.view',
    id: 'chat',
    order: 0,
    label: () => t('view.chat'),
    locale: NS,
    children: {
      'conversation.chat.node': { kind: 'keyed', scope: 'session', inject: chatNodeInject },
      'conversation.message.images': { kind: 'single', scope: 'session' },
    },
    store: chatStore,
    inject: (sessionId: SessionId, actions: BoundActions<typeof chatStore>): ChatViewInjected => {
      const conversation = concreteConversation(ctx)
      const scoped = scopedConversation(sessions, sessionId)
      const sourceInput = inputHub.shell(sessionId)
      let forkPending = false
      const forkConversation = async (seq: number): Promise<void> => {
        if (forkPending) return
        forkPending = true
        const embeddedSessionId = dshInjectedSessionId()
        try {
          const source = sessions.binding(sessionId)?.session
          if (source === undefined) throw new Error('Conversation source is unavailable')
          const childId = await sessions.fork({
            sessionId,
            atSeq: seq,
            increaseTitle: !dshEmbedded(),
          })
          if (host?.__DSH_EMBEDDED__ === true) {
            const parent = host.__DSH_EMBED_HOST__ ?? host.parent
            parent.postMessage({
              type: 'wangh:dsh:chat-forked',
              sessionId: embeddedSessionId,
              chatId: childId,
            }, host.location.origin)
          } else {
            sessions.open(childId)
          }
        } catch (error: unknown) {
          sourceInput.notify('error', `${t('message.branchFailed')}: ${error instanceof Error ? error.message : String(error)}`)
        } finally {
          forkPending = false
        }
      }
      const editMessage = async (message: ChatNode<'user'>['data']): Promise<void> => {
        const source = sessions.binding(sessionId)?.session
        if (source === undefined) throw new Error(t('message.editFailed'))
        const basePath = hostBasePath(host)
        const files = await Promise.all(message.content.filter(block => block.type === 'image').map(async (block) => {
          const result = await source.readAttachment(block.attachment.attachmentId)
          if (!result.ok) throw new Error(result.error.message)
          return new File([Uint8Array.from(result.value.data)], result.value.attachment.name ?? 'image', {
            type: result.value.attachment.mediaType,
          })
        }))
        const images = conversation.createDraftImages(files)
        try {
          const serialized = await conversation.serializeDraftImages(images.map(image => image.id))
          const response = await fetch(`${basePath}/_wangh/edit`, {
            method: 'POST', credentials: 'same-origin',
            headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
            body: JSON.stringify({
              sessionId, beforeSeq: message.seq, requestId: crypto.randomUUID(),
              clientTimeZone: new Intl.DateTimeFormat().resolvedOptions().timeZone,
              content: [...serialized.map(image => ({ type: 'image', ...image })), ...message.content.filter(block => block.type === 'text')],
            }),
          })
          if (!response.ok) throw await responseError(response, t('message.editFailed'))
          const envelope = await response.json() as {
            result: { ok: boolean; error?: { code: string; message: string } }
            workspace?: unknown
          }
          if (!envelope.result.ok) {
            const error = envelope.result.error
            throw new Error(error?.code === 'agent-busy' ? t('message.editBusy')
              : error?.code === 'session-not-found' ? t('message.editStale')
                : error?.message ?? t('message.editFailed'))
          }
          const next = workspaceBindingFromValue(envelope.workspace)
          if (next === null || next.sessionId === undefined) throw new Error('Invalid workspace response')
          if (dshInjectedSessionId() !== sessionId) return
          const draft = sourceInput.snapshot
          const draftFiles = conversation.draftImages(draft.imageIds).map(image => image.file)
          await applyWorkspaceBinding(next)
          const nextInput = inputHub.shell(next.sessionId as SessionId)
          nextInput.setDraft(draft.draft)
          nextInput.addFiles(draft.files)
          nextInput.addImages(conversation.createDraftImages(draftFiles).map(image => image.id))
        } finally {
          conversation.releaseDraftImages(images)
        }
      }
      return {
        openDetails: (target) => {
          actions.setDetailsMode('details')
          actions.select(target)
          layout.openDetails()
        },
        hooks: { transcriptView },
        fileMentions: owner => ctx.get('chatFileMentions')?.forClosing(owner),
        previewImage: host?.__DSH_EMBEDDED__ === true ? (src, alt) => {
          const parent = host.__DSH_EMBED_HOST__ ?? host.parent
          parent.postMessage({ type: 'wangh:dsh:image-preview', src, alt }, host.location.origin)
        } : undefined,
        openFile: (path) => {
          if (host?.__DSH_EMBEDDED__ === true && /^\/api\/v1\/files\/[a-zA-Z0-9_-]+\/content(?:\/[^/]*)?$/.test(path)) {
            const parent = host.__DSH_EMBED_HOST__ ?? host.parent
            parent.postMessage({ type: 'wangh:dsh:file-preview', src: path.replace(/(\/content)\/.*$/, '$1') }, host.location.origin)
            return Promise.resolve()
          }
          const cwd = sessions.list.getSnapshot().byId[sessionId]?.cwd
          const workspaceRootAlias = path === '.' || path === './' || path === '.\\'
          const resolved = workspaceRootAlias && cwd !== undefined
            ? cwd
            : resolveWorkspacePath(cwd, path)
          // DSH's produced-files row uses `.` for "show in folder". Keep
          // that action inside the native Workspace view instead of trying
          // to decode a directory as a file in the details pane.
          if (workspaceRootAlias || path.endsWith('/') || path.endsWith('\\')) {
            actions.setWorkspaceDirectory(resolved)
            actions.setFile(null)
            actions.select(null)
            actions.setDetailsMode('workspace')
            layout.openDetails()
            return Promise.resolve()
          }
          // Keep file inspection in the native DSH details surface. The Host
          // workspace service remains the source of file bytes (PDF/code/image
          // renderers), while the Promise-shaped callback lets ChatView retain
          // its retry/error state contract.
          actions.setFile({ path: resolved })
          actions.select(null)
          actions.setDetailsMode('workspace')
          layout.openDetails()
          return Promise.resolve()
        },
        loadOlder: () => { void scoped.loadOlder() },
        loadImage: attachment => conversation.resolveImage(sessionId, attachment),
        // Unregistered 'trajectory' id is safe: the tab ring falls back to
        // the first view, and the untouched inspect target stays inert.
        inspectCall: (callId) => {
          actions.setInspect({ callId })
          actions.setView('trajectory')
        },
        chatScroll: {
          save: (position) => {
            if (position === null) chatScrollPositions.delete(sessionId)
            else chatScrollPositions.set(sessionId, position)
          },
          read: () => chatScrollPositions.get(sessionId) ?? null,
        },
        forkAt: dshReadOnly() ? undefined : (seq) => { void forkConversation(seq) },
        editMessage: host?.__DSH_EMBEDDED__ === true && !dshReadOnly() ? editMessage : undefined,
      }
    },
  }, ChatView)

  // Session stats stick with the composer (composer.dock = stats-line family).
  slots.register({
    name: 'conversation.composer.dock',
    id: 'stats',
    order: 0,
    locale: NS,
    store: billingStore,
    inject: () => ({ loadBilling }),
  }, StatsLine)

  // Class-plugin mount (packages/AGENTS.md service form): the service
  // registers itself as `conversation` and lives on its own child fiber.
  // Presentation registrants depend directly on their slot declarations;
  // this service remains only where conversation actions are required.
  ctx.plugin(ConversationController, { input: inputHub, blocks: composerBlocks })

  // The plan strip rides the input dock above the queue rows (same posture).
  ctx.plugin(todoDockEntry)

  // The read-only queue dock entry rides the same
  // registration path into the input dock declared above.
  ctx.plugin(queueDockEntry)

  slots.register({
    name: 'details',
    locale: NS,
    children: {
      'conversation.details.tool': { kind: 'single', scope: 'session' },
    },
    store: chatStore,
    inject: (sessionId: SessionId): DetailsInjected => {
      const manualFileChanges = createSnapshotStore<readonly WorkspaceManualFileChange[]>([], {
        persist: { name: `dsh.conversation.fileEdits.${sessionId}` },
      })
      return {
        closeDetails: () => { layout.closeDetails() },
        workspaces: dshReadOnly() ? {
          readFile: workspaces.readFile.bind(workspaces),
          listDirectory: workspaces.listDirectory.bind(workspaces),
        } : workspaces,
        listFileChanges: () => {
          const session = sessions.binding(sessionId)?.session
          return session === undefined ? [] : collectFileChanges(session.getSnapshot().chat)
        },
        ...(host?.__DSH_EMBEDDED__ === true && !dshReadOnly() ? {
          compareFiles: async (original: string, revised: string, ignoreWhitespace: boolean, signal: AbortSignal) => {
            if (dshInjectedSessionId() !== sessionId) throw new Error(t('file.workspaceChanged'))
            const response = await fetch(`${hostBasePath(host)}/_wangh/workspace/compare`, {
              method: 'POST', credentials: 'same-origin', signal,
              headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
              body: JSON.stringify({ original, revised, ignore_whitespace: ignoreWhitespace }),
            })
            if (!response.ok) throw await responseError(response, t('file.compareFailed'))
            const comparison = parseFileComparison(await response.json())
            if (comparison === null) throw new Error(t('file.compareFailed'))
            return comparison
          },
        } : {}),
        ...(dshReadOnly() ? {} : { quoteFile: (path: string, text: string, isDirectory = false) => {
          const input = inputHub.shell(sessionId)
          const { draft } = input.snapshot
          const cwd = sessions.list.getSnapshot().byId[sessionId]?.cwd?.replaceAll('\\', '/').replace(/\/+$/, '')
          const normalized = path.replaceAll('\\', '/')
          const relative = cwd !== undefined && normalized.startsWith(`${cwd}/`)
            ? normalized.slice(cwd.length + 1)
            : normalized === cwd ? '.' : normalized
          if (/[\u0000-\u001f\u007f"]/u.test(relative)) return false
          const span = input.caretSpan()
          if (isDirectory) {
            const mention = fileReference(`${relative.replace(/\/+$/, '')}/`).ref
            const gap = span.start === 0 || /\s/u.test(draft[span.start - 1]!) ? '' : ' '
            return input.insertText(`${gap}${mention}`, span, true)
          }
          if (!input.insertReference(fileReference(relative), span)) return false
          if (text !== '') {
            input.insertText(`\n${text.split('\n').map(line => `> ${line}`).join('\n')}\n\n`, input.caretSpan())
          }
          return true
        } }),
        ...(host?.__DSH_EMBEDDED__ === true ? {
          readAttachment: async (attachmentId: string, signal?: AbortSignal) => {
            const response = await fetch(`${attachmentBasePath}/${encodeURIComponent(attachmentId)}/preview`, {
              credentials: 'same-origin', headers: { Accept: 'application/json' },
              ...(signal === undefined ? {} : { signal }),
            })
            if (!response.ok) throw await responseError(response, t('file.loadFailed'))
            return await response.json() as WorkspaceFileView
          },
          downloadAttachmentUrl: (attachmentId: string) => `${attachmentBasePath}/${encodeURIComponent(attachmentId)}/content`,
          downloadUrl: (path: string) => `${hostBasePath(host)}/_wangh/workspace/download?${new URLSearchParams({ path })}`,
        } : {}),
        ...(uploadWorkspaceFile === undefined ? {} : {
          uploadFile: uploadWorkspaceFile,
        }),
        ...(saveWorkspaceFile === undefined ? {} : {
          saveFile: async (path: string, content: string, previousContent?: string) => {
            if (dshInjectedSessionId() !== sessionId) throw new Error(t('file.workspaceChanged'))
            await saveWorkspaceFile(path, content)
            if (previousContent !== undefined) {
              manualFileChanges.set(rememberManualFileChange(manualFileChanges.getSnapshot(), path, previousContent, content))
            }
          },
          changeEntry: async (path: string, action: 'rename' | 'trash', name?: string) => {
            const response = await fetch(`${hostBasePath(host)}/_wangh/workspace/entry`, {
              method: 'POST',
              credentials: 'same-origin',
              headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
              body: JSON.stringify({ path, action, name }),
            })
            if (!response.ok) throw await responseError(response, 'Workspace entry change failed')
          },
        }),
        hooks: { workspaceBinding: workspaceBindingStore, manualFileChanges },
      }
    },
  }, DetailsPanel)

  slots.inject('shell.bottom', () => slots.register({
    name: 'shell.bottom',
    locale: NS,
    inject: (): TerminalDockInjected => ({
      hooks: { workspaceBinding: workspaceBindingStore },
      createTerminal,
      connectTerminal,
      closeTerminal,
      closeDock: () => { layout.closeTerminal() },
    }),
  }, TerminalDock))

}
