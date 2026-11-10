/** A complete Agent boundary for compaction tests that do not drive a turn. */
import { Context } from '@deepseek-ai/cordis'
import { AgentModel, modelSelectionProjectionDefinition } from '@deepseek-ai/dsh-agent'
import type { Agent, AgentOptions } from '@deepseek-ai/dsh-agent'
import { unsupportedInbox } from '@deepseek-ai/dsh-agent-loop-testkit'
import type { Session } from '@deepseek-ai/dsh-session'

/** Keep real durable model selection; reject unexpected turn-driver dependencies. */
export function modelAgent(session: Session, options: AgentOptions = {}, ctx = new Context()): Agent {
  const unsupported = (): never => { throw new Error('compaction fixture does not drive Agent turns') }
  const readState = () => session.snapshotEvents().reduce(
    (state, event) => modelSelectionProjectionDefinition.apply(state, event),
    modelSelectionProjectionDefinition.init(session.header, session.inheritedEventCount),
  )
  return {
    id: session.id, ctx, session, options,
    model: new AgentModel(readState, session, options, ctx),
    inbox: unsupportedInbox(), status: 'idle',
    cancel: unsupported, whenIdle: unsupported, runMaintenance: unsupported,
    send: unsupported, followup: unsupported, steer: unsupported, inject: unsupported,
  }
}
