/** Browser runtime services for slots, sessions, workspaces, and connection-stream delivery. */
import type { Context } from '@deepseek-ai/cordis'
import type { ConnectionHandle, SessionId } from '@deepseek-ai/dsh-api-remotes/client'
// Type-only: the ctx.remote merge. Deliberately the gateway's Client half rather
// than api-remotes': that face imports a Host-tsdown-generated artifact, and this
// project sits in the Host build graph.
import type {} from '@deepseek-ai/dsh-api-remotes/client'
import type { TypertContext } from '@deepseek-ai/dsh-typert-protocol'
import type { MaybeSnapshotSelectorHook, SnapshotSelectorHook } from '@deepseek-ai/dsh-client-ui-slots'
import { SlotRegistry } from './slots.ts'
import { SessionRuntime } from './sessions/service.ts'
import type { SessionListState } from './sessions/service.ts'
import { WorkspaceRuntime } from './workspaces/service.ts'
import type { ConversationSnapshot } from './sessions/conversation.ts'
import type { UseProjection } from './sessions/projection-store.ts'
import { ConversationEventRegistry } from './conversation/event-registry.ts'
import { ConversationViewRegistry } from './conversation/view-registry.ts'
import {
  DSH_EMBEDDED_REBOUND_MESSAGE,
  dshEmbedded,
  dshEmbeddedChatTitleMessage,
  dshEmbeddedTargetMessage,
  dshInjectedSessionId,
  setDshEmbeddedChatTitle,
  setDshEmbeddedTarget,
} from './embed.ts'

export { isAppendSurfaceEvent, isReplacementSurfaceEvent } from '@deepseek-ai/dsh-session/surface'

