/**
 * Model selection plugin, browser half — the composer seat over one
 * per-session directory owned by ModelDirectoryResolver
 * (`ctx.modelDirectories`). It reads the provider-grouped directory through
 * `session.models` and submits through `session.selectModel`. Addressed
 * subagent sessions do not expose the seat because those Agent-bound RPCs
 * would activate persisted history outside the direct-parent continuation.
 */
// Type-only: the carrier types, the forwarded Host-event face and the ctx.remote merge.
import type { ModelSelection } from '@deepseek-ai/dsh-api-remotes/client'
import type { ClientContext } from '@deepseek-ai/dsh-client-runtime/client'
// Type-only: pulls the ui-conversation SlotMap merge (the input.model seat).
import type {} from '@deepseek-ai/dsh-client-ui-conversation/client'
// Type-only: pulls the locale plugin's Context merge (ctx.locale).
import type {} from '@deepseek-ai/dsh-client-locale/client'
import { ModelDirectoryResolver } from './service.ts'
import type { ModelSelectInjected } from './slots.ts'
import { ModelSelect } from './ModelSelect.tsx'
import { en, zh, type ModelKey } from './locales.ts'

export { ModelDirectory } from './directory.ts'
export type { ModelDirectoryState } from './directory.ts'
export { ModelDirectoryResolver } from './service.ts'
export type { ModelSelectInjected } from './slots.ts'
export type { ModelKey } from './locales.ts'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap {
    /** The model selection surface's copy. */
    model: ModelKey
  }
}

/** Dictionary namespace owned by this plugin. */
const NS = 'model'

/** Required services: the seat registry, locale, and directory service faces. */
export const inject = ['connection', 'locale', 'sessions', 'slots', 'remote']

/**
 * Client plugin body: mount ModelDirectoryResolver, register its dictionaries,
 * then register the composer model seat.
 * @param ctx - client root context.
 */
export function apply(ctx: ClientContext): void {
  ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'ui-model-selection: dictionaries')

  const t = ctx.locale.bind(NS)

  // The composer-block reason is this plugin's own copy, read at raise time so
  // a locale change reaches the next publish.
  ctx.plugin(ModelDirectoryResolver, { blockReason: () => t('blocked.composer') })

  // The composer's named model seat is the sole model-selection entry.
  ctx.inject(['slots', 'modelDirectories'], (scope: ClientContext) => {
    const models = scope.modelDirectories
    const sessions = scope.sessions
    scope.effect(() => sessions.provide({
      hooks: ['modelDirectory'],
      props: [],
      resolve: binding => ({ hooks: { modelDirectory: models.directoryFor(binding.sessionId, binding.ctx).store }, props: {} }),
    }), 'ui-model-selection: session directory')
    scope.slots.inject('conversation.input.model', () => scope.slots.register({
      name: 'conversation.input.model',
      locale: NS,
      inject: (sessionId): ModelSelectInjected => {
        const directory = models.directoryFor(sessionId, sessions.scope(sessionId))
        const available = sessions.subagentAddress(sessionId) === undefined
        return {
          available,
          directory: directory.store,
          load: (force = false) => {
            if (available) directory.load(force).catch(() => { /* surfaced on the store */ })
          },
          select: (selection: ModelSelection) => available
            ? directory.select(selection).then(() => true, () => false)
            : Promise.resolve(false),
        }
      },
    }, ModelSelect))
  })
}
