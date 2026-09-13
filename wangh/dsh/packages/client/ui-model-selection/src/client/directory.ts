/**
 * Per-session model directory used by the composer selector. The host remains
 * the single selection source and the store is its session-scoped echo.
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
  __DSH_MODEL_DIRECTORY_CACHE_KEY__?: unknown
  __DSH_MODEL_DIRECTORY_REVISION__?: unknown
  __DSH_BOOT__?: unknown
}

interface EmbeddedModelIdentity {
  provider: string
  model: string
  name?: string
  groupLabel?: string
  reasoningEffort?: string
  isImageModel?: boolean
  imageGeneration?: ModelSelection['imageGeneration']
}

interface CachedModelDirectory {
  version: 1
  revision: string
  bootRevision: string
  storedAt: number
  groups: ModelProviderGroup[]
}

interface ParsedModelDirectoryCache {
  key: string
  revision: string
  bootRevision: string
  raw: string
  groups: ModelProviderGroup[]
}

const MODEL_DIRECTORY_CACHE_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1_000
let parsedModelDirectoryCache: ParsedModelDirectoryCache | undefined

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function validOptionalString(value: unknown): boolean {
  return value === undefined || typeof value === 'string'
}

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() !== '' ? value : undefined
}

function validCachedPrice(value: unknown): boolean {
  if (value === undefined) return true
  if (!isRecord(value)) return false
  const rate = (amount: unknown): boolean => typeof amount === 'number' && Number.isFinite(amount) && amount >= 0
  switch (value.mode) {
    case 'unavailable': return true
    case 'tokens': return rate(value.input) && rate(value.output)
    case 'request': return rate(value.request)
    default: return false
  }
}

function validCachedGroups(value: unknown): value is ModelProviderGroup[] {
  if (!Array.isArray(value)) return false
  return value.every((group) => {
    if (!isRecord(group) || typeof group.id !== 'string' || typeof group.name !== 'string'
      || !validOptionalString(group.label) || !validOptionalString(group.iconUrl)
      || !Array.isArray(group.models)) return false
    return group.models.every((model) => {
      if (!isRecord(model) || typeof model.id !== 'string' || typeof model.name !== 'string'
        || !validOptionalString(model.description) || !validOptionalString(model.iconUrl)
        || !validOptionalString(model.groupLabel)
        || !validOptionalString(model.preferredReasoningEffort)) return false
      if (model.isImageModel !== undefined && typeof model.isImageModel !== 'boolean') return false
      if (model.imageGeneration !== undefined
        && (!isRecord(model.imageGeneration)
          || !Array.isArray(model.imageGeneration.resolutions)
          || model.imageGeneration.resolutions.length === 0
          || !model.imageGeneration.resolutions.every(value => value === '1K' || value === '2K')
          || !Array.isArray(model.imageGeneration.aspectRatios)
          || model.imageGeneration.aspectRatios.length === 0
          || !model.imageGeneration.aspectRatios.every(value => typeof value === 'string'))) return false
      if (model.inputModalities !== undefined
        && (!Array.isArray(model.inputModalities)
          || !model.inputModalities.every(modality => typeof modality === 'string'))) return false
      if (model.outputModalities !== undefined
        && (!Array.isArray(model.outputModalities)
          || !model.outputModalities.every(modality => modality === 'text' || modality === 'image'))) return false
      if (!validCachedPrice(model.price)) return false
      if (model.reasoning === undefined) return true
      if (!isRecord(model.reasoning) || !Array.isArray(model.reasoning.efforts)
        || !validOptionalString(model.reasoning.defaultEffort)) return false
      return model.reasoning.efforts.every(effort => isRecord(effort)
        && typeof effort.id === 'string'
        && typeof effort.name === 'string'
        && validOptionalString(effort.description))
    })
  })
}

function cacheConfiguration(): { key: string; revision: string; bootRevision: string } | undefined {
  if (typeof window === 'undefined') return undefined
  const target = window as WangHModelIconWindow
  const key = target.__DSH_MODEL_DIRECTORY_CACHE_KEY__
  const revision = target.__DSH_MODEL_DIRECTORY_REVISION__
  const boot = target.__DSH_BOOT__
  const bootRevision = isRecord(boot) && typeof boot.rev === 'string' ? boot.rev : undefined
  if (typeof key !== 'string' || key.trim() === ''
    || typeof revision !== 'string' || revision.trim() === ''
    || bootRevision === undefined || bootRevision.trim() === '') return undefined
  return {
    key: `dsh.wangh.model-directory.v1.${key.trim()}`,
    revision: revision.trim(),
    bootRevision: bootRevision.trim(),
  }
}

function cachedModelGroups(): ModelProviderGroup[] | undefined {
  const config = cacheConfiguration()
  if (config === undefined) return undefined
  try {
    const raw = window.localStorage.getItem(config.key)
    if (raw === null) return undefined
    if (parsedModelDirectoryCache?.key === config.key
      && parsedModelDirectoryCache.revision === config.revision
      && parsedModelDirectoryCache.bootRevision === config.bootRevision
      && parsedModelDirectoryCache.raw === raw) {
      return parsedModelDirectoryCache.groups
    }
    const value: unknown = JSON.parse(raw)
    if (!isRecord(value) || value.version !== 1
      || value.revision !== config.revision || value.bootRevision !== config.bootRevision
      || typeof value.storedAt !== 'number'
      || Date.now() - value.storedAt > MODEL_DIRECTORY_CACHE_MAX_AGE_MS
      || !validCachedGroups(value.groups)) return undefined
    parsedModelDirectoryCache = {
      key: config.key,
      revision: config.revision,
      bootRevision: config.bootRevision,
      raw,
      groups: value.groups,
    }
    return value.groups
  } catch {
    // A same-page cache remains usable when storage becomes unavailable.
    return parsedModelDirectoryCache?.key === config.key
      && parsedModelDirectoryCache.revision === config.revision
      && parsedModelDirectoryCache.bootRevision === config.bootRevision
      ? parsedModelDirectoryCache.groups
      : undefined
  }
}

function persistModelGroups(groups: readonly ModelProviderGroup[]): void {
  const config = cacheConfiguration()
  if (config === undefined) return
  const value: CachedModelDirectory = {
    version: 1,
    revision: config.revision,
    bootRevision: config.bootRevision,
    storedAt: Date.now(),
    groups: [...groups],
  }
  const raw = JSON.stringify(value)
  parsedModelDirectoryCache = {
    key: config.key,
    revision: config.revision,
    bootRevision: config.bootRevision,
    raw,
    groups: value.groups,
  }
  try {
    window.localStorage.setItem(config.key, raw)
  } catch {
    // Private browsing and quota failures affect only this optional warm cache.
  }
}

function modelIdentityKey(provider: string, model: string): string {
  return JSON.stringify([provider, model])
}

function safeEmbeddedModelIcon(raw: unknown): string | undefined {
  if (typeof window === 'undefined' || typeof raw !== 'string' || raw.trim() === '') return undefined
  try {
    const url = new URL(raw, window.location.href)
    if (url.origin === window.location.origin
      && ['/api/v1/models/model/profile/image', '/api/v1/models/group/profile/image', '/static/model-painting.svg']
        .includes(url.pathname)) {
      return url.href
    }
  } catch {
    return undefined
  }
  return undefined
}

function embeddedModelIdentity(): EmbeddedModelIdentity | undefined {
  if (typeof window === 'undefined') return undefined
  const target = window as WangHModelIconWindow
  if (target.__DSH_EMBEDDED__ !== true || typeof target.__DSH_SESSION_ID__ !== 'string') return undefined
  const value = target.__DSH_MODEL_IDENTITY__
  if (typeof value !== 'object' || value === null) return undefined
  const candidate = value as Partial<EmbeddedModelIdentity>
  if (typeof candidate.provider !== 'string' || candidate.provider.trim() === ''
    || typeof candidate.model !== 'string' || candidate.model.trim() === '') return undefined
  return {
    provider: candidate.provider,
    model: candidate.model,
    isImageModel: candidate.isImageModel === true,
    ...(isRecord(candidate.imageGeneration)
      && (candidate.imageGeneration.resolution === '1K' || candidate.imageGeneration.resolution === '2K')
      && typeof candidate.imageGeneration.aspectRatio === 'string'
      ? { imageGeneration: { resolution: candidate.imageGeneration.resolution, aspectRatio: candidate.imageGeneration.aspectRatio } }
      : {}),
    ...(typeof candidate.name === 'string' && candidate.name.trim() !== '' ? { name: candidate.name } : {}),
    ...(typeof candidate.groupLabel === 'string' && candidate.groupLabel.trim() !== ''
      ? { groupLabel: candidate.groupLabel }
      : {}),
    ...(typeof candidate.reasoningEffort === 'string' && candidate.reasoningEffort.trim() !== ''
      ? { reasoningEffort: candidate.reasoningEffort }
      : {}),
  }
}

function initialDirectoryState(cachedGroups: ModelProviderGroup[] | undefined): ModelDirectoryState {
  const identity = embeddedModelIdentity()
  if (identity === undefined) {
    return { current: null, routable: null, groups: [], failures: [], status: 'idle', error: null }
  }
  const target = window as WangHModelIconWindow
  const cachedMatches = cachedGroups?.flatMap(group => group.models
    .filter(model => model.id === identity.model)
    .map(model => ({ group, model }))) ?? []
  const cachedMatch = cachedMatches.find(match => match.group.id === identity.provider)
    ?? (cachedMatches.length === 1 ? cachedMatches[0] : undefined)
  const groupLabel = identity.groupLabel ?? cachedMatch?.model.groupLabel
    ?? cachedMatch?.group.label ?? cachedMatch?.group.name ?? 'Models'
  const iconUrl = safeEmbeddedModelIcon(target.__DSH_MODEL_ICON_URL__)
  const availableEfforts = cachedMatch?.model.reasoning?.efforts ?? []
  const cachedEffort = cachedMatch?.model.preferredReasoningEffort
  const defaultEffort = cachedMatch?.model.reasoning?.defaultEffort
  // An effort is displayable/submittable only when this exact model's DSH
  // catalog advertised it.  A bootstrap identity or an old local cache may
  // carry a stale value (for example ``low`` after a route changed); sending
  // that value before the authoritative session.models response makes DSH
  // reject the first selection.  When the catalog has no reasoning metadata,
  // leave the field absent and let the adapter choose its native default.
  const reasoningEffort = availableEfforts.length === 0
    ? undefined
    : [identity.reasoningEffort, cachedEffort, defaultEffort]
      .find(effort => effort !== undefined
        && availableEfforts.some(level => level.id === effort))
  const groups = cachedGroups ?? [{
    id: identity.provider,
    name: groupLabel,
    label: groupLabel,
    ...(iconUrl === undefined ? {} : { iconUrl }),
    models: [{
      id: identity.model,
      isImageModel: identity.isImageModel === true,
      name: identity.name ?? identity.model,
      groupLabel,
      ...(iconUrl === undefined ? {} : { iconUrl }),
      ...(typeof target.__DSH_MODEL_DESCRIPTION__ === 'string'
        && target.__DSH_MODEL_DESCRIPTION__.trim() !== ''
        ? { description: target.__DSH_MODEL_DESCRIPTION__ }
        : {}),
    }],
  }]
  return {
    current: {
      provider: cachedMatch?.group.id ?? identity.provider,
      model: identity.model,
      ...(reasoningEffort === undefined ? {} : { reasoningEffort }),
      ...(identity.imageGeneration === undefined ? {} : { imageGeneration: identity.imageGeneration }),
    },
    routable: null,
    groups,
    failures: [],
    status: 'idle',
    error: null,
  }
}

/** Keep a submitted effort inside the exact model's adapter-owned catalog. */
function catalogSelection(
  selection: ModelSelection,
  groups: readonly ModelProviderGroup[],
): ModelSelection {
  const model = groups
    .find(group => group.id === selection.provider)
    ?.models.find(entry => entry.id === selection.model)
  // A caller may submit a freshly loaded/host-authoritative model before the
  // advisory catalog reaches this controller.  Preserve that opaque request;
  // only strip an effort when the catalog positively identifies the model as
  // non-reasoning.
  if (model === undefined) return selection
  if (model.isImageModel === true) {
    return {
      provider: selection.provider,
      model: selection.model,
      ...(selection.imageGeneration === undefined ? {} : { imageGeneration: selection.imageGeneration }),
    }
  }
  const reasoning = model.reasoning
  if (reasoning === undefined) return selection
  if (selection.reasoningEffort === undefined) return selection
  if (reasoning.efforts.some(effort => effort.id === selection.reasoningEffort)) return selection
  const fallback = reasoning.defaultEffort
  return {
    provider: selection.provider,
    model: selection.model,
    ...(fallback !== undefined && reasoning.efforts.some(effort => effort.id === fallback)
      ? { reasoningEffort: fallback }
      : {}),
  }
}

