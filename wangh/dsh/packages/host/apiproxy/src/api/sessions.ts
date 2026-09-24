/**
 * sessions domain contract. Method signatures are the source of truth:
 * unary methods take the RpcRequest<P> narrow form and the impl echoes rpcId; everything
 * else references RequestPayload<'session.*'> / ResponseValue<'session.*'>.
 */

import type { MessageId } from '@deepseek-ai/dsh-llm/brand'
import type { AttachmentIdType, ImageAttachmentLimits, ImageAttachmentRef, ImageMediaType } from '@deepseek-ai/dsh-attachment'
import type { ContentBlock, ModelModality } from '@deepseek-ai/dsh-llm/types'
import type { SessionEvent, SessionId } from '@deepseek-ai/dsh-session/types'
// The pure-type outlet: api/ is browser-importable, and the package root's
// cordis Context merge (via dsh-agent) must not enter client aggregates.
import type { SessionProjectionMap } from '@deepseek-ai/dsh-session-projection/types'
import type { RpcId, RpcRequest, RpcResponse } from './rpc.ts'
import type { ToolEventView } from './events.ts'
import type { WorkspaceId } from './workspace.ts'

declare module '@deepseek-ai/dsh-session-projection/types' {
  interface SessionProjectionMap {
    /**
     * Session-list hints persisted by the projection cache. `blank: false`
     * is monotonic and may suppress a cold-log probe; `blank: true` is only a
     * checkpoint-prefix fact and must not hide a cold Session without direct
     * verification. `lastPromptAt` is the latest human-authored prompt time.
     */
    sessionListMetadata: SessionListMetadata
    /**
     * The deployment's image-intake limits: the attachments service's config
     * as this proxy enforces it at prompt admission, constant per host boot.
     * Clients pre-check count and bytes at intake and show the limits in
     * upload affordances. Key absence means no attachment service is
     * composed — clients skip the pre-check and let the host answer.
     */
    imageLimits: ImageAttachmentLimits
  }
}

/** Persisted hints used to summarize a cold Session without reading a large log. */
export interface SessionListMetadata {
  /** Whether the checkpoint prefix contains no turn/start event. */
  blank: boolean
  /** Latest source.kind=user message time in the checkpoint prefix. */
  lastPromptAt: number | null
}

declare module '@deepseek-ai/dsh-llm' {
  interface MessageSourceMap {
    /**
     * The prompt's rpcId is passed through MessageSource into the `user/message` event
     * (the client uses it to reconcile the optimistically
     * echoed provisional message with the event stream). kind stays `'user'` — the model face
     * carries no transport vocabulary; rpcId and the optional Host-validated browser zone are
     * durable JSON fields passed back to the client with the event.
     */
    'user-rpc': { kind: 'user'; rpcId: RpcId; clientTimeZone?: string }
  }
}

/**
 * One history page entry: the raw event plus the optional host-computed render
 * intent (same semantics as the mux frame's `view` slot — a pagination-time
 * derivation, never persisted).
 */
export interface HistoryEntry {
  event: SessionEvent
  view?: ToolEventView
}

/** Shared history window for ordinary sessions and owned subagent transcripts. */
export interface SessionHistoryWindow {
  /** Exclusive sequence boundary; omitted for the latest page. */
  beforeSeq?: number
  /** Hard message limit; provenance chunks of the oldest message remain together. */
  maxMessages?: number
  /** Prefer a Turn start after both minima, unless the hard limit or history exhaustion wins. */
  turnWindow?: {
    minMessages: number
    minTurns: number
  }
}

/**
 * The projection baseline riding the history tail page: one synchronous cut
 * over every registered projection unit, read from the registry's watermark
 * cache. `asOfSeq` is the seq of the last committed event every value
 * reflects — the window tail event seq (`-1` for an empty log, mirroring
 * `session/subscribed.lastSeq`), directly comparable with
 * `session/projection` frame seqs under the client's higher-seq-wins rule. A
 * key absent from `values` means the capability is absent (its domain plugin
 * is unmounted).
 */
export interface SessionProjectionsBlock {
  /** Seq of the last event the values reflect; -1 for an empty log. */
  asOfSeq: number
  /** Whole current value per registered projection key. */
  values: Partial<SessionProjectionMap>
}

