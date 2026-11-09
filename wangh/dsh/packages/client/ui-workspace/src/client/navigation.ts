/** Workspace archive and directory UI capability. */

import { Service, type Context } from '@deepseek-ai/cordis'
import {
  dshEmbedded, dshReadOnly, dshInjectedSessionId, dshInjectedWorkspaceRoot, dshInjectedSessionBlank,
  dshEmbeddedTargetMessage, dshEmbeddedChatTitleMessage, setDshEmbeddedChatTitle,
  setDshEmbeddedTarget, DSH_EMBEDDED_REBOUND_MESSAGE,
} from '@deepseek-ai/dsh-client-connection/embed'
import type { ConnectionHandle } from '@deepseek-ai/dsh-client-connection/client'
import type { ClientRemote, DirectoryListing, RemoteFailure } from '@deepseek-ai/dsh-api-remotes/client'
import type {
  ISessions,
  SessionCreateError,
  SessionBinding,
  SessionReference,
  SessionTarget,
  SessionListState,
} from '@deepseek-ai/dsh-api-session-controller/client'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import type { SubagentAddress } from '@deepseek-ai/dsh-subagent/client'
import type {
  IWorkspaces, WorkspaceId, WorkspaceSnapshot, WorkspaceView,
} from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { DraftInitializationOptions } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { RowToast } from './contract/slots.ts'
import { pinOrderAccounts, pinOrderSource } from './pin-order.ts'
import type { WorkspaceViewStoreActions } from './stores.ts'

interface MainSelection {
  readonly sessionId?: SessionId
  readonly subagentAddress?: SubagentAddress
}

/** Optional content preparation for the resolved target Session. */
export type StartSessionOptions = DraftInitializationOptions

/** Workspace archive and directory operations consumed by Client UI domains. */
export interface UiWorkspace {
  /**
   * Confirm that the selected, opened Conversation has committed its main view.
   * @param sessionId - Session rendered by the main Conversation shell.
   */
  mainRendered(sessionId: SessionId): void
  /**
   * Select a Session and show its Conversation as one UI navigation action.
   * @param target - known Session identity or explicit ordinary/direct-parent address to display.
   */
  openSession(target: SessionTarget): void
  /**
   * Connect a Workspace and open its Session unless a later navigation supersedes it.
   * @param workspaceId - target Workspace.
   * @param beforeOpen - optional synchronous preparation for the selected Session,
   * skipped after supersession; a throw aborts the open and releases the retained reference.
   * @returns completion; a superseded request may create a Session but does not open it.
   * @throws on failure; a refused creation is also shown through the Workspace
   * notice unless a later navigation or disposal superseded the request.
   */
  openWorkspace(workspaceId: WorkspaceId, beforeOpen?: (sessionId: SessionId) => void): Promise<void>
  /**
   * Fork a Session without changing the current selection.
   * @param sessionId - source Session.
   * @param onCreated - observer before the optional child-title update.
   * @returns the child SessionId after creation and inherited-title increment.
   */
  forkSession(sessionId: SessionId, onCreated?: (childId: SessionId) => void): Promise<SessionId>
  /**
   * Resolve the reusable or newly created blank Session for a Workspace.
   * @param workspaceId - target Workspace.
   * @returns a Session already addressable through the Session Controller.
   */
  connectWorkspace(workspaceId: WorkspaceId): Promise<SessionId>
  /**
   * Start a New Session flow and navigate to its Session; a creation the Host
   * refuses is shown through the Workspace notice and leaves the selection as it was.
   * @param workspaceId - explicit target; absent inherits the current or most recent Workspace.
   * @param options - initial content; existing text or attachments are preserved unless clearPreviousDraft is true.
   */
  startSession(workspaceId?: WorkspaceId, options?: StartSessionOptions): void
  /**
   * Archive a Session and clear it when it is the current selection.
   * @param sessionId - Session to archive.
   * @param options - `stopActivity` asks the Host to stop the Session's running work instead of refusing.
   */
  archiveSession(sessionId: SessionId, options?: { readonly stopActivity?: boolean }): Promise<void>
  /**
   * Unarchive a Session, restoring it to its recorded Workspace position.
   * @param sessionId - Session to unarchive.
   */
  unarchiveSession(sessionId: SessionId): Promise<void>
  /**
   * Pin a Session on the Host, then lead it in its accounts' saved orders
   * (its Workspace group or Ungrouped, and the flat list). The order write
   * reads the memberships current at completion, so reorders that landed
   * while the Host call was pending keep their positions.
   * @param sessionId - Session to pin.
   */
  pinSession(sessionId: SessionId): Promise<void>
  /**
   * Unpin a Session on the Host; saved positions stay as they are.
   * @param sessionId - Session to unpin.
   */
  unpinSession(sessionId: SessionId): Promise<void>
  /**
   * Open the Host-native directory picker.
   * @returns the selected directory, or null when cancelled.
   */
  pickDirectory(): Promise<string | null>
  /**
   * List one Host directory level.
   * @param path - directory path; absent selects the Host home.
   * @param signal - cancellation for a superseded scan.
   * @returns directory entries and breadcrumb ancestry.
   */
  listDirectory(path?: string, signal?: AbortSignal): Promise<DirectoryListing>
  /**
   * Create a child directory.
   * @param path - existing parent directory.
   * @param name - child directory name.
   * @returns created absolute path.
   */
  createDirectory(path: string, name: string): Promise<string>
}

