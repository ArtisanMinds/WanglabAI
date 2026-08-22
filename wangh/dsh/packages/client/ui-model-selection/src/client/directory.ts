/**
 * Per-session model directory: the ONE state both selection entries share.
 * The /model popup and the composer-seat selector load through the same
 * controller and submit through the same selectModel call. The host catalog
 * comes from llm.models while the per-session current/routable state comes
 * from session.models; neither call is a fallback for the other.
 */
import type {
  IApiClient, ModelCatalogFailure, ModelProviderGroup, ModelSelection, SessionId, SessionModels,
} from '@deepseek-ai/dsh-api-remotes/client'
import type { SnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'
import { createSnapshotStore } from '@deepseek-ai/dsh-client-runtime/client'

interface WangHModelIconWindow extends Window {
  __DSH_EMBEDDED__?: unknown
  __DSH_SESSION_ID__?: unknown
  __DSH_MODEL_ICON_URL__?: unknown
  __DSH_MODEL_ICON_URLS__?: unknown
  __DSH_MODEL_ICON_BY_ID__?: unknown
  __DSH_MODEL_IDENTITY__?: unknown
  __DSH_MODEL_DESCRIPTION__?: unknown
}

function modelIdentityKey(provider: string, model: string): string {
  return JSON.stringify([provider, model])
}

/** Project the Host-owned model directory into embedded input/output marks. */
function publishEmbeddedModelDirectory(
  groups: readonly ModelProviderGroup[],
  current: ModelSelection | null,
): void {
  if (typeof window === 'undefined') return
  const target = window as WangHModelIconWindow
  if (target.__DSH_EMBEDDED__ !== true || typeof target.__DSH_SESSION_ID__ !== 'string') return
  const safeIcon = (raw: unknown): string | undefined => {
    if (typeof raw !== 'string' || raw.trim() === '') return undefined
    try {
      const url = new URL(raw, window.location.href)
      if (url.origin === window.location.origin
        && url.pathname === '/api/v1/models/model/profile/image') {
        return url.href
      }
    } catch {
      return undefined
    }
    return undefined
  }
  const iconUrls: Record<string, string> = {}
  const iconById = new Map<string, string>()
  const duplicateIds = new Set<string>()
  for (const group of groups) {
    for (const model of group.models) {
      const iconUrl = safeIcon(model.iconUrl ?? group.iconUrl)
      if (iconUrl !== undefined) {
        iconUrls[modelIdentityKey(group.id, model.id)] = iconUrl
        const previousIconUrl = iconById.get(model.id)
        if (previousIconUrl !== undefined && previousIconUrl !== iconUrl) {
          duplicateIds.add(model.id)
          iconById.delete(model.id)
        } else if (!duplicateIds.has(model.id)) {
          iconById.set(model.id, iconUrl)
        }
      }
    }
  }
  const currentModel = groups
    .find(group => group.id === current?.provider)
    ?.models.find(entry => entry.id === current?.model)
  const currentGroup = groups.find(group => group.id === current?.provider)
  const iconUrl = safeIcon(currentModel?.iconUrl ?? currentGroup?.iconUrl)
  target.__DSH_MODEL_ICON_URL__ = iconUrl
  target.__DSH_MODEL_ICON_URLS__ = iconUrls
  target.__DSH_MODEL_ICON_BY_ID__ = Object.fromEntries(iconById)
  target.__DSH_MODEL_IDENTITY__ = current === null
    ? undefined
    : { provider: current.provider, model: current.model }
  const description = currentModel?.description?.trim() || undefined
  target.__DSH_MODEL_DESCRIPTION__ = description
  window.dispatchEvent(new CustomEvent('wangh:model-icon', { detail: iconUrl ?? null }))
  window.dispatchEvent(new CustomEvent('wangh:model-metadata', {
    detail: { description: description ?? null },
  }))
}

/** Directory snapshot both entries render from. */
export interface ModelDirectoryState {
  /** Model selection the host reports for the next assembled step; null before the first load. */
  current: ModelSelection | null
  /**
   * Whether an adapter serves the current selection's provider, as the host reports
   * it — null before the first load, which is NOT the same as blocked. Read
   * this rather than "current matches no group": catalog membership is
   * advisory, so a route serving a model it stopped advertising is missing
   * from the groups yet perfectly usable.
   */
  routable: boolean | null
  /** Successfully loaded provider groups (last good load). */
  groups: readonly ModelProviderGroup[]
  /** Provider-local failures from the last load; usable groups stay usable. */
  failures: readonly ModelCatalogFailure[]
  /** Lifecycle of the in-flight operation. */
  status: 'idle' | 'loading' | 'ready' | 'selecting' | 'error'
  /** Whole-request or selection failure text; null when none. */
  error: string | null
}

/** One session's shared directory controller; disposed with the session scope. */
export class ModelDirectory {
  private static readonly FRESH_MS = 60_000

  /** The shared snapshot both entries render from (uSES-safe store). */
  readonly store: SnapshotStore<ModelDirectoryState> = createSnapshotStore<ModelDirectoryState>({
    current: null, routable: null, groups: [], failures: [], status: 'idle', error: null,
  })

  /** Latest operation wins; an older response never overwrites a newer one. */
  private generation = 0
  private disposed = false
  private lastSuccessful: SessionModels | undefined
  private loadedAt = 0
  private pendingLoad: Promise<SessionModels> | undefined

  /**
   * @param sessions - the session wire face (captured from the plugin's root connection).
   * @param sessionId - the owning session.
   * @param available - whether this session may use Agent-bound model RPCs.
   */
  constructor(
    private readonly sessions: Pick<IApiClient['sessions'], 'models' | 'selectModel'>,
    private readonly llm: Pick<IApiClient['llm'], 'models'>,
    private readonly sessionId: SessionId,
    private readonly available: () => boolean,
  ) {}

  /**
   * Refresh the advisory directory (both entries call this on open).
   * Failure preserves the last good groups and current selection.
   * @param force - bypass the short directory freshness window.
   * @returns the fresh directory value.
   */
  async load(force = false): Promise<SessionModels> {
    this.assertAvailable()
    if (!force && this.lastSuccessful !== undefined
      && Date.now() - this.loadedAt < ModelDirectory.FRESH_MS) {
      return this.lastSuccessful
    }
    if (this.pendingLoad !== undefined) return this.pendingLoad
    const pending = this.fetchDirectory()
    this.pendingLoad = pending
    try {
      return await pending
    } finally {
      if (this.pendingLoad === pending) this.pendingLoad = undefined
    }
  }

  private async fetchDirectory(): Promise<SessionModels> {
    const generation = ++this.generation
    this.store.update((s) => { s.status = 'loading'; s.error = null })
    const [sessionResponse, catalogResponse] = await Promise.all([
      this.sessions.models({ sessionId: this.sessionId }),
      this.llm.models({}),
    ])
    const sessionResult = sessionResponse.result
    const catalogResult = catalogResponse.result
    if (this.disposed || generation !== this.generation) {
      if (!sessionResult.ok) throw new Error(`${sessionResult.error.code}: ${sessionResult.error.message}`)
      if (!catalogResult.ok) throw new Error(`${catalogResult.error.code}: ${catalogResult.error.message}`)
      return { ...sessionResult.value, ...catalogResult.value }
    }
    if (!sessionResult.ok) {
      this.store.update((s) => {
        s.status = 'error'
        s.error = `${sessionResult.error.code}: ${sessionResult.error.message}`
      })
      throw new Error(`session.models failed: ${sessionResult.error.code}: ${sessionResult.error.message}`)
    }
    if (!catalogResult.ok) {
      this.store.update((s) => {
        s.status = 'error'
        s.error = `${catalogResult.error.code}: ${catalogResult.error.message}`
      })
      throw new Error(`llm.models failed: ${catalogResult.error.code}: ${catalogResult.error.message}`)
    }
    const directory: SessionModels = {
      current: sessionResult.value.current,
      routable: sessionResult.value.routable,
      groups: catalogResult.value.groups,
      failures: catalogResult.value.failures,
    }
    const { current, routable, groups, failures } = directory
    this.lastSuccessful = directory
    this.loadedAt = Date.now()
    this.store.update((s) => {
      s.current = current
      s.routable = routable
      s.groups = groups
      s.failures = failures
      s.status = 'ready'
      s.error = null
    })
    publishEmbeddedModelDirectory(groups, current)
    return directory
  }

  /**
   * Select the complete provider/model/reasoning selection (both entries submit through here). Success
   * updates the shared current; failure surfaces on the store and throws so
   * each entry's own retry surface engages.
   * @param selection - provider, provider-owned model id, and optional adapter-owned effort.
 */
  async select(selection: ModelSelection): Promise<void> {
    this.assertAvailable()
    const generation = ++this.generation
    this.store.update((s) => { s.status = 'selecting'; s.error = null })
    const { result } = await this.sessions.selectModel({
      sessionId: this.sessionId,
      provider: selection.provider,
      model: selection.model,
      ...selection.reasoningEffort === undefined
        ? {}
        : { reasoningEffort: selection.reasoningEffort },
    })
    if (this.disposed || generation !== this.generation) {
      if (!result.ok) throw new Error(`${result.error.code}: ${result.error.message}`)
      return
    }
    if (!result.ok) {
      this.store.update((s) => { s.status = 'error'; s.error = `${result.error.code}: ${result.error.message}` })
      throw new Error(`session.selectModel failed: ${result.error.code}: ${result.error.message}`)
    }
    // The Host validated the route before accepting it, so a selection that
    // landed is by construction one it can serve.
    this.store.update((s) => {
      s.current = result.value.selected
      s.routable = true
      s.status = 'ready'
      s.error = null
    })
    if (this.lastSuccessful !== undefined) {
      this.lastSuccessful = {
        ...this.lastSuccessful,
        current: result.value.selected,
        routable: true,
      }
    }
    publishEmbeddedModelDirectory(this.store.getSnapshot().groups, result.value.selected)
  }

  /**
   * Drop the previous Host generation's projection and repull it. Clearing
   * first prevents an unconsumed process-local selection from being displayed
   * while the restarted Host has restored the last logged model selection.
   */
  resetConnected(): void {
    if (this.disposed) return
    ++this.generation
    this.lastSuccessful = undefined
    this.loadedAt = 0
    this.pendingLoad = undefined
    this.store.update((s) => {
      s.current = null
      s.routable = null
      s.groups = []
      s.failures = []
      s.status = 'idle'
      s.error = null
    })
    if (!this.available()) return
    void this.load(true).catch(() => { /* the next menu open remains the explicit retry surface */ })
  }

  /** Scope teardown: late settlements lose write access to the store. */
  dispose(): void {
    this.disposed = true
  }

  private assertAvailable(): void {
    if (!this.available()) {
      throw new Error('model selection is unavailable for addressed subagent sessions')
    }
  }
}