/** Browser-submitted prompt content; the host promotes image bytes to durable references. */
export type PromptContentPart =
  | { type: 'text'; text: string }
  | { type: 'image'; mediaType: ImageMediaType; data: string; name?: string }

/** Complete model selection for one session. */
export interface ModelSelection {
  /** Registered provider route. */
  provider: string
  /** Provider-owned model id. */
  model: string
  /** Adapter-owned reasoning effort; absence preserves adapter/provider default behavior. */
  reasoningEffort?: string
  /** Embedding host's native image options, independent of reasoning effort. */
  imageGeneration?: { resolution: '1K' | '2K'; aspectRatio: string }
}

/** One adapter-owned reasoning effort displayed for an exact model route. */
export interface ModelReasoningEffort {
  /** Opaque value submitted back to the owning adapter. */
  id: string
  /** Adapter-supplied display name. */
  name: string
  /** Optional adapter-supplied description. */
  description?: string
}

/** Selectable reasoning metadata for one exact model route. */
export interface ModelReasoning {
  /** Efforts in adapter-preferred display order. */
  efforts: ModelReasoningEffort[]
  /** Adapter-configured default; absence preserves the provider default. */
  defaultEffort?: string
}

/** One model displayed inside its provider group. */
export interface ModelCatalogModel {
  /** Provider-owned model id. */
  id: string
  /** Provider-supplied display name. */
  name: string
  /** Optional provider-supplied description. */
  description?: string
  /** Same-origin avatar URL supplied by a host deployment, when available. */
  iconUrl?: string
  /** Provider or host-declared inputs, including video files on managed routes. */
  inputModalities?: readonly (ModelModality | 'video')[]
  /** Host-configured outputs; absence means unknown, an empty list means none. */
  outputModalities?: readonly ('text' | 'image')[]
  /** Published base rates shared with the host's market; never used to settle usage. */
  price?: { mode: 'tokens'; input: number; output: number }
    | { mode: 'request'; request: number }
    | { mode: 'unavailable' }
  /** Explicit host-configured image-output model; never inferred from its name. */
  isImageModel?: boolean
  /** Native image choices advertised and enforced by the embedding host. */
  imageGeneration?: { resolutions: readonly ('1K' | '2K')[]; aspectRatios: readonly string[] }
  /** Exact-route reasoning metadata when the adapter exposes it. */
  reasoning?: ModelReasoning
  /** Optional administrator tag used as the model's visible grouping label. */
  groupLabel?: string
  /** WangH's current user's last explicit effort for this model, when any. */
  preferredReasoningEffort?: string
}

/** One provider and the models it advertised successfully. */
export interface ModelProviderGroup {
  /** Provider route id used for requests. */
  id: string
  /** Provider display name. */
  name: string
  /** Optional provider mark for grouped selectors. */
  iconUrl?: string
  /** Administrator-facing model tag used as the visible group heading. */
  label?: string
  /** Models in provider-preferred order. */
  models: ModelCatalogModel[]
}

/** A provider whose asynchronous catalog lookup failed. */
export interface ModelCatalogFailure {
  /** Provider route id. */
  id: string
  /** Provider display name. */
  name: string
  /** Lookup failure diagnostic. */
  message: string
}

/** Detached model-directory snapshot for one session. */
export interface SessionModels {
  /** Model selection for the session's next assembled step. */
  current: ModelSelection
  /**
   * Whether an adapter currently serves `current.provider`, and therefore
   * whether this session can start a turn at all. Deliberately NOT derivable
   * from `groups`: catalog membership is advisory, so a route serving a model
   * it stopped advertising is absent from the groups yet perfectly usable,
   * while a route whose adapter is gone can serve nothing. A surface that
   * blocks input must read this rather than the groups.
   */
  routable: boolean
  /** Successfully loaded provider groups. */
  groups: ModelProviderGroup[]
  /** Provider-local failures; successful groups remain usable. */
  failures: ModelCatalogFailure[]
}

/** One WangH-owned function tool mounted into a session's DSH scope. */
export interface SessionToolDefinition {
  /** OpenAI-compatible function name (`[A-Za-z0-9_-]+`, at most 64 code units). */
  name: string
  description: string
  parameters: Record<string, unknown>
  /** Opaque server-only capability; never projected to the model. */
  executor?: {
    token: string
    runId: string
    toolId?: string
    endpoint?: string
  }
}