export { SlotRegistry } from './slots.ts'
export { ConversationEventRegistry } from './conversation/event-registry.ts'
export { ConversationViewRegistry } from './conversation/view-registry.ts'
export { ConversationNodeAssembler } from './sessions/conversation-assembler.ts'
export { ConversationLocationIndex } from './sessions/conversation-location-index.ts'
export { conversationContextKey } from './contract/conversation.ts'
export type {
  ChatConversationViewNode, ConversationContextReader, ConversationEventInput,
  ConversationLocationData, ConversationLocationDataScope, ConversationLocationDataStore,
  ConversationStepDataMap,
  ConversationLocation, ConversationMatch, ConversationMatchResult,
  ConversationNodeContext, ConversationNodeDefinition, ConversationPreviousContext,
  ConversationPublication, ConversationTimelineSnapshot, ConversationTurnDataMap, ConversationViewBuilder,
  ConversationViewDefinition, ConversationViewNode, ConversationViewSnapshotMap,
  ConversationViewSnapshotStore, StepLocation, TurnLocation,
} from './contract/conversation.ts'
export type { ConversationRuntime } from './sessions/conversation-assembler.ts'
export type { RootOwnerProps } from './slots.ts'
export { SessionCreateError, SessionRuntime, scopeOf, workspaceTitleOf } from './sessions/service.ts'
export { indexSubagentDescendants } from './sessions/subagent-lineage.ts'
export type { SubagentDescendantSummary } from './sessions/subagent-lineage.ts'
// The provide channel is shared with the client test runtime (one
// materialization/projection implementation; no test-side mirror to drift).
export { SessionProvideChannel } from './sessions/provide.ts'
export type { SessionProvideChannelHost } from './sessions/provide.ts'
export { createScope } from './agents/scope.ts'
export type { AgentScopeHandle } from './agents/scope.ts'
export { DirectoryBrowseError, WorkspaceCreateError, WorkspaceFileError, WorkspaceRuntime } from './workspaces/service.ts'
export { abbreviateHomePath, resolveWorkspacePath } from './workspaces/path.ts'
// Contract only: the scope implementation and its Host transport belong to
// dsh-client-ui-settings (see that package's settings-scope.ts).
export type {
  SettingsScope, SettingsScopeSnapshot, SettingsScopeSpec,
} from './contract/settings-scope.ts'
export type { Session } from './sessions/session.ts'
export type { ISession, ProjectionsFace, SessionFace } from './contract/session.ts'
export type { AgentContext, ISessions } from './contract/sessions.ts'
export type { IWorkspaces } from './contract/workspaces.ts'
export type {
  SessionBinding, SessionListState, SessionProvideContribution, SessionProvideDescriptor, SessionSummary,
} from './sessions/service.ts'
export type { SessionListPhase, SessionSearchResultItem, SubagentCatalogSnapshot } from './sessions/manager.ts'
export type { SubagentAddress, JobView } from '@deepseek-ai/dsh-client-connection/client'
export type { WorkspaceListPhase } from './workspaces/manager.ts'
export type { WorkspaceListState } from './workspaces/service.ts'
export type {
  DirectoryEntry, DirectoryListing, WorkspaceFileView, WorkspaceId, WorkspaceView,
} from '@deepseek-ai/dsh-client-connection/client'
// Runtime owns the snapshot store; ui-renderer only binds it to React.
export { createSnapshotStore, defineStore, shallowEqual } from './contract/store.ts'
export {
  DSH_EMBEDDED_CHAT_TITLE_EVENT,
  dshEmbedded,
  dshEmbeddedChatTitle,
  dshInjectedSessionId,
  dshReadOnly,
  dshStorageKey,
  dshStorageNamespace,
} from './embed.ts'
export type {
  EngineStoreHandle, EngineStoreInstance, ObservableSnapshot, SnapshotStore,
} from './contract/store.ts'
export type {
  AssistantBlock, AssistantMessageNode, AssistantProvenanceView, AssistantRequestConfig,
  AssistantTiming, ChatLocationNodeIndex, ChatNodeStore, ChatSnapshot,
  CommandNode, CompactionSummaryNode, ComposerPhase,
  ContextMessageNode, ConversationNode, ConversationSnapshot, ModelRetryNode, QueuedMessage,
  LegacyConversationSlice, PartialAssistant, RunningToolCall,
  SteeringMessageNode, TodoItem, ToolCallBlock, ToolResultNode, TurnErrorNode, TurnMaxTokensNode,
  UnknownSurfaceNode, UserMessageNode,
} from './sessions/conversation.ts'
export {
  EMPTY_CHAT_SNAPSHOT, EMPTY_CONVERSATION_VIEWS, toAssistantBlock, toAssistantBlocks,
} from './sessions/conversation.ts'
export { emptyAssistantBlock } from './sessions/partial.ts'
export { isTokenDelta } from './sessions/assistant-timing.ts'
export { contextForm, contextProvenance, isTimeContextSource, sessionRecallLabels } from './sessions/context-provenance.ts'
export { displayFailureMessage } from './sessions/failure-display.ts'
export type {
  ConversationContext, ConversationContextOriginKind,
} from './sessions/conversation-context.ts'
export type {
  ContextProvenanceView, ContextRole, KnownContextForm,
} from './sessions/context-provenance.ts'
export type {
  ConversationPromptSnapshot, RequestInspectionSnapshot, RequestPromptChange, RequestView,
} from './sessions/request-inspection.ts'
export { PendingWait } from './sessions/pending.ts'
export type {
  PendingInteraction, PendingInteractionStatus, PendingKind, PendingPayloads,
} from './sessions/pending.ts'
// Projection value store (push model; see the session-projection subsystem
// page, docs/subsystems/session-projection.md): host-computed
// whole values per key; domains ship projection support with zero client code.
export type {
  ProjectionsBaseline, ProjectionValueStore, SessionProjectionMap, UseProjection,
} from './sessions/projection-store.ts'
export type { SessionId } from '@deepseek-ai/dsh-client-connection/client'

/** Client-side Cordis context after declaration merging. */
export type ClientContext = Context

declare module '@deepseek-ai/dsh-typert-protocol' {
  interface TypertContextMap {
    /** Client Agent scope identity; the agent and session share one wire id. */
    agent: TypertContext<SessionId>
  }
}

/** The conversation-snapshot selector hook supplied to session-scoped UI entries. */
export type UseConversationSession = SnapshotSelectorHook<ConversationSnapshot>

declare module '@deepseek-ai/dsh-client-ui-slots' {
  /**
   * Session standard kit, real members (ui-slots declares the empty seat;
   * the runtime — where the subjects live — merges the concrete types):
   * every session-scope slot component receives these from the framework.
   */
  interface SessionStandardProps {
    useSession: SnapshotSelectorHook<ConversationSnapshot>
    /** The framework-resolved session id (owners never pass it). */
    sessionId: SessionId
    /** The fifth framework hook seat: key-addressed projection reader (undefined = capability absent). */
    useProjection: UseProjection
  }
  /** Standard kit for slots that remain mounted while current session changes. */
  interface SessionMaybeStandardProps {
    useSession: MaybeSnapshotSelectorHook<ConversationSnapshot>
    /** Current session id; absent in the no-session state. */
    sessionId: SessionId | undefined
    /** Key-addressed projection reader; every key reads absent while no session is current. */
    useProjection: UseProjection
  }
  /** Props injected into every global slot component. */
  interface GlobalStandardProps {
    useSessions: SnapshotSelectorHook<SessionListState>
    /** Selector hook over real Workspaces and their independent baseline lifecycle. */
    useWorkspaces: SnapshotSelectorHook<import('./workspaces/service.ts').WorkspaceListState>
  }
}

