/** Retires only controller-owned idle Agents; durable Session history remains resumable. */
import type { Context } from '@deepseek-ai/cordis'
import type { Agent, AgentHandle } from '@deepseek-ai/dsh-agent'
import type { Session, SessionId } from '@deepseek-ai/dsh-session'
import type {} from '@deepseek-ai/dsh-jobs'
import type {} from '@deepseek-ai/dsh-user-questions'
import type {} from '@deepseek-ai/dsh-subagent'

interface OwnedAgent { readonly handle: AgentHandle; lastUsedAt: number }
interface Retirement { readonly agent: Agent; readonly completion: Promise<void> }

/** Deployment-configured idle lifetime and serialized exact-handle retirement. */
export class SessionAgentLifecycle {
  private readonly owned = new Map<SessionId, OwnedAgent>()
  private readonly retirements = new Map<SessionId, Retirement>()

  /**
   * @param ctx - controller scope owning the returned Agent handles.
   * @param idleTimeoutMs - idle lifetime; zero disables retirement.
   * @param reapIntervalMs - interval between non-overlapping scans.
   * @param hasLease - whether WangH still owns an admitted model run.
   * @param onSessionDisposed - observes detach with exact controller-owned idle retirement status.
   */
  constructor(private readonly ctx: Context, private readonly idleTimeoutMs: number,
    reapIntervalMs: number, private readonly hasLease: (agent: Agent) => boolean,
    onSessionDisposed?: (session: Session, idleRetirement: boolean) => void) {
    if (onSessionDisposed !== undefined) ctx.on('session/disposed', session => {
      onSessionDisposed(session, this.retirements.get(session.id)?.agent.session === session)
    })
    ctx.on('agent/disposed', ({ agent }) => {
      if (this.owned.get(agent.id)?.handle.agent === agent) this.owned.delete(agent.id)
    }, { global: true })
    ctx.on('session/event', (session) => { this.touch(session.id) }, { global: true })
    if (idleTimeoutMs === 0) return
    let scan = Promise.resolve()
    ctx.effect(() => {
      const timer = setInterval(() => {
        scan = scan.then(() => ctx.agents.withoutInitiator(() => this.reap()))
          .catch(error => { ctx.logger.warn(`session-controller: idle retirement failed: ${String(error)}`) })
      }, reapIntervalMs)
      timer.unref()
      return async () => { clearInterval(timer); await scan }
    }, 'session-controller: idle Agent retirement')
  }

  /** Wait for an exact previous handle to leave before resolving this identity. */
  async beforeResolve(id: SessionId): Promise<void> {
    while (this.retirements.has(id)) await this.retirements.get(id)?.completion
    this.touch(id)
  }

  /** Retain the handle returned by the official create/resume transaction. */
  retain(handle: AgentHandle): Agent {
    this.owned.set(handle.agent.id, { handle, lastUsedAt: Date.now() })
    return handle.agent
  }

  private touch(id: SessionId): void {
    const record = this.owned.get(id)
    if (record !== undefined) record.lastUsedAt = Date.now()
  }

  private eligible(record: OwnedAgent): boolean {
    const { agent } = record.handle
    return this.ctx.agents.get(agent.id) === agent && !this.retirements.has(agent.id)
      && agent.status === 'idle' && agent.inbox.nextTurn.length === 0 && agent.inbox.nextStep.length === 0
      && Date.now() - record.lastUsedAt >= this.idleTimeoutMs && !this.hasLease(agent)
      && !(this.ctx.get('jobs')?.list(agent.id).some(job => job.status === 'running' || job.status === 'stopping') ?? false)
      && (this.ctx.sessionProjections.snapshot(agent.session, ['userQuestions']).values.userQuestions?.active.length ?? 0) === 0
      && (this.ctx.get('subagents')?.capacityOf(agent).running ?? 0) === 0
  }

  private async reap(): Promise<void> {
    if (this.ctx.get('sessionPersistence') === undefined) return
    for (const record of this.owned.values()) {
      if (!this.eligible(record)) continue
      const { agent } = record.handle
      try {
        await agent.runMaintenance(async () => {
          if (!this.eligible(record)) return
          // Publish retirement before releasing maintenance so new controller
          // operations wait for teardown rather than retaining a stale Agent.
          const retirement: Retirement = { agent, completion: Promise.resolve().then(() => record.handle.dispose()).finally(() => {
            if (this.retirements.get(agent.id) === retirement) this.retirements.delete(agent.id)
            if (this.owned.get(agent.id) === record) {
              if (this.ctx.agents.get(agent.id) === agent) record.lastUsedAt = Date.now()
              else this.owned.delete(agent.id)
            }
          }) }
          this.retirements.set(agent.id, retirement)
        })
      } catch (error) {
        // A maintenance operation can own an Agent whose public status is idle.
        // Leave it attached and retry only on a later scan.
        if (agent.status !== 'idle' || !String(error).includes('already has active work')) throw error
      }
      await this.retirements.get(agent.id)?.completion
    }
  }
}