/** A client-requested mutation of one still-pending queue item. */
export type QueueAction =
  | { kind: 'edit'; content: ContentBlock[] }
  | { kind: 'remove' }
  | { kind: 'steer' }

/** One Session list entry. */
export interface SessionSummary {
  sessionId: SessionId
  /**
   * The later of creation and the latest human-authored prompt. Attached
   * Sessions fold their live log; cold Sessions use a projection-cache hint or
   * an exact small-artifact read, falling back to creation time.
   */
  updatedAt: number
  /** Status of the attached agent; always false for cold (unattached) sessions. */
  running: boolean
  /**
   * Derived conversation-not-started bit: true while no turn has run.
   * Standalone plugin events — command lifecycle
   * records, plan/mode, titles, goals — do not open a turn and therefore do
   * not clear it. Clients hide blank Sessions from lists and reuse them for
   * New Session on the same workspace. A cold Session is true only when a
   * small-artifact read verifies that no `turn/start` exists; unavailable
   * or oversized artifacts conservatively report false.
   */
  blank: boolean
  /** fork/spawn lineage (session.header.parentSession passthrough); absent for root sessions. */
  parentSessionId?: SessionId
  /** Coarse durable origin used by navigation surfaces; never proves resumability. */
  origin?: 'subagent'
  /** Session working directory (header.cwd passthrough); absent when unrecorded. */
  cwd?: string
  /**
   * Agent preset this session's agent was composed from (header passthrough);
   * absent when the deployment composes no presets. A surface offering a
   * switch reads this to show what the session actually runs rather than what
   * the deployment currently defaults to.
   */
  agentPreset?: string
  /**
   * Projection baseline for this row, with zero log loads: attached sessions
   * read the registry's live watermark cut; cold sessions read the persisted
   * projection cache's stored rows — as stale as that session's last durable
   * checkpoint (`asOfSeq` says exactly how stale), never wrong, and directly
   * seedable into the client's per-session value store under its
   * higher-seq-wins rule (a list baseline can never overwrite a newer push
   * frame). Absent when no value is available (no registry, no cache row for
   * a cold session, or a fail-soft cache read miss); a listing client treats
   * absence as "no title yet", exactly like a blank session.
   */
  projections?: SessionProjectionsBlock
}

/** One session-content search result; display metadata stays owned by `session.list`. */
export interface SessionSearchItem {
  sessionId: SessionId
  /** Plain-text excerpt around the strongest matching visible message. */
  snippet: string
}

/** Session-domain unary methods (the map keys session.* of RpcMethodMap). */
export interface SessionsApi {
  /** Save an existing response's text while idle, rejecting stale editors and flushing before acknowledgement. */
  editAssistantText(request: RpcRequest<{
    sessionId: SessionId; messageSeq: number; blockIndex: number; beforeText: string; text: string
  }>): Promise<RpcResponse<{ text: string; seq: number }>>

  /** Lists persisted sessions newest first, optionally limited to selected identities. Cursor is reserved. */
  list(request: RpcRequest<{ cursor?: string; sessionIds?: SessionId[] }>): Promise<RpcResponse<{ items: SessionSummary[] }>>

  /**
   * Searches the current user/assistant/steering message surface across
   * sessions visible to `list`. Results contain at most 20 sessions and carry
   * no continuation cursor; `hasMore` asks the client to refine the query.
   * An optional sessionIds selection narrows the list-visible set before matching.
   */
  search(
    request: RpcRequest<{ query: string; sessionIds?: SessionId[] }>,
    signal: AbortSignal,
  ): Promise<RpcResponse<{ items: SessionSearchItem[]; hasMore: boolean }>>

