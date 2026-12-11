/**
 * ModelDirectoryResolver (`ctx.modelDirectories`): the root owner of per-session
 * {@link ModelDirectory} instances. Both selection entries (the /model popup
 * and the composer model seat) resolve their session's directory through
 * this service, which is what makes the dual entry one shared state.
 *
 * Per-session storage follows the client service pattern (InputTriggerService /
 * CommandUiRuntime): a lazy service-internal map whose entry is deleted by the
 * owning scope's disposer. The host `dsh-scope` ScopedLayers registry does
 * does not belong here: it derives scope from the host carrier mechanism
 * (object-keyed), while client scopes tag contexts with branded SessionId
 * strings, and it models global+shadow named registries — this is a
 * per-session singleton with no global layer to merge.
 */
import type {} from '@deepseek-ai/dsh-client-product-analytics/client'
import type {} from '@deepseek-ai/dsh-client-ui-settings/client'
import { Service } from '@deepseek-ai/cordis'
import type { Context } from '@deepseek-ai/cordis'
import type { SessionBinding } from '@deepseek-ai/dsh-api-session-controller/client'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import { WeakMapWithValues } from '@deepseek-ai/dsh-util-values'
import { dshEmbeddedModelDirectoryScope } from '@deepseek-ai/dsh-client-connection/embed'
import type { ConnectionHandle } from '@deepseek-ai/dsh-client-connection/client'
import { ModelCatalogDirectory } from './catalog.ts'
import { ModelDirectory } from './directory.ts'

declare module '@deepseek-ai/cordis' {
  interface Context {
    modelDirectories: ModelDirectoryResolver
  }
}

/** Live mutable state in one holder (service methods run behind the caller-ctx tracker). */
interface LiveState {
  /** Directories keyed by Client binding, removed by their scope disposer. */
  readonly directories: WeakMapWithValues<SessionBinding, ModelDirectory>
}

/** The `ctx.modelDirectories` session model-selection service. */
export class ModelDirectoryResolver extends Service {
  static inject = ['sessions', 'remote', 'remote.session', 'remote.models', 'remote.subagents', 'configForms', 'connection']

  private readonly live: LiveState = { directories: new WeakMapWithValues() }
  private readonly catalog: ModelCatalogDirectory

  /**
   * @param ctx - owning root context (the service registers itself as `models`).
   */
  constructor(ctx: Context) {
    super(ctx, 'modelDirectories')
    this.catalog = new ModelCatalogDirectory(ctx)
    let catalogScope = dshEmbeddedModelDirectoryScope()
    ctx.effect(() => () => { this.catalog.dispose() }, 'ui-model-selection: catalog lifecycle')
    const connection = ctx.get('connection') as ConnectionHandle
    if (connection.generation.getSnapshot() !== undefined) {
      void this.catalog.load().catch(() => { /* selectors expose the shared error */ })
    }
    ctx.on('connection/reset', (reason) => {
      const scope = dshEmbeddedModelDirectoryScope()
      const sameScope = scope?.cacheKey === catalogScope?.cacheKey && scope?.revision === catalogScope?.revision
      if (reason === 'connected' && sameScope) {
        catalogScope = scope
        // First readiness starts this Host's baseline; it replaces no selection.
        void this.catalog.load().catch(() => { /* selectors expose the shared error */ })
        return
      }
      const status = this.catalog.store.getSnapshot().status
      const reuse = reason === 'embedded-target' && (status === 'ready' || status === 'loading')
        && scope !== undefined && catalogScope !== undefined
        && sameScope
      catalogScope = scope
      if (!reuse) this.catalog.resetGeneration()
      else if (status === 'loading') {
        const replacement = connection.generation.getSnapshot()
        // Unary catalog reads outlive stream reconnects; retry a failed old route once on the accepted target.
        void this.catalog.load().catch(() => {
          const acceptedScope = dshEmbeddedModelDirectoryScope()
          if (replacement !== undefined && connection.generation.getSnapshot() === replacement
            && scope.cacheKey === acceptedScope?.cacheKey && scope.revision === acceptedScope.revision
            && this.catalog.store.getSnapshot().status === 'error') {
            void this.catalog.load().catch(() => { /* selectors expose the replacement error */ })
          }
        })
      }
      for (const directory of this.live.directories.values) directory.resetConnected()
    })
    ctx.remote.$on('llm/adapters-updated', () => { this.catalog.refresh() })
    ctx.remote.$on('llm/models-updated', () => { this.catalog.refresh() })
    ctx.remote.$on('settings/document-updated', (namespace) => {
      // Provider topology also publishes llm/adapters-updated; view preferences
      // and permission/preset settings do not change the model directory.
      if (namespace.startsWith('ui-') || ['settings.theme', 'locale', 'agent-preset-registry', 'permission-presets'].includes(namespace)) return
      this.catalog.refresh()
    })
    ctx.remote.$on('credentials/record-updated', () => { this.catalog.refresh() })
    ctx.remote.$on('credentials/reference-updated', () => { this.catalog.refresh() })
  }

  /**
   * Resolve the per-session shared directory (lazy; the scope disposer
   * removes and disposes it). Unknown sessions fail loud.
   * @param sessionId - the owning session.
   * @returns the resident directory both entries share.
   */
  directoryFor(sessionId: SessionId): ModelDirectory {
    const { live } = this
    const sessions = this.ctx.sessions
    const actx = sessions.scope(sessionId)
    if (actx === undefined) throw new Error(`ui-model-selection: session "${String(sessionId)}" resolved no scope`)
    const binding = sessions.binding(sessionId)
    if (binding === undefined) throw new Error(`ui-model-selection: session "${String(sessionId)}" resolved no binding`)
    const existing = live.directories.get(binding)
    if (existing !== undefined) return existing
    const directory = new ModelDirectory(
      (selection) => {
        const address = sessions.subagentAddress(sessionId)
        return address === undefined
          ? this.ctx.remote.session.selectModel({ sessionId, ...selection })
          : this.ctx.remote.subagents.selectModelByUser({
            childSessionId: sessionId, ...selection,
          })
      },
      sessionId,
      () => sessions.subagentAddress(sessionId),
      this.catalog,
      binding.session.projections.faceOf('modelSelection'),
      () => binding.session.getSnapshot().blank,
      (name, attributes) => this.ctx.get('productAnalytics')?.track(name, attributes),
    )
    live.directories.set(binding, directory)
    const preferences = this.ctx.configForms.embeddedPreferences
    const syncPresentation = (): void => {
      const current = preferences.getSnapshot()
      directory.setPresentation(current.pinnedModels, current.modelOrder)
    }
    syncPresentation()
    const unbindPreferences = preferences.subscribe(syncPresentation)
    actx.effect(() => () => {
      unbindPreferences()
      directory.dispose()
      live.directories.delete(binding)
    }, 'ui-model-selection: session directory')
    return directory
  }
}