declare module '@deepseek-ai/cordis' {
  interface Context {
    /** Cross-Controller Workspace navigation and directory UI capability. */
    uiWorkspace: UiWorkspace
  }
}

/** Structured directory failure exposed to directory UI consumers. */
export class DirectoryBrowseError extends Error {
  override readonly name = 'DirectoryBrowseError'

  /** @param rpcError - Host directory business failure. */
  constructor(readonly rpcError: RemoteFailure) {
    super(`directory browse failed: ${rpcError.code}: ${rpcError.message}`)
  }
}

/** Implements Workspace archive and directory UI operations. */
class UiWorkspaceService extends Service implements UiWorkspace {
  private readonly connecting = new Map<WorkspaceId, Promise<SessionId>>()
  private readonly lifetime = new AbortController()
  private readonly selection = createSnapshotStore<MainSelection>(
    {}, { persist: { name: 'dsh.sessions.current' } },
  )
  private mainReference: SessionReference | undefined
  private renderedMainSessionId: SessionId | undefined
  private embeddedMainRendered: ((sessionId: SessionId) => void) | undefined

  /**
   * @param ctx - Client root Context.
   * @param directoryPicker - the directory-picking Remote namespace.
   * @param workspaces - pure Workspace Controller.
   * @param sessions - pure Session Controller.
   * @param view - the browser's viewing-store write set (one instance shared with its registration).
   * @param notify - show one notice through the Workspace notice channel.
   */
  constructor(
    ctx: Context,
    private readonly directoryPicker: ClientRemote['directoryPicker'],
    private readonly workspaces: IWorkspaces,
    private readonly sessions: ISessions,
    private readonly view: Pick<WorkspaceViewStoreActions, 'pinSessionOrder'>,
    private readonly notify: (toast: RowToast) => void,
  ) {
    super(ctx, 'uiWorkspace')
    ctx.effect(() => {
      const stop = dshEmbedded() ? this.watchEmbeddedNavigation() : this.watchNavigation()
      return () => {
        stop()
        this.lifetime.abort()
        const reference = this.mainReference
        this.mainReference = undefined
        reference?.release()
      }
    }, 'ui-workspace: Workspace navigation policy')
  }

  mainRendered(sessionId: SessionId): void {
    if (this.mainReference?.sessionId !== sessionId) return
    this.renderedMainSessionId = sessionId
    this.embeddedMainRendered?.(sessionId)
  }