  /**
   * Creates a real session and its idle agent. At most one of `workspaceId` /
   * `cwd` is accepted; an omitted project uses the Host cwd. A caller may
   * preallocate `sessionId`: retries with the same id and cwd return the same
   * session, while a different cwd fails with `session-conflict`. Workspace
   * creation attaches the session after publication; an attach failure
   * returns `workspace-attach-failed` with the published session id.
   *
   * `agentPreset` names the composition the new session's agent is built
   * from; omitted, the effective default applies — the user's stored choice
   * where one exists, else the deployment's own. The resolved id is stored on
   * the session header, so a later resume rebuilds the same agent. An unknown
   * id fails with `agent-preset-not-found`, and a preset whose composition
   * cannot be mounted fails with `agent-preset-invalid`.
   * `permissionPreset` initializes only a fresh session before publication;
   * retries and resumed sessions retain their recorded permissions.
   * `created` is true only for the request that creates the session. Retries,
   * concurrent adopters, and cold resumes return false. Older hosts omit it.
   */
  create(request: RpcRequest<{ workspaceId?: WorkspaceId; cwd?: string; sessionId?: SessionId; agentPreset?: string; permissionPreset?: string }>):
  Promise<RpcResponse<{ sessionId: SessionId; created?: boolean; agentPreset?: string; projections?: SessionProjectionsBlock }>>

  /**
   * Import trusted historical events into a new session and flush persistence before acknowledgement.
   * Retries require the stored prefix to equal the imported events. Embedding gateways restrict
   * this method to their service; browsers never supply event logs.
   * @param request - service-owned session identity, working directory, and historical events.
   * @returns the imported session identity after persistence completes.
   */
  importHistory(request: RpcRequest<{
    sessionId: SessionId
    cwd: string
    agentPreset?: string
    events: SessionEvent[]
  }>): Promise<RpcResponse<{ sessionId: SessionId }>>

  /**
   * Reads a window of history events; page boundaries align to append-origin message
   * boundaries, preferring Turn starts when turnWindow is supplied unless maxMessages
   * is reached first. A page includes each selected message's chunk / tool events,
   * never cutting mid-message. Model-only replacement copies consume no
   * `maxMessages`, so a compaction's `compaction/summary` record stays on the page of its replacement. The tail
   * page (beforeSeq absent) additionally carries the in-flight
   * partial — chunk events already emitted for the last unfinalized message.
   * Each entry pairs the raw SessionEvent with the host-computed view (tool events whose
   * presenter produced one, evaluated against the registry at pagination time); the client
   * rebuilds the surface from the events with the shared fold.
   * The tail page — and only the tail page — additionally carries `projections`
   * when the deployment mounts the session-projection registry: every moment
   * the client needs a fresh baseline already pulls the tail page, and
   * loadOlder (the only beforeSeq path) is the only path that never needs one.
   * A deployment without the registry serves histories without the block.
   * Reading history uses an attached Session or persistence inspection and
   * never resumes or publishes an Agent.
   */
  history(request: RpcRequest<{ sessionId: SessionId } & SessionHistoryWindow>):
  Promise<RpcResponse<{ events: HistoryEntry[]; hasMore: boolean; projections?: SessionProjectionsBlock }>>

  /**
   * Reads a fresh advisory model directory for an ordinary session. Provider
   * lookups run independently; subagents reject with `agent-busy`.
   */
  models(request: RpcRequest<{ sessionId: SessionId }>): Promise<RpcResponse<SessionModels>>

  /**
   * Selects the complete model selection for this session. Exact model metadata
   * validates an optional reasoning effort, while catalog membership remains
   * advisory. Session-backed subagents reject with `agent-busy`.
   */
  selectModel(request: RpcRequest<{
    sessionId: SessionId
    provider: string
    model: string
    reasoningEffort?: string
    imageGeneration?: ModelSelection['imageGeneration']
  }>):
  Promise<RpcResponse<{ selected: ModelSelection }>>

  /**
   * Bind an execution owner's authorized route without changing the user's model choice.
   * A null selection releases only that owner's binding; a later owner's binding survives.
   * Optional tools restrict both exposure and execution for the binding's lifetime.
   * includeRuntimeContext=false suppresses dynamic environment messages until release.
   * Embedding gateways restrict this operation to their execution service.
   */
  bindModel(request: RpcRequest<{
    sessionId: SessionId
    owner: string
    selection: ModelSelection | null
    tools?: string[]
    includeRuntimeContext?: boolean
  }>): Promise<RpcResponse<{ applied: boolean }>>

  /** Replace the session-scoped function tool set used by DSH for the next turn. */
  setTools(request: RpcRequest<{
    sessionId: SessionId
    tools: SessionToolDefinition[]
  }>): Promise<RpcResponse<{ count: number }>>