declare module '@deepseek-ai/cordis' {
  interface Events {
    /**
     * A slot's definition or registration set changed.
     * @mode emit
     * @param key - the mutated SlotMap key.
     */
    'slots/changed'(key: string): void
    /**
     * A connection generation was (re-)established. Wire-derived caches must
     * treat their state as stale and repull (commands directory; the queue
     * mirrors reset themselves through the session resync path).
     * @mode emit
     */
    'connection/reset'(): void
    /**
     * Retarget the resident WangH embed after its empty conversation changes
     * workspace. Await completion before publishing the new binding or
     * closing its picker; the existing scoped transport stays connected.
     * @mode serial
     * @param sessionId - Host-selected DSH session for the workspace.
     * @param workspaceRoot - filesystem root bound to that session.
     * @param blank - whether the host still owns an unmaterialized draft.
     */
    'runtime/rebind-embedded-target'(sessionId: SessionId, workspaceRoot: string, blank?: boolean): Promise<void> | void
  }
  interface Context {
    slots: import('./slots.ts').SlotRegistry
    /** Event-to-business-Context Definition registry. */
    conversationEvents: import('./conversation/event-registry.ts').ConversationEventRegistry
    /** Per-target Conversation snapshot builder registry. */
    conversationViews: import('./conversation/view-registry.ts').ConversationViewRegistry
    /** The outward face only; the concrete service stays inside the runtime. */
    sessions: import('./contract/sessions.ts').ISessions
    /** The outward face only; the concrete service stays inside the runtime. */
    workspaces: import('./contract/workspaces.ts').IWorkspaces
  }
}

/** Required services: the wire handle and Client Typert registry. */
export const inject = ['connection', 'typert', 'remote', 'remote.commands']

type StreamReadiness =
  | { kind: 'ready' }
  | { kind: 'superseded' }
  | { kind: 'failed'; error: unknown }

function createStreamReadiness(): {
  promise: Promise<StreamReadiness>
  settle: (outcome: StreamReadiness) => void
} {
  let settle!: (outcome: StreamReadiness) => void
  const promise = new Promise<StreamReadiness>((resolve) => { settle = resolve })
  return { promise, settle }
}

/** Mounts the browser runtime services and connection stream.
 * @param ctx - Client Cordis context.
 */