  async connectWorkspace(workspaceId: WorkspaceId): Promise<SessionId> {
    const workspace = this.workspaces.list.getSnapshot().items
      .find(item => item.workspaceId === workspaceId)
    if (workspace === undefined) {
      throw new Error(`uiWorkspace.connectWorkspace: unknown workspace ${workspaceId}`)
    }
    const inflight = this.connecting.get(workspaceId)
    if (inflight !== undefined) return inflight

    const attempt = this.reuseOrCreateBlank(workspace)
      .finally(() => { this.connecting.delete(workspaceId) })
    this.connecting.set(workspaceId, attempt)
    return attempt
  }

  private reuseOrCreateBlank(workspace: WorkspaceView): Promise<SessionId> {
    const archived = this.workspaces.list.getSnapshot().archivedSessionIds
    const sessions = this.sessions.list.getSnapshot()
    for (const id of sessions.ids) {
      const summary = sessions.byId[id]
      if (summary === undefined || !summary.blank || summary.cwd !== workspace.path
        || !workspace.sessionIds.includes(id) || archived.includes(id)) continue
      return this.reuseBlank(workspace.workspaceId, id)
    }
    return this.sessions.create({ workspaceId: workspace.workspaceId })
  }

  private async reuseBlank(workspaceId: WorkspaceId, sessionId: SessionId): Promise<SessionId> {
    try {
      return await this.sessions.create({ workspaceId, sessionId })
    } catch (error: unknown) {
      if (sessionCreateErrorOf(error)?.rpcError.code !== 'session/writer-held') throw error
      return this.sessions.create({ workspaceId })
    }
  }

  openSession(target: SessionTarget): void {
    this.replaceMain(target, this.lifetime.signal, 'reveal')
  }

  async openWorkspace(workspaceId: WorkspaceId, beforeOpen?: (sessionId: SessionId) => void): Promise<void> {
    const navigation = AbortSignal.any([this.ctx.layout.beginNavigation(), this.lifetime.signal])
    let sessionId: SessionId
    try {
      sessionId = await this.connectWorkspace(workspaceId)
    } catch (error: unknown) {
      // Reported here, not in connectWorkspace: startup restoration calls that
      // directly and stays console-only.
      if (!navigation.aborted) this.notify({ kind: 'createFailed', message: creationFailureMessage(error) })
      throw error
    }
    if (navigation.aborted) return
    this.replaceMain(sessionId, navigation, 'reveal', beforeOpen)
  }

  async forkSession(sessionId: SessionId, onCreated?: (childId: SessionId) => void): Promise<SessionId> {
    return this.sessions.fork({ sessionId, increaseTitle: true, ...onCreated === undefined ? {} : { onCreated } })
  }

  startSession(workspaceId?: WorkspaceId, options?: StartSessionOptions): void {
    const draftOptions = options === undefined ? undefined : { ...options }
    const initializeDraft = draftOptions !== undefined
      && (draftOptions.prompt !== undefined || draftOptions.clearPreviousDraft === true)
    const workspace = this.workspaces.list.getSnapshot()
    const sessions = this.sessions.list.getSnapshot()
    const current = this.mainReference?.sessionId
    const currentWorkspaceId = current === undefined
      ? undefined
      : workspace.items.find(item => item.sessionIds.includes(current))?.workspaceId
    const recent = workspace.phase === 'ready' && sessions.phase === 'ready'
      ? recentWorkspace(workspace.items, sessions.byId)
      : undefined
    const target = workspaceId ?? currentWorkspaceId ?? recent
    if (target === undefined) {
      if (initializeDraft) {
        this.notify({ kind: 'createFailed', message: this.ctx.locale.bind('workspace')('draft.workspaceRequired') })
        return
      }
      this.clearMain()
      return
    }
    void this.openWorkspace(target, initializeDraft ? (id) => {
      const binding = this.sessions.binding(id)
      if (binding === undefined) this.draftPreparationFailed()
      this.prepareDraft(binding, draftOptions)
    } : undefined).catch(
      (reason: unknown) => { console.warn('new session failed:', reason) },
    )
  }

  private prepareDraft(binding: SessionBinding, options: DraftInitializationOptions): void {
    const conversation = this.ctx.get('conversation')
    if (conversation === undefined) this.draftPreparationFailed()
    if (conversation.input.requestDraftInitialization(binding, options) === 'blocked') this.draftPreparationFailed()
  }