/** Project the Host-owned model directory into embedded input/output marks. */
function publishEmbeddedModelDirectory(
  sessionId: SessionId,
  groups: readonly ModelProviderGroup[],
  current: ModelSelection | null,
): void {
  if (typeof window === 'undefined') return
  const target = window as WangHModelIconWindow
  if (target.__DSH_EMBEDDED__ !== true || target.__DSH_SESSION_ID__ !== sessionId) return
  const iconUrls: Record<string, string> = {}
  const iconById = new Map<string, string>()
  const duplicateIds = new Set<string>()
  for (const group of groups) {
    for (const model of group.models) {
      const iconUrl = safeEmbeddedModelIcon(group.iconUrl ?? model.iconUrl)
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
  const previousIdentity = target.__DSH_MODEL_IDENTITY__
  const previous = isRecord(previousIdentity)
    && previousIdentity.provider === current?.provider
    && previousIdentity.model === current?.model
    ? previousIdentity
    : undefined
  const currentModel = groups
    .find(group => group.id === current?.provider)
    ?.models.find(entry => entry.id === current?.model)
  const currentGroup = groups.find(group => group.id === current?.provider)
  const currentIcon = safeEmbeddedModelIcon(currentGroup?.iconUrl ?? currentModel?.iconUrl)
  const iconUrl = currentIcon ?? (currentModel === undefined
    ? safeEmbeddedModelIcon(target.__DSH_MODEL_ICON_URL__)
    : undefined)
  target.__DSH_MODEL_ICON_URL__ = iconUrl
  target.__DSH_MODEL_ICON_URLS__ = iconUrls
  target.__DSH_MODEL_ICON_BY_ID__ = Object.fromEntries(iconById)
  target.__DSH_MODEL_IDENTITY__ = current === null
    ? undefined
    : {
      provider: current.provider,
      model: current.model,
      name: currentModel?.name ?? nonEmptyString(previous?.name) ?? current.model,
      groupLabel: currentModel?.groupLabel ?? currentGroup?.label ?? currentGroup?.name
        ?? nonEmptyString(previous?.groupLabel) ?? current.provider,
      isImageModel: currentModel?.isImageModel === true,
      ...(current.reasoningEffort === undefined ? {} : { reasoningEffort: current.reasoningEffort }),
      ...(current.imageGeneration === undefined ? {} : { imageGeneration: current.imageGeneration }),
    }
  if (current !== null && target.parent !== target) {
    target.parent.postMessage({
      type: 'wangh:dsh:model-selected',
      sessionId,
      modelId: current.model,
    }, target.location.origin)
  }
  const previousDescription = current !== null && currentModel === undefined
    ? nonEmptyString(target.__DSH_MODEL_DESCRIPTION__)
    : undefined
  const description = currentModel?.description?.trim() || previousDescription
  target.__DSH_MODEL_DESCRIPTION__ = description
  window.dispatchEvent(new CustomEvent('wangh:model-icon', { detail: iconUrl ?? null }))
  window.dispatchEvent(new CustomEvent('wangh:model-metadata', {
    detail: { description: description ?? null },
  }))
}

/** Directory snapshot rendered by the composer selector. */
export interface ModelDirectoryState {
	/** Personal presentation settings; provider selection is unaffected. */
	pinnedModels?: readonly string[]
	modelOrder?: readonly string[]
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

  /** The selector snapshot (uSES-safe store). */
  readonly store: SnapshotStore<ModelDirectoryState>

  /** Latest operation wins; an older response never overwrites a newer one. */
  private generation = 0
  private disposed = false
  private lastSuccessful: SessionModels | undefined
  private loadedAt = 0
  private pendingLoad: Promise<SessionModels> | undefined
  private pendingSelection: Promise<void> | undefined

  /**
   * @param sessions - the session wire face (captured from the plugin's root connection).
   * @param sessionId - the owning session.
   * @param available - whether this session may use Agent-bound model RPCs.
   */
  constructor(
    private readonly sessions: Pick<IApiClient['sessions'], 'models' | 'selectModel'>,
    private readonly sessionId: SessionId,
    private readonly available: () => boolean,
  ) {
    const cachedGroups = cachedModelGroups()
    const initial = initialDirectoryState(cachedGroups)
    this.store = createSnapshotStore<ModelDirectoryState>(initial)
  }

  /** Apply the current user's presentation preferences without a catalog request. */
  setPresentation(pinnedModels: readonly string[], modelOrder: readonly string[]): void {
    this.store.update(s => {
      s.pinnedModels = [...pinnedModels]
      s.modelOrder = [...modelOrder]
    })
  }

  /**
   * Refresh the advisory directory when the selector opens.
   * Waits for a pending selection; failure preserves the last good directory.
   * @param force - bypass the short directory freshness window.
   * @returns the fresh directory value.
   */
  async load(force = false): Promise<SessionModels> {
    this.assertAvailable()
    while (this.pendingSelection !== undefined) {
      await this.pendingSelection
      this.assertAvailable()
    }
    if (!force && this.store.getSnapshot().status !== 'error' && this.lastSuccessful !== undefined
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
    const { result } = await this.sessions.models({ sessionId: this.sessionId }).catch((error: unknown) => {
      if (!this.disposed && generation === this.generation) {
        this.store.update((s) => {
          s.status = 'error'
          s.error = error instanceof Error ? error.message : String(error)
        })
      }
      throw error
    })
    if (this.disposed || generation !== this.generation) {
      if (!result.ok) throw new Error(`${result.error.code}: ${result.error.message}`)
      return result.value
    }
    if (!result.ok) {
      this.store.update((s) => {
        s.status = 'error'
        s.error = `${result.error.code}: ${result.error.message}`
      })
      throw new Error(`session.models failed: ${result.error.code}: ${result.error.message}`)
    }
    const directory = result.value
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
    persistModelGroups(groups)
    publishEmbeddedModelDirectory(this.sessionId, groups, current)
    return directory
  }

  /**
   * Select the complete provider/model/reasoning selection. Success updates
   * current; failure surfaces on the store and throws for the selector.
   * @param selection - provider, provider-owned model id, and optional adapter-owned effort.
   */
  async select(selection: ModelSelection): Promise<void> {
    this.assertAvailable()
    const pending = this.applySelection(selection)
    this.pendingSelection = pending
    try {
      await pending
    } finally {
      if (this.pendingSelection === pending) this.pendingSelection = undefined
    }
  }

  private async applySelection(selection: ModelSelection): Promise<void> {
    const groups = this.store.getSnapshot().groups
    const normalized = catalogSelection(selection, groups)
    const generation = ++this.generation
    this.pendingLoad = undefined
    this.store.update((s) => { s.status = 'selecting'; s.error = null })
    const { result } = await this.sessions.selectModel({
      sessionId: this.sessionId,
      provider: normalized.provider,
      model: normalized.model,
      ...normalized.reasoningEffort === undefined
        ? {}
        : { reasoningEffort: normalized.reasoningEffort },
      ...(normalized.imageGeneration === undefined ? {} : { imageGeneration: normalized.imageGeneration }),
    }).catch((error: unknown) => {
      if (!this.disposed && generation === this.generation) {
        this.store.update((s) => {
          s.status = 'error'
          s.error = error instanceof Error ? error.message : String(error)
        })
      }
      throw error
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
      const model = s.groups.find(group => group.id === result.value.selected.provider)
        ?.models.find(model => model.id === result.value.selected.model)
      if (model !== undefined && result.value.selected.reasoningEffort !== undefined) {
        model.preferredReasoningEffort = result.value.selected.reasoningEffort
      }
      s.status = 'ready'
      s.error = null
    })
    const updatedGroups = this.store.getSnapshot().groups
    if (this.lastSuccessful !== undefined) {
      this.lastSuccessful = {
        ...this.lastSuccessful,
        current: result.value.selected,
        routable: true,
        groups: [...updatedGroups],
      }
    }
    if (updatedGroups !== groups) persistModelGroups(updatedGroups)
    publishEmbeddedModelDirectory(this.sessionId, updatedGroups, result.value.selected)
  }

  /**
   * Reconcile the directory after a Host reconnect without blanking the UI.
   *
   * The embedded selector is visible while the DSH connection is recovering.
   * Keeping the last good groups/current selection gives it an immediately
   * usable bootstrap projection; the next successful `session.models` call
   * replaces that projection with the Host-authoritative values.  This also
   * avoids a flash of the fallback OpenAI/WangH mark while model metadata is
   * being refreshed.
   */
  resetConnected(): void {
    if (this.disposed) return
    ++this.generation
    this.lastSuccessful = undefined
    this.loadedAt = 0
    this.pendingLoad = undefined
    this.pendingSelection = undefined
    this.store.update((s) => {
      // Preserve the last successful directory as a warm bootstrap.  A
      // reconnect must not make the model picker empty for the duration of
      // the provider/catalog RPCs.
      s.status = 'idle'
      s.error = null
    })
    if (!this.available()) return
    const host = typeof window === 'undefined' ? undefined : window as WangHModelIconWindow
    if (host?.__DSH_EMBEDDED__ === true && host.__DSH_SESSION_ID__ !== this.sessionId) return
    void this.load(true).catch(() => { /* the next menu open remains the explicit retry surface */ })
  }

  /** Scope teardown: late settlements lose write access to the store. */
  dispose(): void {
    this.disposed = true
  }

  private assertAvailable(): void {
    if (this.disposed) throw new Error('model directory has been disposed')
    if (!this.available()) {
      throw new Error('model selection is unavailable for addressed subagent sessions')
    }
  }
}
