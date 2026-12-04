import type { DefaultDeltaBase, DefaultFileSort, DefaultGranularity, DefaultPlacement, DefaultToolSort, DefaultTimelineMode, SessionPanelCard, SettingsField } from '../shared/types'

export type { DefaultDeltaBase, DefaultFileSort, DefaultToolSort, SettingsField } from '../shared/types'

export interface SettingsScopeLike {
  getSnapshot(): { status: string; value: unknown; writable: boolean }
  subscribe(listener: () => void): () => void
  set(field: string, value: unknown): Promise<void>
}

export interface ConfigFormsFace {
  get(namespace: string): SettingsScopeLike
  whileServed(namespaces: readonly string[], register: () => () => void): () => void
}

export interface SettingsState {
  status: 'loading' | 'ready' | 'unavailable'
  placement: DefaultPlacement
  granularity: DefaultGranularity
  mode: DefaultTimelineMode
  deltaBase: DefaultDeltaBase
  toolSort: DefaultToolSort
  fileSort: DefaultFileSort
  sessionPanelCard: SessionPanelCard
  writable: boolean
}

export interface ContextSettings {
  store: { subscribe(listener: () => void): () => void; getSnapshot(): SettingsState }
  defaultPlacement(): DefaultPlacement
  defaultGranularity(): DefaultGranularity
  defaultTimelineMode(): DefaultTimelineMode
  defaultDeltaBase(): DefaultDeltaBase
  defaultToolSort(): DefaultToolSort
  defaultFileSort(): DefaultFileSort
  sessionPanelCard(): SessionPanelCard
  attach(scope: SettingsScopeLike): () => void
  set(field: SettingsField, value: string): void
}

type Prefs = {
  placement?: DefaultPlacement
  granularity?: DefaultGranularity
  mode?: DefaultTimelineMode
  deltaBase?: DefaultDeltaBase
  toolSort?: DefaultToolSort
  fileSort?: DefaultFileSort
  sessionPanelCard?: SessionPanelCard
}

type GatePrefs = Pick<Prefs, 'placement' | 'sessionPanelCard'>

function prefsOf(value: unknown): Prefs {
  if (value === null || typeof value !== 'object') return {}
  const v = value as Record<string, unknown>
  return {
    ...(v.defaultPlacement === 'all' || v.defaultPlacement === 'tab' || v.defaultPlacement === 'sidebar' || v.defaultPlacement === 'hide' ? { placement: v.defaultPlacement } : {}),
    ...(v.defaultGranularity === 'step' || v.defaultGranularity === 'turn' ? { granularity: v.defaultGranularity } : {}),
    ...(v.defaultTimelineMode === 'total' || v.defaultTimelineMode === 'delta' ? { mode: v.defaultTimelineMode } : {}),
    ...(v.defaultDeltaBase === 'step' || v.defaultDeltaBase === 'turn' ? { deltaBase: v.defaultDeltaBase } : {}),
    ...(v.defaultToolSort === 'size' || v.defaultToolSort === 'count' || v.defaultToolSort === 'name' ? { toolSort: v.defaultToolSort } : {}),
    ...(v.defaultFileSort === 'count' || v.defaultFileSort === 'lines' || v.defaultFileSort === 'latest' || v.defaultFileSort === 'path' || v.defaultFileSort === 'name' ? { fileSort: v.defaultFileSort } : {}),
    ...(v.sessionPanelCard === 'show' || v.sessionPanelCard === 'hide' ? { sessionPanelCard: v.sessionPanelCard } : {}),
  }
}