  private draftPreparationFailed(): never {
    const message = this.ctx.locale.bind('workspace')('draft.initializationFailed')
    this.notify({ kind: 'createFailed', message })
    throw new Error(message)
  }

  async archiveSession(sessionId: SessionId, options: { readonly stopActivity?: boolean } = {}): Promise<void> {
    await this.workspaces.archiveSession(sessionId, options)
    if (this.mainReference?.sessionId === sessionId) this.clearMain()
  }

  async unarchiveSession(sessionId: SessionId): Promise<void> {
    await this.workspaces.unarchiveSession(sessionId)
  }

  async pinSession(sessionId: SessionId): Promise<void> {
    await this.workspaces.pinSession(sessionId)
    const { items, pinnedSessionIds, archivedSessionIds } = this.workspaces.list.getSnapshot()
    this.view.pinSessionOrder(
      sessionId,
      pinOrderAccounts(items, sessionId),
      pinOrderSource(items, this.sessions.list.getSnapshot(), { pinnedSessionIds, archivedSessionIds }),
    )
  }

  async unpinSession(sessionId: SessionId): Promise<void> {
    await this.workspaces.unpinSession(sessionId)
  }

  async pickDirectory(): Promise<string | null> {
    const result = await this.directoryPicker.pick()
    if (!result.ok) throw new Error(`directory picker failed: ${result.error.message}`)
    return result.value
  }

  async listDirectory(path?: string, signal?: AbortSignal): Promise<DirectoryListing> {
    const result = await this.directoryPicker.list(path, signal)
    if (!result.ok) throw new DirectoryBrowseError(result.error)
    return result.value
  }

  async createDirectory(path: string, name: string): Promise<string> {
    const result = await this.directoryPicker.createDirectory(path, name)
    if (!result.ok) throw new DirectoryBrowseError(result.error)
    return result.value
  }

