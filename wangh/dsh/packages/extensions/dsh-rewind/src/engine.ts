/**
 * Host-internal rewind engine: the one pair of operations the command front
 * doors and the public v1 contract share. Inputs are plain data; results carry
 * stable codes and raw outcomes, never localized copy. Request validation,
 * HTTP/command framing and user-facing text belong to the adapters.
 *
 * Conversation rewind cuts the model-visible surface by appending one marker.
 * The operation keeps no server-side plan state: the only binding
 * between preview and commit is the caller-supplied `headSeq`.
 *
 * @module dsh-rewind/engine
 */

import type { Agent } from '@deepseek-ai/dsh-agent'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import { SessionLogOffset } from '@deepseek-ai/dsh-session'
import type { Session, SessionEvent, SessionSeq, UserMessage } from '@deepseek-ai/dsh-session'
import { REWIND_MARKER_CONTENT, REWIND_MARKER_SOURCE } from './marker.ts'
import { isHumanUserMessageEvent, planRewind, RewindError, type RewindPlan } from './rewind.ts'

/** The contract's major version, reported by `GET /v1/health`. */
export const CONTRACT_VERSION = 1

/** Which of the two effects a commit executes. */
export type RewindMode = 'conversation'

/** Contract vocabulary for an expected failure. */
export type EngineErrorCode =
  | 'target-missing'
  | 'head-changed'
  | 'turn-running'
  | 'commit-in-flight'
  | 'internal'

/** The content a rewind withdraws, for the caller to refill or resend. */
export interface Withdraw {
  /** Joined text blocks of the target user message. */
  readonly text: string
  /** The target's non-text content blocks, passed through unchanged. */
  readonly attachments: readonly ContentBlock[]
}

/** Result of `preview`: the session head and withdrawn user content. */
export interface PreviewValue {
  readonly headSeq: number
  readonly withdraw: Withdraw
}

/** Result of `commit`: only the requested effects are present. */
export interface CommitValue {
  readonly conversation: { readonly rewound: true }
}

/** One expected engine failure. Unexpected throws become `internal`. */
export interface EngineFailure {
  readonly ok: false
  readonly code: EngineErrorCode
  /** Diagnostic detail (not stable copy). */
  readonly message: string
}

/** Either a successful value or a stable failure code. */
export type EngineResult<T> = { readonly ok: true; readonly value: T } | EngineFailure

/** Find the durable user-action target in a full log snapshot. */
export function seqOfUserMessage(events: readonly SessionEvent[], messageId: string): number | undefined {
  for (let index = events.length - 1; index >= 0; index--) {
    const event = events[index]!
    if (event.type === 'user/message' && event.data.id === messageId) return event.seq
  }
  return undefined
}

/**
 * How long a cancelled turn gets to quiesce. Deliberately below the client's
 * 8s request timeout: the client must receive the `turn-running` result (or
 * the finished commit) before its own transport deadline.
 */
const QUIESCE_TIMEOUT_MS = 5_000

/**
 * Wait until an agent reaches idle (a running turn stops), or the deadline/abort
 * hits. Uses the agent's own `whenIdle()` — the loop's activity promise — so a
 * `maintenance` phase, which reads `idle` in `status`, is still followed.
 */
export async function waitForAgentIdle(agent: Agent, signal: AbortSignal | undefined, timeoutMs = QUIESCE_TIMEOUT_MS): Promise<boolean> {
  if (signal?.aborted === true) return false
  let timer: ReturnType<typeof setTimeout> | undefined
  let onAbort: (() => void) | undefined
  try {
    await Promise.race([
      agent.whenIdle(),
      new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => reject(new Error('rewind idle wait timed out')), timeoutMs)
        onAbort = () => reject(new Error('rewind idle wait aborted'))
        signal?.addEventListener('abort', onAbort, { once: true })
      }),
    ])
    return true
  } catch {
    return false
  } finally {
    if (timer !== undefined) clearTimeout(timer)
    if (onAbort !== undefined) signal?.removeEventListener('abort', onAbort)
  }
}

/** Drop every pending steering (next-step) inbox message. */
function dropPendingSteering(agent: Agent): void {
  for (const message of [...agent.inbox.nextStep]) {
    agent.inbox.remove(message.id)
  }
}

/**
 * Build the rewind marker: a `user/message` carrying the surface-replace op over
 * the target and every surface node after it. `user/message` is the only surface
 * type that can cite the shadowed seqs via `sourceEventSeqs`; the marker is
 * appended while idle, outside any turn (see `docs/architecture.md`).
 */
function buildMarker(): UserMessage {
  return createUserMessage({ content: REWIND_MARKER_CONTENT, source: REWIND_MARKER_SOURCE })
}

/** Thrown inside the engine for an expected failure; converted at the boundary. */
class EngineFailureError extends Error {
  constructor(readonly code: EngineErrorCode, message: string) {
    super(message)
    this.name = 'EngineFailureError'
  }
}