  /**
   * Change one idle session's execution permissions. A false applied result
   * requests consent to stop its terminals and background tasks; it changes nothing.
   * @param request - session, preset, and optional consent to stop owned resources.
   * @param signal - cancellation before the permission commit.
   * @returns whether the change committed and the authoritative selected preset.
   */
  setPermission(request: RpcRequest<{
    sessionId: SessionId
    preset: string
    closeTerminals?: boolean
  }>, signal?: AbortSignal): Promise<RpcResponse<{ applied: boolean; currentValue: string }>>

  /**
   * Renames a session: appends a `session/title` event with the `user`
   * source, which pins the title against automatic regeneration. The
   * normalized accepted title and the title event's seq return so the caller
   * can settle its projection cell without waiting for the push frame. A
   * title that normalizes to empty fails with `title-invalid`.
   * Session-backed subagents reject with `agent-busy`.
   */
  rename(request: RpcRequest<{ sessionId: SessionId; title: string }>):
  Promise<RpcResponse<{ title: string; seq: number }>>

  /**
   * Explicitly retries the composed session-title provider. This is a
   * recovery boundary for a failed asynchronous first-prompt title; normal
   * clients continue to consume the automatic projection without calling it.
   * Session-backed subagents reject with `agent-busy`.
   */
  refreshTitle(
    request: RpcRequest<{ sessionId: SessionId }>,
    signal: AbortSignal,
  ): Promise<RpcResponse<{ title?: string; seq?: number }>>

  /** Generate concise topic tags through the session's selected model route. */
  generateTags(
    request: RpcRequest<{ sessionId: SessionId }>,
    signal: AbortSignal,
  ): Promise<RpcResponse<{ tags: string[] }>>

  /**
   * Forks a new session from a completed-turn prefix of the source. `atSeq`
   * anchors the cut: the boundary is the first `turn/end` at or after it
   * (a message's fork button passes the message seq, so the fork includes
   * that whole turn); a boundary past the log end, or an omitted `atSeq`,
   * falls back to the source's last completed turn. An in-log anchor whose
   * turn is still open fails with `fork-unavailable` instead of clipping to
   * an earlier turn. The child inherits the source cwd, latest logged model
   * target and `parentSessionId` lineage; the seed prefix carries the source
   * title. Reading the source uses attached state or persistence inspection
   * without acquiring an Agent. Workspace attachment follows the source
   * directly, or the nearest workspace-owning ancestor when the source is a
   * subagent.
   * `beforeSeq` selects the opening user message of the latest turn and excludes
   * that whole turn, including when it is the first. Earlier user messages and
   * injected context are refused; `beforeSeq` is mutually exclusive with `atSeq`.
   */
  fork(request: RpcRequest<{ sessionId: SessionId; atSeq?: number; beforeSeq?: number }>):
  Promise<RpcResponse<{ sessionId: SessionId }>>

  /**
   * Sends text and temporary image bytes to an ordinary session Agent after durable host admission.
   * Browser callers attach their current IANA zone;
   * the Host validates, canonicalizes, and records it on that exact user message. Omission remains
   * valid for non-browser callers. Session-backed subagents reject with `agent-busy` and use
   * `subagent.prompt`.
   */
  prompt(request: RpcRequest<{
    sessionId: SessionId
    mode: 'queue' | 'steer'
    content: PromptContentPart[]
    clientTimeZone?: string
  }>):
  Promise<RpcResponse<{ accepted: true }>>

  /** Reads one durable image after proving that this session's log references its id. */
  attachment(request: RpcRequest<{ sessionId: SessionId; attachmentId: AttachmentIdType }>):
  Promise<RpcResponse<{ attachment: ImageAttachmentRef; data: string }>>

  /**
   * Edits, removes, or strictly steers one pending queued occurrence on an ordinary session.
   * Session-backed subagents reject with `agent-busy`.
   */
  updateQueue(request: RpcRequest<{ sessionId: SessionId; itemId: MessageId; action: QueueAction }>):
  Promise<RpcResponse<{ accepted: true }>>

  /**
   * Stops an ordinary session's active turn, preserving pending inbox work
   * that resumes in FIFO order after cancellation settles. Session-backed
   * subagents reject with `agent-busy`.
   */
  cancel(request: RpcRequest<{ sessionId: SessionId }>): Promise<RpcResponse<{ accepted: true }>>

}