  /** Publish resident carrier loss through runtime-state; host retargets and first connection are excluded. */
  private watchEmbeddedNavigation(): () => void {
    const connection = this.ctx.get('connection') as ConnectionHandle
    let navigation = new AbortController()
    let requestId: string | undefined
    let loadedId: SessionId | undefined
    let retargeting = false
    let carrierReported = false
    // An accepted message edit names its source and replacement Session before the host retargets.
    let announcedReplacement: { readonly sourceSessionId: string; readonly sessionId: string } | undefined
    // Replacement Session prepared off-screen while the replaced Session stays on screen.
    let replacingId: SessionId | undefined
    const setReplacing = (id: SessionId | undefined): void => {
      replacingId = id
      // The attribute only styles rendered Conversation rows; headless embeds have no document.
      const root = (globalThis as { document?: Document }).document?.documentElement
      if (id === undefined) root?.removeAttribute('data-dsh-main-replacing')
      else root?.setAttribute('data-dsh-main-replacing', '')
    }
    let activation: {
      generation: ReturnType<ConnectionHandle['generation']['getSnapshot']>
      connected: PromiseWithResolvers<void>
      id: SessionId
      cwd: string
      ready: boolean
      rendered: boolean
    } | undefined
    const parent = window.parent
    const publish = (type: string, detail: Record<string, unknown>): void => {
      parent.postMessage({ type, ...detail }, window.location.origin)
    }
    const runtimeState = (id: SessionId, detail: Record<string, unknown>): void => {
      const projections = this.sessions.list.getSnapshot().byId[id]?.projectionValues
      const agentPreset = projections?.agentPreset
      const imageGeneration = projections?.modelSelection?.next?.imageGeneration
      publish('wangh:dsh:runtime-state', { sessionId: id, ...detail,
        ...(typeof agentPreset === 'string' ? { agentPreset } : {}),
        ...(imageGeneration === undefined ? {} : { imageGeneration }),
      })
    }
    const acknowledge = (id: SessionId, cwd: string): void => {
      if (activation?.id !== id || !activation.ready || !activation.rendered
        || navigation.signal.aborted || this.lifetime.signal.aborted
        || connection.generation.getSnapshot() !== activation.generation) return
      retargeting = false
      carrierReported = false
      if (replacingId === id) setReplacing(undefined)
      runtimeState(id, { ready: true })
      if (requestId === undefined) publish('wangh:dsh:ready', { sessionId: id, workspaceRoot: cwd })
      else publish(DSH_EMBEDDED_REBOUND_MESSAGE, { requestId, sessionId: id, workspaceRoot: cwd })
    }
    const activate = (): void => {
      const generation = connection.generation.getSnapshot()
      const id = dshInjectedSessionId()
      const cwd = dshInjectedWorkspaceRoot()
      if (id === undefined || cwd === undefined) {
        navigation.abort()
        activation = undefined
        return
      }
      const createDraft = loadedId !== id && !dshReadOnly() && dshInjectedSessionBlank() !== false
      if (generation === undefined && activation?.generation !== undefined) {
        navigation.abort()
        activation = undefined
        return
      }
      if (generation === undefined && !createDraft) return
      if (activation?.generation === undefined && activation?.id === id && !navigation.signal.aborted) {
        activation.cwd = cwd
        if (generation !== undefined) {
          activation.generation = generation
          activation.connected.resolve()
        }
        return
      }
      if (activation !== undefined && activation.generation === generation && activation.id === id && !navigation.signal.aborted) {
        activation.cwd = cwd
        if (activation.ready) acknowledge(id, cwd)
        return
      }
      navigation.abort()
      navigation = new AbortController()
      const current = { generation, connected: Promise.withResolvers<void>(), id, cwd, ready: false,
        rendered: this.mainReference?.sessionId === id && this.renderedMainSessionId === id }
      if (generation !== undefined) current.connected.resolve()
      activation = current
      const signal = AbortSignal.any([navigation.signal, this.lifetime.signal])
      void (async () => {
        // Draft display requires confirmed creation and native history readiness.
        using draft = createDraft ? await this.prepareEmbeddedDraft(id, cwd, signal, current.connected.promise) : undefined
        signal.throwIfAborted()
        // An edit replacement opens its history before selection, so the main
        // view swaps from the replaced Session straight to the loaded one.
        using prepared = draft === undefined && replacingId === id
          ? this.sessions.retain({ kind: 'session', sessionId: id }, { source: 'workspaceOperation', signal })
          : undefined
        if (prepared !== undefined) {
          await prepared.ready
          signal.throwIfAborted()
        }
        // The embedding Host already supplies an owned ordinary address.
        // Its follow validates existence without waiting for the catalog RPC.
        if (draft === undefined) this.openSession({ kind: 'session', sessionId: id })
        const reference = draft ?? this.mainReference
        if (reference === undefined) throw new Error('Embedded Session reference is unavailable')
        const binding = await reference.ready
        signal.throwIfAborted()
        if (current.generation === undefined || connection.generation.getSnapshot() !== current.generation) return
        const snapshot = binding.session.getSnapshot()
        if (snapshot.openState !== 'open') {
          const failure = snapshot.openError
          throw new Error(failure === null ? 'Embedded Session history did not open'
            : `${failure.code}: ${failure.message}`)
        }
        if (draft !== undefined) this.openSession(id)
        loadedId = id
        current.ready = true
        acknowledge(id, current.cwd)
      })().catch((error: unknown) => {
        if (signal.aborted) return
        if (activation === current) activation = undefined
        if (replacingId === id) setReplacing(undefined)
        const message = error instanceof Error ? error.message : String(error)
        const workspace = (globalThis as { __WANGH_WORKSPACE__?: { chatId?: string } }).__WANGH_WORKSPACE__
        const resumable = id === loadedId && workspace?.chatId !== undefined
          && message.startsWith('session/not-found')
        runtimeState(id, {
          ready: false,
          ...(resumable ? { recoverable: true, chatId: workspace.chatId, workspaceRoot: current.cwd } : {}),
          error: message,
        })
        if (requestId !== undefined) publish(DSH_EMBEDDED_REBOUND_MESSAGE, {
          requestId, sessionId: id, workspaceRoot: current.cwd, error: message,
        })
      })
    }
    const carrierState = (): void => {
      const state = connection.state.getSnapshot()
      if (state !== 'connecting' && state !== 'disconnected') return
      const id = dshInjectedSessionId()
      const cwd = dshInjectedWorkspaceRoot()
      const workspace = (globalThis as { __WANGH_WORKSPACE__?: { chatId?: string } }).__WANGH_WORKSPACE__
      if (retargeting || carrierReported || id === undefined || id !== loadedId
        || cwd === undefined || workspace?.chatId === undefined) return
      carrierReported = true
      runtimeState(id, { ready: false, recoverable: true, error: `connection-${state}`,
        chatId: workspace.chatId, workspaceRoot: cwd,
      })
    }
    const receive = (event: MessageEvent): void => {
      const title = dshEmbeddedChatTitleMessage(event, parent, window.location.origin)
      if (title !== null) { setDshEmbeddedChatTitle(title.title); return }
      const target = dshEmbeddedTargetMessage(event, parent, window.location.origin)
      if (target === null) return
      requestId = target.requestId
      const previousWorkspace = (globalThis as { __WANGH_WORKSPACE__?: unknown }).__WANGH_WORKSPACE__
      const previousSessionId = dshInjectedSessionId()
      const sameChatReplacement = typeof previousWorkspace === 'object' && previousWorkspace !== null
        && typeof target.workspace.chatId === 'string'
        && (previousWorkspace as { chatId?: unknown }).chatId === target.workspace.chatId
        && previousSessionId !== undefined && previousSessionId !== target.sessionId
      if (sameChatReplacement) {
        window.dispatchEvent(new CustomEvent('wangh:dsh:workspace-rebind', {
          detail: { sourceSessionId: previousSessionId, sessionId: target.sessionId },
        }))
      }
      const editReplacement = sameChatReplacement
        && (target.replacesSessionId === previousSessionId || (announcedReplacement !== undefined
          && announcedReplacement.sourceSessionId === previousSessionId
          && announcedReplacement.sessionId === target.sessionId))
        && this.mainReference?.sessionId === previousSessionId
      announcedReplacement = undefined
      const changed = setDshEmbeddedTarget(target)
      if (changed || connection.generation.getSnapshot() === undefined) retargeting = true
      window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: target.workspace }))
      if (changed) {
        navigation.abort()
        activation = undefined
        // An edited turn keeps the replaced Session on screen; any other retarget
        // clears it so a different Conversation is never shown under the new target.
        setReplacing(editReplacement ? target.sessionId : undefined)
        if (!editReplacement) this.clearMain()
        connection.reconnect('embedded-target')
        activate()
      } else if (connection.generation.getSnapshot() === undefined) {
        connection.reconnect()
        activate()
      }
      else activate()
    }
    this.embeddedMainRendered = (id) => {
      const current = activation
      if (current === undefined || current.rendered || current.id !== id
        || this.mainReference?.sessionId !== id || current.generation === undefined
        || navigation.signal.aborted || this.lifetime.signal.aborted
        || connection.generation.getSnapshot() !== current.generation) return
      current.rendered = true
      if (current.ready) acknowledge(id, current.cwd)
    }
    const announceReplacement = (event: Event): void => {
      const detail = (event as CustomEvent<{ sourceSessionId?: unknown; sessionId?: unknown } | null>).detail
      announcedReplacement = typeof detail?.sourceSessionId === 'string' && typeof detail.sessionId === 'string'
        ? { sourceSessionId: detail.sourceSessionId, sessionId: detail.sessionId }
        : undefined
    }
    const unsubscribe = connection.generation.subscribe(activate)
    const unsubscribeState = connection.state.subscribe(carrierState)
    window.addEventListener('message', receive)
    window.addEventListener('wangh:dsh:message-edit-rebind', announceReplacement)
    activate()
    return () => {
      navigation.abort()
      setReplacing(undefined)
      this.embeddedMainRendered = undefined
      unsubscribe()
      unsubscribeState()
      window.removeEventListener('message', receive)
      window.removeEventListener('wangh:dsh:message-edit-rebind', announceReplacement)
    }
  }

  /** Retain follow early, but keep a draft off-screen until creation confirms model initialization. */
  private async prepareEmbeddedDraft(
    sessionId: SessionId,
    cwd: string,
    signal: AbortSignal,
    connected: Promise<void>,
  ): Promise<SessionReference> {
    signal.throwIfAborted()
    const catalogued = Promise.withResolvers<void>()
    const cancelled = Promise.withResolvers<never>()
    const observe = (): void => {
      if (this.sessions.list.getSnapshot().byId[sessionId] !== undefined) catalogued.resolve()
    }
    const unsubscribe = this.sessions.list.subscribe(observe)
    const onAbort = (): void => { cancelled.reject(signal.reason) }
    signal.addEventListener('abort', onAbort, { once: true })
    try {
      observe()
      const creation = this.sessions.create({ sessionId, cwd })
      // Host publication can precede the embedding proxy's model initialization.
      // Without an early catalog row, create still supplies the known identity.
      await Promise.race([catalogued.promise, creation, cancelled.promise])
      signal.throwIfAborted()
      // Unary creation uses the newly scoped HTTP route while the push carrier
      // connects; retention waits for that carrier's current generation.
      await Promise.race([connected, cancelled.promise])
      signal.throwIfAborted()
      const reference = this.sessions.retain(sessionId, { source: 'workspaceOperation', signal })
      try {
        await Promise.race([creation, cancelled.promise])
        signal.throwIfAborted()
        return reference
      } catch (error: unknown) {
        reference.release()
        throw error
      }
    } finally {
      unsubscribe()
      signal.removeEventListener('abort', onAbort)
    }
  }

  private watchNavigation(): () => void {
    let initial: 'waiting' | 'connecting' | 'done' = 'waiting'
    const reconcile = (): void => {
      if (this.lifetime.signal.aborted) return
      if (this.clearArchivedCurrent()) return
      if (initial !== 'waiting') return
      const workspace = this.workspaces.list.getSnapshot()
      const sessions = this.sessions.list.getSnapshot()
      if (workspace.phase !== 'ready' || sessions.phase !== 'ready') return
      if (this.mainReference !== undefined) {
        initial = 'done'
        return
      }
      initial = 'connecting'
      void this.restoreSelection(workspace, sessions).then(
        () => { initial = 'done' },
        (reason: unknown) => {
          if (this.lifetime.signal.aborted) return
          initial = 'waiting'
          console.warn('initial Session restoration failed:', reason)
        },
      )
    }

    const disposeWorkspaces = this.workspaces.list.subscribe(reconcile)
    const disposeSessions = this.sessions.list.subscribe(reconcile)
    reconcile()
    return () => {
      this.lifetime.abort()
      disposeSessions()
      disposeWorkspaces()
    }
  }

  private async restoreSelection(workspaces: WorkspaceSnapshot, sessions: SessionListState): Promise<void> {
    const saved = this.selection.getSnapshot()
    if (saved.subagentAddress !== undefined) {
      this.replaceMain(saved.subagentAddress, this.lifetime.signal, 'preserve')
      return
    }
    const summary = saved.sessionId === undefined ? undefined : sessions.byId[saved.sessionId]
    const workspace = summary === undefined ? undefined
      : workspaces.items.find(item => item.sessionIds.includes(summary.id))
    if (summary !== undefined && (!summary.blank || workspace === undefined)) {
      this.replaceMain(summary.id, this.lifetime.signal, 'preserve')
      return
    }
    const navigation = AbortSignal.any([this.ctx.layout.beginNavigation(), this.lifetime.signal])
    let sessionId: SessionId | undefined
    if (summary !== undefined && workspace !== undefined && summary.cwd === workspace.path
      && !workspaces.archivedSessionIds.includes(summary.id)) {
      sessionId = await this.reuseBlank(workspace.workspaceId, summary.id)
    }
    let target = workspace?.workspaceId ?? recentWorkspace(workspaces.items, sessions.byId)
    if (target === undefined && workspaces.items.length === 0 && sessions.ids.length === 0) {
      const prepared = await this.initializeDefaultWorkspace(navigation)
      if (navigation.aborted) return
      target = prepared?.workspaceId
    }
    if (sessionId === undefined && target !== undefined) sessionId = await this.connectWorkspace(target)
    if (sessionId !== undefined && !navigation.aborted) {
      this.replaceMain(sessionId, navigation, 'preserve')
    }
  }

  private async initializeDefaultWorkspace(signal: AbortSignal): Promise<WorkspaceView | undefined> {
    try {
      return await this.workspaces.initializeDefault(signal)
    } catch (_error: unknown) {
      if (!signal.aborted) this.notify({ kind: 'defaultWorkspaceFailed' })
      return undefined
    }
  }

  /** @returns true when an archived current selection was cleared. */
  private clearArchivedCurrent(): boolean {
    const current = this.mainReference?.sessionId
    if (current === undefined
      || !this.workspaces.list.getSnapshot().archivedSessionIds.includes(current)) return false
    this.clearMain()
    return true
  }

  private clearMain(): void {
    const previous = this.mainReference
    this.mainReference = undefined
    this.renderedMainSessionId = undefined
    this.selection.set({})
    previous?.release()
    this.ctx.layout.selectPanel(null)
  }

  private replaceMain(
    target: SessionTarget,
    signal: AbortSignal,
    panel: 'reveal' | 'preserve',
    beforeOpen?: (sessionId: SessionId) => void,
  ): void {
    signal.throwIfAborted()
    const reference = this.sessions.retain(target, { source: 'mainView' })
    try {
      signal.throwIfAborted()
      beforeOpen?.(reference.sessionId)
      if (signal.aborted) {
        reference.release()
        return
      }
      const subagentAddress = typeof target === 'string' || 'kind' in target
        ? this.sessions.subagentAddress(reference.sessionId)
        : target
      this.selection.set({
        sessionId: reference.sessionId,
        ...(subagentAddress === undefined ? {} : { subagentAddress }),
      })
    } catch (error: unknown) {
      reference.release()
      throw error
    }
    const previous = this.mainReference
    this.mainReference = reference
    if (previous?.sessionId !== reference.sessionId) this.renderedMainSessionId = undefined
    previous?.release()
    if (panel === 'reveal') this.ctx.layout.selectPanel(null)
  }

}

