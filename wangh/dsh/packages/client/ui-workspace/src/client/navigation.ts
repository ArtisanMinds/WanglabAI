/** Workspace archive and directory UI capability. */

import { Service, type Context } from '@deepseek-ai/cordis'
import {
  dshEmbedded, dshReadOnly, dshInjectedSessionId, dshInjectedWorkspaceRoot, dshInjectedSessionBlank,
  dshEmbeddedTargetMessage, dshEmbeddedChatTitleMessage, dshEmbeddedModelDirectoryScope, setDshEmbeddedChatTitle,
  setDshEmbeddedTarget, DSH_EMBEDDED_REBOUND_MESSAGE,
} from '@deepseek-ai/dsh-client-connection/embed'
import type { ConnectionHandle } from '@deepseek-ai/dsh-client-connection/client'
import type { AccessEffect, RemoteEndpoint } from '@deepseek-ai/dsh-api-remote-access/client'
import type { ClientRemote, DirectoryListing, RemoteFailure } from '@deepseek-ai/dsh-api-remotes/client'
import type {
  ISessions,
  SessionCreateError,
  SessionBinding,
  SessionReference,
  SessionTarget,
  SessionListState,
} from '@deepseek-ai/dsh-api-session-controller/client'
// Type-only: pulls the `agentPreset` Session projection value into this program.
import type {} from '@deepseek-ai/dsh-agent-preset-registry/types'
import { createSnapshotStore, type ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import type {} from '@deepseek-ai/dsh-client-ui-session-status/client'
import type { SubagentAddress } from '@deepseek-ai/dsh-subagent/client'
import type {
  IWorkspaces, WorkspaceId, WorkspaceSnapshot, WorkspaceView,
} from '@deepseek-ai/dsh-api-workspace-controller/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type { DraftInitializationOptions } from '@deepseek-ai/dsh-client-ui-conversation/client'
import type { RowToast } from './contract/slots.ts'
import { pinOrderAccounts, pinOrderSource } from './pin-order.ts'
import { RecentSessionViews } from './recent-views.ts'
import type { WorkspaceViewStoreActions } from './stores.ts'

interface MainSelection {
  readonly sessionId?: SessionId
  readonly subagentAddress?: SubagentAddress
}

/** Content preparation and Agent preset for the Session a Workspace flow opens. */
export interface StartSessionOptions extends DraftInitializationOptions {
  /** Agent preset the Session runs; the Host default when omitted. */
  readonly agentPreset?: string
}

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
   * @param options - choices for the Session the connection creates or reuses.
   * @returns completion; a superseded request may create a Session but does not open it.
   * @throws on failure; a refused creation is also shown through the Workspace
   * notice unless a later navigation or disposal superseded the request.
   */
  openWorkspace(
    workspaceId: WorkspaceId,
    beforeOpen?: (sessionId: SessionId) => void,
    options?: Pick<StartSessionOptions, 'agentPreset'>,
  ): Promise<void>
  /**
   * Fork a Session without changing the current selection.
   * @param sessionId - source Session.
   * @param onCreated - observer before the optional child-title update.
   * @param options - optional migration permission (omission keeps the Host default) and inclusive event cut.
   * @returns the child SessionId after creation and inherited-title increment.
   */
  forkSession(
    sessionId: SessionId,
    onCreated?: (childId: SessionId) => void,
    options?: Pick<Parameters<ISessions['fork']>[0], 'allowMigration' | 'atSeq'>,
  ): Promise<SessionId>
  /**
   * Resolve the Session for a new conversation in a Workspace: navigation names the first reusable
   * blank member — listed in the Workspace, not archived, and listing no preset or the requested one —
   * and the Host reuses it under the requested preset or its default, creating another Session when it
   * reuses none. Concurrent calls for the same Workspace and preset share one attempt.
   * @param workspaceId - target Workspace.
   * @param options - choices for the created or reused Session.
   * @returns a Session already addressable through the Session Controller.
   */
  connectWorkspace(workspaceId: WorkspaceId, options?: Pick<StartSessionOptions, 'agentPreset'>): Promise<SessionId>
  /**
   * Open the Workspace blank `connectWorkspace` resolves, so New Session returns to that blank's
   * unsent draft. A creation the Host refuses is shown through the Workspace notice and leaves the
   * selection as it was.
   * @param workspaceId - explicit target; absent inherits the current or most recent Workspace.
   * @param options - initial content, the blank's preset, and `whenDraftExists`, which decides
   * whether existing text or attachments are kept, replaced, or followed by the prompt.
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
   * Archive every unarchived Session of one Workspace and clear the current
   * selection when it is among them. Archives nothing while any of them runs.
   * @param workspaceId - Workspace whose Sessions are archived.
   * @returns the Sessions this call archived, in Workspace order.
   */
  archiveAllSessions(workspaceId: WorkspaceId): Promise<readonly SessionId[]>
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
  /**
   * Keep `callback`'s effects installed while the current Peer may call
   * `action` on one Workspace resource, with the semantics of
   * `ctx.remoteAccess.whenAccess`: `useWorkspaceAccess` answers the same
   * question during render.
   * @param workspaceId - the Workspace resource the guarded effects depend on.
   * @param action - endpoint action the guarded effects depend on.
   * @param callback - creates one disposer or an iterable of disposers.
   * @returns idempotent disposer owned by the caller's Cordis fiber.
   */
  whenAccess(workspaceId: WorkspaceId, action: RemoteEndpoint, callback: () => AccessEffect): () => void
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
  /** The latest in-flight connection per Workspace; a request joins it only when both name the same preset. */
  private readonly connecting = new Map<WorkspaceId, {
    readonly agentPreset: string | undefined
    readonly attempt: Promise<SessionId>
  }>()
  private readonly lifetime = new AbortController()
  private readonly selection = createSnapshotStore<MainSelection>(
    {}, { persist: { name: 'dsh.sessions.current' } },
  )
  private mainReference: SessionReference | undefined
  private renderedMainSessionId: SessionId | undefined
  private embeddedMainRendered: ((sessionId: SessionId) => void) | undefined
  private readonly recentViews: RecentSessionViews
  private restorationNavigation: AbortSignal | undefined

  /**
   * @param ctx - Client root Context.
   * @param directoryPicker - the directory-picking Remote namespace.
   * @param workspaces - pure Workspace Controller.
   * @param sessions - pure Session Controller.
   * @param view - the browser's viewing-store write set (one instance shared with its registration).
   * @param notify - show one notice through the Workspace notice channel.
   * @param recentViewLimit - Host-synced count of recently viewed Sessions needing no attention kept
   * besides the main-view Session; absent until a value arrives, and followed while it changes.
   */
  constructor(
    ctx: Context,
    private readonly directoryPicker: ClientRemote['directoryPicker'],
    private readonly workspaces: IWorkspaces,
    private readonly sessions: ISessions,
    private readonly view: Pick<WorkspaceViewStoreActions, 'pinSessionOrder' | 'placeForkOrder'>,
    private readonly notify: (toast: RowToast) => void,
    recentViewLimit: ObservableSnapshot<number | undefined>,
  ) {
    super(ctx, 'uiWorkspace')
    this.recentViews = new RecentSessionViews(sessions, workspaces, ctx.uiSession.sessionStatus, recentViewLimit)
    ctx.effect(() => {
      const stop = dshEmbedded() ? this.watchEmbeddedNavigation() : this.watchNavigation()
      const stopRecentViews = this.recentViews.start()
      return () => {
        stop()
        this.lifetime.abort()
        const reference = this.mainReference
        this.mainReference = undefined
        reference?.release()
        stopRecentViews()
      }
    }, 'ui-workspace: Workspace navigation policy')
  }

  mainRendered(sessionId: SessionId): void {
    if (this.mainReference?.sessionId !== sessionId) return
    this.renderedMainSessionId = sessionId
    this.embeddedMainRendered?.(sessionId)
  }

  connectWorkspace(workspaceId: WorkspaceId, options: Pick<StartSessionOptions, 'agentPreset'> = {}): Promise<SessionId> {
    return this.connectBlank(workspaceId, options)
  }

  /**
   * @param reuse - preset for the reused or created blank.
   */
  private async connectBlank(
    workspaceId: WorkspaceId,
    reuse: Pick<StartSessionOptions, 'agentPreset'>,
  ): Promise<SessionId> {
    const workspace = this.workspaces.list.getSnapshot().items
      .find(item => item.workspaceId === workspaceId)
    if (workspace === undefined) {
      throw new Error(`uiWorkspace.connectWorkspace: unknown workspace ${workspaceId}`)
    }
    const inflight = this.connecting.get(workspaceId)
    if (inflight !== undefined && inflight.agentPreset === reuse.agentPreset) return inflight.attempt

    const attempt = this.createInWorkspace(workspace, reuse).finally(() => {
      if (this.connecting.get(workspaceId)?.attempt === attempt) this.connecting.delete(workspaceId)
    })
    this.connecting.set(workspaceId, { agentPreset: reuse.agentPreset, attempt })
    return attempt
  }

  /** Name the first reusable member blank; a requested preset also skips blanks listing another preset. */
  private createInWorkspace(workspace: WorkspaceView, options: Pick<StartSessionOptions, 'agentPreset'>): Promise<SessionId> {
    const archived = this.workspaces.list.getSnapshot().archivedSessionIds
    const sessions = this.sessions.list.getSnapshot()
    const blank = sessions.ids.find((id) => {
      const summary = sessions.byId[id]
      const listed = summary?.projectionValues?.agentPreset
      return summary !== undefined && summary.blank && summary.cwd === workspace.path
        && workspace.sessionIds.includes(id) && !archived.includes(id)
        && (options.agentPreset === undefined || typeof listed !== 'string' || listed === options.agentPreset)
    })
    return this.createNamed({
      workspaceId: workspace.workspaceId,
      ...(blank === undefined ? {} : { sessionId: blank }),
      ...(options.agentPreset === undefined ? {} : { agentPreset: options.agentPreset }),
    })
  }

  /**
   * Create through the Host. A named blank the Host declined may still read as
   * blank from stale cached list metadata, which hides it from the Session tree;
   * its projections are reloaded so the row reflects its log.
   */
  private async createNamed(request: {
    readonly workspaceId: WorkspaceId
    readonly sessionId?: SessionId
    readonly agentPreset?: string
  }): Promise<SessionId> {
    const sessionId = await this.sessions.create(request)
    const named = request.sessionId
    if (named !== undefined && named !== sessionId) {
      void this.sessions.refreshProjections(named).catch((reason: unknown) => {
        console.warn('declined blank Session projection reload failed:', reason)
      })
    }
    return sessionId
  }

  /**
   * Reopen a saved blank Session under the preset its log recorded, or under
   * the Host default once that preset no longer activates. Listed values are
   * cached hints that can lag the log after an unclean Host exit, so the
   * Session's projections are reloaded before the preset is read; a Session
   * that still awaits a format migration reloads only those cached hints.
   */
  private async restoreBlank(workspaceId: WorkspaceId, sessionId: SessionId): Promise<SessionId> {
    await this.sessions.refreshProjections(sessionId)
    const recorded = this.sessions.list.getSnapshot().byId[sessionId]?.projectionValues?.agentPreset
    const request = { workspaceId, sessionId }
    if (typeof recorded !== 'string') return this.createNamed(request)
    try {
      return await this.createNamed({ ...request, agentPreset: recorded })
    } catch (error: unknown) {
      const code = sessionCreateErrorOf(error)?.rpcError.code
      if (code !== 'agent-preset/not-found' && code !== 'agent-preset/invalid') throw error
      return this.createNamed(request)
    }
  }

  openSession(target: SessionTarget): void {
    this.replaceMain(target, this.lifetime.signal, 'reveal')
  }

  openWorkspace(
    workspaceId: WorkspaceId,
    beforeOpen?: (sessionId: SessionId) => void,
    options: Pick<StartSessionOptions, 'agentPreset'> = {},
  ): Promise<void> {
    return this.openWorkspaceSession(workspaceId, beforeOpen, options)
  }

  private async openWorkspaceSession(
    workspaceId: WorkspaceId,
    beforeOpen: ((sessionId: SessionId) => void) | undefined,
    reuse: Pick<StartSessionOptions, 'agentPreset'>,
  ): Promise<void> {
    const navigation = AbortSignal.any([this.ctx.layout.beginNavigation(), this.lifetime.signal])
    let sessionId: SessionId
    try {
      sessionId = await this.connectBlank(workspaceId, reuse)
    } catch (error: unknown) {
      // Reported here, not in connectWorkspace: startup restoration calls that
      // directly and stays console-only.
      if (!navigation.aborted) this.notify({ kind: 'createFailed', message: creationFailureMessage(error) })
      throw error
    }
    if (navigation.aborted) return
    this.replaceMain(sessionId, navigation, 'reveal', beforeOpen)
  }

  async forkSession(
    sessionId: SessionId,
    onCreated?: (childId: SessionId) => void,
    options?: Pick<Parameters<ISessions['fork']>[0], 'allowMigration' | 'atSeq'>,
  ): Promise<SessionId> {
    return this.sessions.fork({
      sessionId,
      increaseTitle: true,
      onCreated: (childId) => {
        onCreated?.(childId)
        this.placeFork(childId, sessionId)
      },
      ...options?.allowMigration === undefined ? {} : { allowMigration: options.allowMigration },
      ...options?.atSeq === undefined ? {} : { atSeq: options.atSeq },
    })
  }

  /**
   * Save a Manual fork child directly above its source in each order that lists the source:
   * the source's group or Ungrouped, and the flat list. An order that already saves the child keeps
   * its position. Owner disposal or a pending Workspace list suppresses the write.
   */
  private placeFork(childId: SessionId, sourceId: SessionId): void {
    const { items, pinnedSessionIds, archivedSessionIds, phase } = this.workspaces.list.getSnapshot()
    if (this.lifetime.signal.aborted || phase !== 'ready') return
    this.view.placeForkOrder(
      childId,
      sourceId,
      pinOrderAccounts(items, sourceId),
      pinOrderSource(items, this.sessions.list.getSnapshot(), { pinnedSessionIds, archivedSessionIds }),
    )
  }

  startSession(workspaceId?: WorkspaceId, options?: StartSessionOptions): void {
    const { agentPreset, ...draft } = options ?? {}
    const draftOptions = options === undefined ? undefined : draft
    const initializeDraft = draftOptions !== undefined && (draftOptions.prompt !== undefined
      || (draftOptions.whenDraftExists ?? (draftOptions.clearPreviousDraft === true ? 'replace' : 'keep')) === 'replace')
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
    const opening = this.openWorkspace(target, initializeDraft ? (id) => {
      const binding = this.sessions.binding(id)
      if (binding === undefined) this.draftPreparationFailed()
      this.prepareDraft(binding, draftOptions)
    } : undefined, agentPreset === undefined ? {} : { agentPreset })
    void opening.catch(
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

  async archiveAllSessions(workspaceId: WorkspaceId): Promise<readonly SessionId[]> {
    const archived = await this.workspaces.archiveAllSessions(workspaceId)
    const current = this.mainReference?.sessionId
    if (current !== undefined && archived.includes(current)) this.clearMain()
    return archived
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

  /** Restore the resident view after carrier loss and report readiness for the Host's root. */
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
      keepsSubagent: boolean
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
      const subagent = loadedId === id ? this.selection.getSnapshot().subagentAddress : undefined
      const viewId = subagent?.childSessionId ?? id
      const current = { generation, connected: Promise.withResolvers<void>(), id, cwd, ready: false,
        rendered: this.mainReference?.sessionId === viewId && this.renderedMainSessionId === viewId,
        keepsSubagent: subagent !== undefined }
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
        // Reacquire the current child's opening wait without changing the selected view.
        using child = subagent === undefined ? undefined
          : this.sessions.retain(subagent, { source: 'workspaceOperation', signal })
        // The embedding Host already supplies an owned ordinary address.
        // Its follow validates existence without waiting for the catalog RPC.
        if (draft === undefined && child === undefined) this.openSession({ kind: 'session', sessionId: id })
        const reference = draft ?? child ?? this.mainReference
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
      const previousAccount = dshEmbeddedModelDirectoryScope()?.cacheKey
      const nextAccount = target.modelDirectory?.cacheKey
      const accountChanged = previousAccount !== undefined && nextAccount !== undefined && previousAccount !== nextAccount
      const previousWorkspace = (globalThis as { __WANGH_WORKSPACE__?: unknown }).__WANGH_WORKSPACE__
      const previousSessionId = dshInjectedSessionId()
      const sameChatReplacement = !accountChanged && typeof previousWorkspace === 'object' && previousWorkspace !== null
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
      const changed = setDshEmbeddedTarget(target) || accountChanged
      if (changed || connection.generation.getSnapshot() === undefined) retargeting = true
      window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: target.workspace }))
      if (changed) {
        navigation.abort()
        activation = undefined
        // An edited turn keeps the replaced Session on screen; any other retarget
        // clears it so a different Conversation is never shown under the new target.
        setReplacing(editReplacement ? target.sessionId : undefined)
        if (!editReplacement) this.clearMain()
        // Retained history must not follow through a different chat's scoped carrier.
        this.recentViews.clear()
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
      if (current === undefined || current.rendered || (current.id !== id && !current.keepsSubagent)
        || this.mainReference?.sessionId !== id || current.generation === undefined
        || navigation.signal.aborted || this.lifetime.signal.aborted
        || connection.generation.getSnapshot() !== current.generation) return
      current.rendered = true
      if (current.ready) acknowledge(current.id, current.cwd)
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

  whenAccess(workspaceId: WorkspaceId, action: RemoteEndpoint, callback: () => AccessEffect): () => void {
    // `ctx.get` traces the service to the caller's Context, which then owns the controller.
    const access = this.ctx.get('remoteAccess')
    /* v8 ignore next -- this plugin injects remoteAccess, so the service is active while uiWorkspace is reachable. */
    if (access === undefined) throw new Error('ui-workspace: whenAccess requires the remoteAccess service')
    return access.whenResourceAccess('workspace', workspaceId, action, callback)
  }

  private watchNavigation(): () => void {
    let initial: 'waiting' | 'connecting' | 'done' = 'waiting'
    const reconcile = (): void => {
      if (this.lifetime.signal.aborted) return
      if (this.clearArchivedCurrent()) return
      if (initial !== 'waiting' || this.restorationNavigation?.aborted === true) return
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
    this.restorationNavigation = navigation
    let sessionId: SessionId | undefined
    if (summary !== undefined && workspace !== undefined && summary.cwd === workspace.path
      && !workspaces.archivedSessionIds.includes(summary.id)) {
      sessionId = await this.restoreBlank(workspace.workspaceId, summary.id)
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
    this.recentViews.show(undefined)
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
    const reference = this.sessions.retain(target, { source: 'mainView', facets: { conversation: true } })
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
    // Both main references are held here, so the previous Session moves to the recent views without a gap.
    this.recentViews.show(reference.sessionId)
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