export function apply(ctx: Context): void {
  ctx.plugin(SlotRegistry)
  const conversation = {
    events: new ConversationEventRegistry(ctx),
    views: new ConversationViewRegistry(ctx),
  }
  const connection = ctx.get('connection') as ConnectionHandle
  const sessions = new SessionRuntime(ctx, connection.api, ctx.remote, conversation)
  ctx.typert.contexts.registerClient('agent', {
    identity: candidate => sessions.scopeOf(candidate),
  })
  const workspaces = new WorkspaceRuntime(ctx, connection.api, sessions)
  ctx.effect(
    () => workspaces.startInitialSelection(),
    'runtime: initial Workspace selection',
  )
  let embeddedRebindGeneration = 0
  let streamTargetGeneration = 0
  let streamEpoch = 0
  let streamReadiness = createStreamReadiness()
  let streamReadinessPending = true
  let embeddedRetargetPending = false
  const replaceStreamTarget = (): void => {
    if (streamReadinessPending) streamReadiness.settle({ kind: 'superseded' })
    streamTargetGeneration += 1
    streamEpoch += 1
    streamReadiness = createStreamReadiness()
    streamReadinessPending = true
    embeddedRetargetPending = true
  }
  const settleStream = (
    targetGeneration: number,
    epoch: number,
    readiness: typeof streamReadiness,
    outcome: StreamReadiness,
  ): void => {
    if (targetGeneration !== streamTargetGeneration || epoch !== streamEpoch
      || readiness !== streamReadiness || !streamReadinessPending) return
    streamReadinessPending = false
    readiness.settle(outcome)
    if (typeof window !== 'undefined' && dshEmbedded() && window.parent !== window
      && outcome.kind !== 'superseded') {
      window.parent.postMessage({
        type: 'wangh:dsh:runtime-state',
        sessionId: dshInjectedSessionId(),
        ready: outcome.kind === 'ready',
        ...(outcome.kind === 'failed'
          ? { error: outcome.error instanceof Error ? outcome.error.message : String(outcome.error) }
          : {}),
      }, window.location.origin)
    }
  }
  const loop = connection.start({
    onMuxEnvelope: (envelope) => {
      sessions.handleMuxEnvelope(envelope)
    },
    onHostEnvelope: (envelope) => {
      sessions.handleHostEnvelope(envelope)
      workspaces.handleHostEnvelope(envelope)
      // Forwarded-event bridge: the session layer ignores registry frames (no
      // session routing). This plugin owns the frame sink, so it hands the
      // decoded frame straight to the Remote service, which fans it out to
      // `ctx.remote.$on` subscribers; no consumer reads a frame.
      const frame = envelope.payload
      if (frame.type === 'host/remote-event') ctx.remote.$dispatch(frame.event, frame.args)
    },
    onConnected: () => {
      const targetGeneration = streamTargetGeneration
      const epoch = streamEpoch
      const readiness = streamReadiness
      const retarget = embeddedRetargetPending
      embeddedRetargetPending = false
      let activation: Promise<void>
      try {
        activation = sessions.handleConnected(retarget)
      } catch (error) {
        settleStream(targetGeneration, epoch, readiness, { kind: 'failed', error })
        return
      }
      if (!retarget) {
        workspaces.handleConnected()
        ctx.emit('connection/reset')
      }
      void activation.then(
        () => { settleStream(targetGeneration, epoch, readiness, { kind: 'ready' }) },
        (error: unknown) => {
          settleStream(targetGeneration, epoch, readiness, { kind: 'failed', error })
        },
      )
    },
    onStateChange: (state) => {
      // Generation death fires before any next-generation frame can arrive
      // (reconnect replays flow from stream open, ahead of onConnected):
      // the only safe moment to drop generation-scoped interaction state.
      if (state === 'reconnecting') {
        streamEpoch += 1
        if (!streamReadinessPending) {
          streamReadiness = createStreamReadiness()
          streamReadinessPending = true
        }
        sessions.handleDisconnected()
      }
    },
  }, dshEmbedded() ? { streamOpenTimeoutMs: 250 } : undefined)
  ctx.on('runtime/rebind-embedded-target', async (sessionId, workspaceRoot, blank) => {
    sessions.rebindEmbeddedTarget(sessionId, workspaceRoot, blank)
    await sessions.activateEmbeddedTarget(blank !== true)
  })
  if (typeof window !== 'undefined' && dshEmbedded() && window.parent !== window) {
    const rebind = (event: MessageEvent): void => {
      const hostTitle = dshEmbeddedChatTitleMessage(event, window.parent, window.location.origin)
      if (hostTitle !== null) {
        setDshEmbeddedChatTitle(hostTitle.title)
        return
      }
      const target = dshEmbeddedTargetMessage(event, window.parent, window.location.origin)
      if (target === null) return
      const requestGeneration = ++embeddedRebindGeneration
      const transportChanged = setDshEmbeddedTarget(target)
      sessions.rebindEmbeddedTarget(target.sessionId, target.workspaceRoot, target.blank)
      window.dispatchEvent(new CustomEvent('wangh:workspace-bound', { detail: target.workspace }))
      if (transportChanged) {
        replaceStreamTarget()
        loop.reconnect()
      }
      const targetGeneration = streamTargetGeneration
      const readiness = streamReadiness
      const waitForStream = transportChanged || streamReadinessPending
      void (waitForStream
        ? readiness.promise.then((outcome) => {
          if (outcome.kind === 'failed') throw outcome.error
          return outcome.kind === 'ready'
        })
        : sessions.activateEmbeddedTarget(!target.blank).then(() => true)
      ).then((ready) => {
        if (!ready || requestGeneration !== embeddedRebindGeneration
          || targetGeneration !== streamTargetGeneration) return
        window.parent.postMessage({
          type: DSH_EMBEDDED_REBOUND_MESSAGE,
          requestId: target.requestId,
          sessionId: target.sessionId,
          workspaceRoot: target.workspaceRoot,
        }, event.origin)
      }).catch((error: unknown) => {
        if (requestGeneration !== embeddedRebindGeneration
          || targetGeneration !== streamTargetGeneration) return
        window.parent.postMessage({
          type: DSH_EMBEDDED_REBOUND_MESSAGE,
          requestId: target.requestId,
          sessionId: target.sessionId,
          workspaceRoot: target.workspaceRoot,
          error: error instanceof Error ? error.message : String(error),
        }, event.origin)
      })
    }
    window.addEventListener('message', rebind)
    ctx.effect(() => () => { window.removeEventListener('message', rebind) }, 'runtime: embedded chat rebind')
  }
  ctx.effect(() => () => {
    if (streamReadinessPending) streamReadiness.settle({ kind: 'superseded' })
    loop.stop()
  }, 'runtime: connection stream loop')
}
