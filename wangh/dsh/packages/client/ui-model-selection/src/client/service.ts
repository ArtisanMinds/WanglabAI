/**
 * ModelDirectoryResolver (`ctx.modelDirectories`): the root owner of per-session
 * {@link ModelDirectory} instances. The composer model seat resolves its
 * session directory through this service.
 *
 * Per-session storage follows the client service pattern (InputTriggerService /
 * CommandUiRuntime): a lazy service-internal map whose entry is deleted by the
 * owning scope's disposer. The host `dsh-scope` ScopedLayers registry does
 * does not belong here: it derives scope from the host carrier mechanism
 * (object-keyed), while client scopes tag contexts with branded SessionId
 * strings, and it models global+shadow named registries — this is a
 * per-session singleton with no global layer to merge.
 */
import { Service } from '@deepseek-ai/cordis'
import type { Context } from '@deepseek-ai/cordis'
import type { ConnectionHandle, SessionId } from '@deepseek-ai/dsh-api-remotes/client'
import { dshEmbedded, type SessionRuntime } from '@deepseek-ai/dsh-client-runtime/client'
import { ModelDirectory } from './directory.ts'

declare module '@deepseek-ai/cordis' {
  interface Context {
    modelDirectories: ModelDirectoryResolver
  }
}

/** Live mutable state in one holder (service methods run behind the caller-ctx tracker). */
interface LiveState {
  /** Per-session directories; entries are deleted by their scope disposer. */
  readonly directories: Map<SessionId, ModelDirectory>
  pinnedModels: string[]
  modelOrder: string[]
}

/** The `ctx.modelDirectories` session model-selection service. */
export class ModelDirectoryResolver extends Service {
  static inject = ['connection', 'sessions', 'remote']

  private readonly live: LiveState = { directories: new Map(), pinnedModels: [], modelOrder: [] }

  /** Localized composer-block copy; this plugin owns the string it raises. */
  private readonly blockReason: () => string

  /**
   * @param ctx - owning root context (the service registers itself as `models`).
   * @param config - the bound translator for this plugin's own dictionary.
   */
  constructor(ctx: Context, config: { blockReason: () => string }) {
    super(ctx, 'modelDirectories')
    this.blockReason = config.blockReason
    if (dshEmbedded() && typeof window !== 'undefined') {
      ctx.effect(() => {
        const onPreferences = (event: MessageEvent): void => {
          if (event.origin !== window.location.origin || event.source !== window.parent
            || event.data?.type !== 'wangh:dsh:preferences') return
          const { pinnedModels, modelOrder } = event.data as Record<string, unknown>
          if (!Array.isArray(pinnedModels) || !pinnedModels.every(id => typeof id === 'string')
            || !Array.isArray(modelOrder) || !modelOrder.every(id => typeof id === 'string')) return
          if (JSON.stringify([pinnedModels, modelOrder]) === JSON.stringify([this.live.pinnedModels, this.live.modelOrder])) return
          this.live.pinnedModels = pinnedModels
          this.live.modelOrder = modelOrder
          for (const directory of this.live.directories.values()) directory.setPresentation(pinnedModels, modelOrder)
        }
        window.addEventListener('message', onPreferences)
        window.parent.postMessage({ type: 'wangh:dsh:preferences-request' }, window.location.origin)
        return () => { window.removeEventListener('message', onPreferences) }
      }, 'ui-model-selection: personal preferences')
    }
    ctx.on('connection/reset', () => {
      for (const directory of this.live.directories.values()) directory.resetConnected()
    })
    // Standalone DSH reflects live settings and topology edits. WangH's hot
    // workers add and remove run-scoped routes in the shared llm-pi-ai section
    // for every prompt; forwarding those global commits into an embedded chat
    // would make every connected user reload an unrelated session directory.
    const refresh = (): void => {
      for (const directory of this.live.directories.values()) {
        directory.load(true).catch(() => undefined)
      }
    }
    if (!dshEmbedded()) {
      ctx.remote.$on('llm/adapters-updated', refresh)
      ctx.remote.$on('settings/document-updated', refresh)
    }
  }

  /**
   * Resolve the per-session shared directory (lazy; the scope disposer
   * removes and disposes it). Unknown sessions fail loud.
   * @param sessionId - the owning session.
   * @param actx - the existing session context, including during binding construction.
   * @returns the resident directory for the session.
   */
  directoryFor(sessionId: SessionId, actx: Context | undefined): ModelDirectory {
    const { live } = this
    const existing = live.directories.get(sessionId)
    if (existing !== undefined) return existing
    const sessions = this.ctx.get('sessions') as SessionRuntime
    if (actx === undefined) throw new Error(`ui-model-selection: session "${String(sessionId)}" resolved no scope`)
    const connection = this.ctx.get('connection') as ConnectionHandle
    const directory = new ModelDirectory(
      connection.api.sessions,
      sessionId,
      () => sessions.subagentAddress(sessionId) === undefined,
    )
    directory.setPresentation(live.pinnedModels, live.modelOrder)
    live.directories.set(sessionId, directory)
    // The composer cannot read this plugin (the dependency runs one way), so
    // the block is pushed: the Host says whether an adapter serves the
    // session's route, and only a definite `false` makes the input inert.
    // `null` — before the first load, or after one failed — must not, or a
    // slow or unreachable Host would lock a working composer.
    const conversation = this.ctx.get('conversation')
    if (conversation !== undefined) {
      const publish = (): void => {
        conversation.blocks.set(sessionId, directory.store.getSnapshot().routable === false
          ? { reason: this.blockReason() }
          : undefined)
      }
      publish()
      actx.effect(() => {
        const stop = directory.store.subscribe(publish)
        return () => {
          stop()
          conversation.blocks.set(sessionId, undefined)
        }
      }, 'ui-model-selection: composer block')
    }
    actx.effect(() => () => {
      directory.dispose()
      live.directories.delete(sessionId)
    }, 'ui-model-selection: session directory')
    return directory
  }
}