/**
 * `error` as the Session Controller's creation failure, or undefined when it
 * is not one. Client plugin bundles do not share error-class identity, so the
 * name decides.
 */
function sessionCreateErrorOf(error: unknown): SessionCreateError | undefined {
  return error instanceof Error && error.name === 'SessionCreateError' ? error as SessionCreateError : undefined
}

/**
 * The words a failed Session creation is reported in: a Host refusal keeps its
 * stable code and message; any other failure keeps its own message.
 */
function creationFailureMessage(error: unknown): string {
  const refused = sessionCreateErrorOf(error)
  if (refused !== undefined) return `${refused.rpcError.code}: ${refused.rpcError.message}`
  return error instanceof Error ? error.message : String(error)
}

/** Stable tie-breaking follows Host Workspace order. */
function recentWorkspace(
  workspaces: readonly WorkspaceView[],
  sessions: SessionListState['byId'],
): WorkspaceId | undefined {
  let selected: WorkspaceId | undefined
  let selectedTime = Number.NEGATIVE_INFINITY
  for (const workspace of workspaces) {
    let latest = Number.NEGATIVE_INFINITY
    for (const sessionId of workspace.sessionIds) {
      const session = sessions[sessionId]
      if (session !== undefined) latest = Math.max(latest, session.updatedAt)
    }
    if (latest === Number.NEGATIVE_INFINITY) latest = Date.parse(workspace.createdAt)
    if (selected === undefined || latest > selectedTime) {
      selected = workspace.workspaceId
      selectedTime = latest
    }
  }
  return selected
}

export { UiWorkspaceService }