/** Read the target message's withdrawable content (text plus non-text blocks). */
function withdrawOf(events: readonly SessionEvent[], targetSeq: number): Withdraw {
  // The full snapshot starts at seq 0, so each seq indexes its event directly.
  const event = events[targetSeq]
  if (event?.seq !== targetSeq || event.type !== 'user/message') {
    throw new EngineFailureError('target-missing', `no user message at seq ${targetSeq}`)
  }
  const content = event.data.content
  return {
    text: content.map(block => block.type === 'text' ? block.text : '').join(''),
    attachments: content.filter(block => block.type !== 'text'),
  }
}

/** The mount's rewind engine: per-session commit exclusion plus the two operations. */
export class RewindEngine {
  /** Sessions with a commit currently executing. */
  private readonly inflight = new Set<string>()

  constructor() {}

  /** Whether a commit owns this session right now (the checkpoint pipeline skips then). */
  isCommitting(sessionId: string): boolean {
    return this.inflight.has(sessionId)
  }

  /**
   * Describe what a commit would do. Read-only and repeatable: it never appends,
   * restores, cancels or mutates checkpoint state.
   */
  async preview(input: {
    readonly session: Session
    readonly seq: number
  }): Promise<EngineResult<PreviewValue>> {
    try {
      const headSeq = input.session.seq - 1
      const events = await input.session.readEvents()
      if (input.session.seq - 1 !== headSeq) {
        throw new EngineFailureError('head-changed', 'session head changed while reading the log')
      }
      const plan = this.planOf(events, input.session, input.seq)
      return {
        ok: true,
        value: {
          headSeq,
          withdraw: withdrawOf(events, plan.targetSeq),
        },
      }
    } catch (error) {
      return this.failure(error)
    }
  }

  /**
   * Execute the requested effects after binding to the caller's session head.
   * The order is fixed: validate the target, reserve the session, compare the
   * head (no cancellation yet), then, for a conversation effect, cancel and
   * await quiescence BEFORE planning the surface. A mismatch causes neither a
   * write nor a cancellation; planning after the wait lets the marker cover
   * surface events an in-flight tool appends during cancellation.
   */
  async commit(input: {
    readonly agent: Agent
    readonly seq: number
    readonly headSeq: number
    readonly signal?: AbortSignal
  }): Promise<EngineResult<CommitValue>> {
    const { agent } = input
    const session = agent.session
    const sessionId = session.id
    try {
      // Resolve the target event before reserving the session; surface eligibility
      // is checked after the head so a replayed conversation commit reports the
      // stale binding (I2) rather than a generic missing target.
      await this.targetEventOf(session, input.seq)
      if (this.inflight.has(sessionId)) {
        throw new EngineFailureError('commit-in-flight', `a rewind is already running for session ${sessionId}`)
      }
      this.inflight.add(sessionId)
      try {
        const head = session.seq - 1
        if (head !== input.headSeq) {
          throw new EngineFailureError('head-changed', `session head is ${head}, expected ${input.headSeq}`)
        }
        if (agent.status !== 'idle') {
          agent.cancel({ kind: 'user' }, { keepInbox: true })
          const stopped = await waitForAgentIdle(agent, input.signal)
          if (!stopped) {
            throw new EngineFailureError('turn-running', 'the running turn did not stop in time')
          }
        }
        // Plan after quiescence: a tool result appended while the turn stopped
        // belongs to the withdrawn surface and must be inside the marker range.
        const stoppedHead = session.seq
        const events = await session.readEvents()
        if (input.signal?.aborted === true) {
          throw new EngineFailureError('turn-running', 'the commit was cancelled')
        }
        if (session.seq !== stoppedHead) {
          throw new EngineFailureError('head-changed', 'session head changed while reading the log')
        }
        const plan = this.planOf(events, session, input.seq)
        dropPendingSteering(agent)
        session.append('user/message', buildMarker(), {
          surfaceOp: {
            op: 'replace',
            startSeq: plan.surfaceStart as SessionSeq,
            endSeq: plan.surfaceEnd as SessionSeq,
          },
          sourceEventSeqs: [...plan.shadowedSeqs] as SessionSeq[],
        })
        const value: CommitValue = {
          conversation: { rewound: true as const },

        }
        return { ok: true, value }
      } finally {
        this.inflight.delete(sessionId)
      }
    } catch (error) {
      return this.failure(error)
    }
  }

  /** Resolve one seq to its human user message, or `target-missing`. */
  private async targetEventOf(session: Session, seq: number): Promise<void> {
    const [event] = await session.readEvents(SessionLogOffset(seq), SessionLogOffset(seq + 1))
    if (event === undefined || !isHumanUserMessageEvent(event)) {
      throw new EngineFailureError('target-missing', `no human user message at seq ${seq}`)
    }
  }

  /** Resolve one seq into a validated plan, or `target-missing`. */
  private planOf(events: readonly SessionEvent[], session: Session, seq: number): RewindPlan {
    try {
      return planRewind(events, session.surface.nodes, seq)
    } catch (error) {
      if (error instanceof RewindError) {
        throw new EngineFailureError('target-missing', error.message)
      }
      throw error
    }
  }

  /** Convert an expected failure or an unexpected throw into a result. */
  private failure<T>(error: unknown): EngineResult<T> {
    if (error instanceof EngineFailureError) {
      return { ok: false, code: error.code, message: error.message }
    }
    return { ok: false, code: 'internal', message: error instanceof Error ? error.message : String(error) }
  }
}