export function createContextSettings(): ContextSettings {
  let state: SettingsState = { status: 'loading', placement: 'all', granularity: 'step', mode: 'total', deltaBase: 'step', toolSort: 'count', fileSort: 'lines', sessionPanelCard: 'show', writable: false }
  let scope: SettingsScopeLike | undefined
  const listeners = new Set<() => void>()
  const unchanged = (a: SettingsState, b: SettingsState): boolean => (Object.keys(b) as (keyof SettingsState)[]).every(key => a[key] === b[key])
  const publish = (next: SettingsState): void => { if (unchanged(state, next)) return; state = next; for (const listener of listeners) listener() }
  const sync = (bound: SettingsScopeLike): GatePrefs => {
    const snap = bound.getSnapshot()
    const prefs = prefsOf(snap.value)
    const raw = snap.value !== null && typeof snap.value === 'object' ? snap.value as Record<string, unknown> : undefined
    publish({ status: snap.status === 'ready' || snap.status === 'unavailable' ? snap.status : 'loading', placement: prefs.placement ?? (raw?.defaultPlacement === undefined ? state.placement : 'all'), granularity: prefs.granularity ?? state.granularity, mode: prefs.mode ?? state.mode, deltaBase: prefs.deltaBase ?? state.deltaBase, toolSort: prefs.toolSort ?? state.toolSort, fileSort: prefs.fileSort ?? state.fileSort, sessionPanelCard: prefs.sessionPanelCard ?? state.sessionPanelCard, writable: snap.writable })
    return { placement: prefs.placement, sessionPanelCard: prefs.sessionPanelCard }
  }
  return {
    store: { subscribe(listener) { listeners.add(listener); return () => { listeners.delete(listener) } }, getSnapshot: () => state },
    defaultPlacement: () => state.placement,
    defaultGranularity: () => state.granularity,
    defaultTimelineMode: () => state.mode,
    defaultDeltaBase: () => state.deltaBase,
    defaultToolSort: () => state.toolSort,
    defaultFileSort: () => state.fileSort,
    sessionPanelCard: () => state.sessionPanelCard,
    attach(bound) { scope = bound; sync(bound); const unsubscribe = bound.subscribe(() => { sync(bound) }); return () => { unsubscribe(); if (scope === bound) scope = undefined } },
    set(field, value) {
      publish({ ...state, ...prefsOf({ [field]: value }) })
      const bound = scope
      if (bound === undefined) return
      void bound.set(field, value).catch(() => {
        const truth = sync(bound)
        const refused: Partial<SettingsState> = {}
        if (field === 'defaultPlacement' && truth.placement === undefined) refused.placement = 'all'
        else if (field === 'sessionPanelCard' && truth.sessionPanelCard === undefined) refused.sessionPanelCard = 'show'
        if (Object.keys(refused).length > 0) publish({ ...state, ...refused })
      })
    },
  }
}

/** Adapt the account preference bridge to the same scope the standalone config card reads. */
export function attachEmbeddedContextSettings(settings: ContextSettings): () => void {
  let value: Record<SettingsField, string> = {
    defaultPlacement: 'all', defaultGranularity: 'step', defaultTimelineMode: 'total',
    defaultDeltaBase: 'step', defaultToolSort: 'count', defaultFileSort: 'lines', sessionPanelCard: 'show',
  }
  const listeners = new Set<() => void>()
  const publish = (): void => { for (const listener of listeners) listener() }
  const detach = settings.attach({
    getSnapshot: () => ({ status: 'ready', value, writable: true }),
    subscribe(listener) { listeners.add(listener); return () => { listeners.delete(listener) } },
    async set(field, next) {
      value = { ...value, [field]: next } as Record<SettingsField, string>
      publish()
      window.parent.postMessage({ type: 'wangh:dsh:preferences', 'dsh-context': value }, window.location.origin)
    },
  })
  const receive = (event: MessageEvent): void => {
    if (event.origin !== window.location.origin || event.source !== window.parent
      || event.data?.type !== 'wangh:dsh:preferences') return
    const prefs = prefsOf(event.data['dsh-context'])
    value = {
      defaultPlacement: prefs.placement ?? 'all', defaultGranularity: prefs.granularity ?? 'step',
      defaultTimelineMode: prefs.mode ?? 'total', defaultDeltaBase: prefs.deltaBase ?? 'step',
      defaultToolSort: prefs.toolSort ?? 'count', defaultFileSort: prefs.fileSort ?? 'lines',
      sessionPanelCard: prefs.sessionPanelCard ?? 'show',
    }
    publish()
  }
  window.addEventListener('message', receive)
  window.parent.postMessage({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
  return () => { window.removeEventListener('message', receive); detach() }
}
